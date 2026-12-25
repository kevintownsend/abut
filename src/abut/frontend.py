"""Read SystemVerilog with pyslang and build the design model.

This is the only module that uses pyslang. pyslang elaborates the design,
which gives resolved port directions, widths and parameter values, and keeps
exact source ranges for every piece of syntax, which the rewriter needs.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from pyslang import DiagnosticEngine, ast, syntax

from .errors import AbutError
from .model import Connection, Design, Direction, Instance, ModuleDef, Net, Span

_DIRECTIONS = {
    ast.ArgumentDirection.In: Direction.IN,
    ast.ArgumentDirection.Out: Direction.OUT,
    ast.ArgumentDirection.InOut: Direction.INOUT,
}


def load_design(files: list[Path], top: str) -> Design:
    files = [Path(f) for f in files]
    compilation = ast.Compilation()
    for f in files:
        if not f.is_file():
            raise AbutError(f"no such file: {f}")
        compilation.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f)))

    diagnostics = compilation.getAllDiagnostics()
    if any(d.isError() for d in diagnostics):
        report = DiagnosticEngine.reportAll(compilation.sourceManager, diagnostics)
        raise AbutError(f"the design has errors:\n{report}")

    return _Builder(compilation, files).build(top)


class _Builder:
    def __init__(self, compilation: ast.Compilation, files: list[Path]):
        self.compilation = compilation
        self.sm = compilation.sourceManager
        self.files = files
        # pyslang may report a file under a different spelling of its path;
        # always hand back the path the caller gave.
        self._by_resolved = {f.resolve(): f for f in files}

    def build(self, top_name: str) -> Design:
        root = self.compilation.getRoot()
        tops = {t.name: t for t in root.topInstances}
        if top_name not in tops:
            found = ", ".join(sorted(tops)) or "none"
            raise AbutError(f"top module '{top_name}' not found (top modules found: {found})")
        top = tops[top_name]
        counts = self._count_instances(top)

        top_ports = {p.name for p in top.body.portList}
        nets: dict[str, Net] = {}
        instances: dict[str, Instance] = {}
        modules: dict[str, ModuleDef] = {}
        first_instance: int | None = None

        for member in top.body:
            if member.kind == ast.SymbolKind.InstanceArray:
                raise AbutError(f"instance arrays are not supported yet: {member.name}")
            if member.kind in (ast.SymbolKind.Net, ast.SymbolKind.Variable):
                nets[member.name] = Net(
                    name=member.name,
                    width=member.type.bitWidth,
                    is_top_port=member.name in top_ports,
                )
                continue
            if member.kind != ast.SymbolKind.Instance:
                continue

            inst = self._instance(member)
            instances[inst.name] = inst
            hier = member.syntax.parent  # the whole `mod u_x (...);` statement
            start = hier.sourceRange.start.offset
            first_instance = start if first_instance is None else min(first_instance, start)

            definition = member.definition
            if definition.name not in modules:
                modules[definition.name] = self._module(definition, counts[definition.name])

            for pc in member.portConnections:
                self._connection(member.name, pc, nets)

        top_file = self._file(top.body.definition.syntax.sourceRange.start)
        text = top_file.read_bytes()
        if first_instance is None:
            raise AbutError(f"top module '{top_name}' has no instances")
        # New declarations go on their own line, just before the first instance.
        decl_insert = text.rfind(b"\n", 0, first_instance) + 1

        return Design(
            top=top_name,
            top_file=top_file,
            decl_insert=decl_insert,
            instances=instances,
            modules=modules,
            nets=nets,
            files=self.files,
        )

    def _count_instances(self, top) -> Counter:
        counts: Counter = Counter()

        def walk(scope):
            for member in scope:
                if member.kind == ast.SymbolKind.Instance:
                    counts[member.definition.name] += 1
                    walk(member.body)
                elif member.kind == ast.SymbolKind.InstanceArray:
                    for element in member.elements:
                        counts[element.definition.name] += 1
                        walk(element.body)
                elif member.kind in (ast.SymbolKind.GenerateBlock,):
                    walk(member)
                elif member.kind == ast.SymbolKind.GenerateBlockArray:
                    for entry in member.entries:
                        walk(entry)

        walk(top.body)
        return counts

    def _instance(self, member) -> Instance:
        s = member.syntax  # HierarchicalInstanceSyntax: `u_x (...)`
        kinds = [type(c).__name__ for c in s.connections]
        return Instance(
            name=member.name,
            module=member.definition.name,
            file=self._file(s.sourceRange.start),
            close_paren=s.closeParen.location.offset,
            has_connections=any(k != "Token" for k in kinds),
            uses_ordered_ports="OrderedPortConnectionSyntax" in kinds,
        )

    def _module(self, definition, count: int) -> ModuleDef:
        s = definition.syntax
        ports = s.header.ports
        ports_end = ports_close = None
        if ports is not None and type(ports).__name__ == "AnsiPortListSyntax":
            ports_close = ports.closeParen.location.offset
            port_nodes = [p for p in ports.ports if type(p).__name__ != "Token"]
            if port_nodes:
                ports_end = port_nodes[-1].sourceRange.end.offset
        port_names = set()
        if ports is not None:
            port_names = {
                str(p.declarator.name).strip()
                for p in ports.ports
                if hasattr(p, "declarator")
            }
        return ModuleDef(
            name=definition.name,
            file=self._file(s.sourceRange.start),
            port_names=port_names,
            ports_end=ports_end,
            ports_close=ports_close,
            endmodule=s.endmodule.location.offset,
            instance_count=count,
        )

    def _connection(self, instance: str, pc, nets: dict[str, Net]) -> None:
        expr = pc.expression
        if expr is None:
            return  # unconnected port
        # Output ports are modeled as an assignment to the connected expression.
        target = expr.left if expr.kind == ast.ExpressionKind.Assignment else expr
        if target.kind != ast.ExpressionKind.NamedValue:
            if _is_constant(target):
                return  # tied off, nothing to route
            raise AbutError(
                f"{instance}.{pc.port.name}: only plain net names are supported in "
                f"port connections for now, got `{_text(target)}`"
            )
        net = nets.get(target.symbol.name)
        if net is None:
            raise AbutError(
                f"{instance}.{pc.port.name}: `{target.symbol.name}` is not declared "
                "in the top module"
            )
        r = target.sourceRange
        net.connections.append(
            Connection(
                instance=instance,
                port=pc.port.name,
                direction=_DIRECTIONS[pc.port.direction],
                width=pc.port.type.bitWidth,
                expr=Span(self._file(r.start), r.start.offset, r.end.offset),
            )
        )

    def _file(self, location) -> Path:
        path = Path(self.sm.getFileName(location))
        return self._by_resolved.get(path.resolve(), path)


def _is_constant(expr) -> bool:
    return expr.kind in (
        ast.ExpressionKind.IntegerLiteral,
        ast.ExpressionKind.UnbasedUnsizedIntegerLiteral,
    )


def _text(expr) -> str:
    return str(expr.syntax).strip() if expr.syntax is not None else str(expr.kind)
