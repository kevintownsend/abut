"""Read SystemVerilog with pyslang and build the design model.

This is the only module that uses pyslang. pyslang elaborates the design,
which gives resolved port directions, widths and parameter values, and keeps
exact source ranges for every piece of syntax, which the rewriter needs.
"""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from pyslang import Bag, DiagnosticEngine, SourceManager, ast, parsing, syntax

from .errors import AbutError
from .model import Connection, Design, Direction, Instance, ModuleDef, Net, Span

_DIRECTIONS = {
    ast.ArgumentDirection.In: Direction.IN,
    ast.ArgumentDirection.Out: Direction.OUT,
    ast.ArgumentDirection.InOut: Direction.INOUT,
}

_REFERENCES = (ast.ExpressionKind.NamedValue, ast.ExpressionKind.HierarchicalValue)
_SELECTS = (
    ast.ExpressionKind.ElementSelect,
    ast.ExpressionKind.RangeSelect,
    ast.ExpressionKind.MemberAccess,
)


def load_design(
    files: list[Path],
    top: str,
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
) -> Design:
    """Elaborate `files`. Each define is `NAME` (meaning 1) or `NAME=VALUE`."""
    files = [Path(f) for f in files]
    source_manager = SourceManager()
    for d in include_dirs:
        if not Path(d).is_dir():
            raise AbutError(f"no such include directory: {d}")
        source_manager.addUserDirectories(str(d))
    preprocessor = parsing.PreprocessorOptions()
    preprocessor.predefines = list(defines)
    options = Bag([preprocessor])

    compilation = ast.Compilation()
    for f in files:
        if not f.is_file():
            raise AbutError(f"no such file: {f}")
        compilation.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f), source_manager, options))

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
        symbols: dict[str, ast.Symbol] = {}  # the pyslang symbol of each net
        instances: dict[str, Instance] = {}
        modules: dict[str, ModuleDef] = {}
        first_instance = None  # location of the first instance statement

        for member in top.body:
            if member.kind == ast.SymbolKind.InstanceArray:
                raise AbutError(f"instance arrays are not supported yet: {member.name}")
            if member.kind in (ast.SymbolKind.Net, ast.SymbolKind.Variable):
                symbols[member.name] = member
                nets[member.name] = Net(
                    name=member.name,
                    width=member.type.bitstreamWidth,
                    is_top_port=member.name in top_ports,
                    type_problem=_type_problem(member.type),
                )
                continue
            if member.kind != ast.SymbolKind.Instance:
                continue

            inst = self._instance(member)
            instances[inst.name] = inst
            hier = member.syntax.parent  # the whole `mod u_x (...);` statement
            if first_instance is None:  # members come in source order
                first_instance = hier.sourceRange.start

            definition = member.definition
            if definition.name not in modules:
                modules[definition.name] = self._module(definition, counts[definition.name])

            for pc in member.portConnections:
                self._connection(member, pc, nets)

        self._other_uses(top, nets, symbols)

        if first_instance is None:
            raise AbutError(f"top module '{top_name}' has no instances")
        top_file = self._file(first_instance)
        decl_insert = 0
        if top_file is not None:
            # New declarations go on their own line, just before the first instance.
            text = top_file.read_bytes()
            decl_insert = text.rfind(b"\n", 0, first_instance.offset) + 1

        return Design(
            top=top_name,
            top_file=top_file,
            decl_insert=decl_insert,
            instances=instances,
            modules=modules,
            nets=nets,
            files=self.files,
            definitions={d.name for d in self.compilation.getDefinitions()},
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
        name = s.parent.type.range
        return Instance(
            name=member.name,
            module=member.definition.name,
            file=self._file(s.closeParen.location),
            close_paren=s.closeParen.location.offset,
            has_connections=any(k != "Token" for k in kinds),
            uses_ordered_ports="OrderedPortConnectionSyntax" in kinds,
            module_name=Span(
                self._file(name.start, name.end), name.start.offset, name.end.offset
            ),
            parameters=tuple(
                (p.name, str(p.value if hasattr(p, "value") else p.targetType.type))
                for p in member.body.parameters
                if not p.isLocalParam
            ),
        )

    def _module(self, definition, count: int) -> ModuleDef:
        s = definition.syntax
        ports = s.header.ports
        ports_end = ports_close = None
        names = [s.header.name.range]
        if s.blockName is not None:
            names.append(s.blockName.name.range)
        copied = [s.sourceRange.start, s.sourceRange.end]
        copied += [location for n in names for location in (n.start, n.end)]
        edited = [s.endmodule.location]  # everywhere a feedthrough adds text
        if ports is not None and type(ports).__name__ == "AnsiPortListSyntax":
            ports_close = ports.closeParen.location.offset
            edited.append(ports.closeParen.location)
            port_nodes = [p for p in ports.ports if type(p).__name__ != "Token"]
            if port_nodes:
                end = port_nodes[-1].sourceRange.end
                ports_end = end.offset
                edited.append(end)
        port_names = set()
        if ports is not None:
            port_names = {
                str(p.declarator.name).strip()
                for p in ports.ports
                if hasattr(p, "declarator")
            }
        return ModuleDef(
            name=definition.name,
            file=self._file(*edited),
            port_names=port_names,
            ports_end=ports_end,
            ports_close=ports_close,
            endmodule=s.endmodule.location.offset,
            start=s.sourceRange.start.offset,
            end=s.sourceRange.end.offset,
            can_copy=self._file(*copied, *edited) is not None,
            name_spans=[(n.start.offset, n.end.offset) for n in names],
            instance_count=count,
        )

    def _connection(self, member, pc, nets: dict[str, Net]) -> None:
        instance = member.name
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
        expr_span, template = self._connection_edit(member.syntax, pc.port.name, target)
        net.connections.append(
            Connection(
                instance=instance,
                port=pc.port.name,
                direction=_DIRECTIONS[pc.port.direction],
                width=pc.port.type.bitWidth,
                expr=expr_span,
                template=template,
            )
        )

    def _connection_edit(self, syntax, port: str, target) -> tuple[Span, str]:
        """Where and how to connect another net to `port`; see `Connection`."""
        def span(start, end) -> Span:
            return Span(self._file(start, end), start.offset, end.offset)

        wildcard = False
        for c in syntax.connections:
            kind = type(c).__name__
            if kind == "WildcardPortConnectionSyntax":
                wildcard = True
            elif kind == "NamedPortConnectionSyntax" and c.name.valueText == port:
                if not c.openParen:
                    end = c.name.range.end
                    return span(end, end), "({})"
                wildcard = False
                break
        if wildcard:
            close = syntax.closeParen.location
            return span(close, close), f", .{port}({{}})"
        return span(target.sourceRange.start, target.sourceRange.end), "{}"

    def _other_uses(self, top, nets: dict[str, Net], symbols: dict[str, ast.Symbol]) -> None:
        """Record every use of a net that is not one of its `connections`."""
        def key(expr) -> tuple:
            start = expr.sourceRange.start
            return expr.symbol.name, start.buffer, start.offset

        def is_net(expr) -> bool:
            return symbols.get(expr.symbol.name) is expr.symbol

        # Expressions already in `connections`. A direct child's connections are
        # plain names, so each is a single reference.
        direct = set()
        for member in top.body:
            if member.kind == ast.SymbolKind.Instance:
                for pc in member.portConnections:
                    direct |= {key(e) for e in _targets(pc.expression)}
                    if pc.expression is not None and pc.expression.kind in _REFERENCES:
                        direct.add(key(pc.expression))

        driven = set()

        # The visitor reaches an assignment before the names inside it. It also
        # models connections to output and inout ports as assignments.
        def on_assignment(expr) -> None:
            driven.update(key(e) for e in _targets(expr) if is_net(e))

        def on_reference(expr) -> None:
            if not is_net(expr) or key(expr) in direct:
                return
            net = nets[expr.symbol.name]
            uses = net.other_drivers if key(expr) in driven else net.other_reads
            place = self._place(expr.sourceRange.start)
            if place not in uses:  # a generate loop repeats the same text
                uses.append(place)

        top.visit(lookup_table={
            ast.ExpressionKind.Assignment: on_assignment,
            **dict.fromkeys(_REFERENCES, on_reference),
        })

    def _place(self, location) -> str:
        location = self.sm.getFullyExpandedLoc(location)
        return f"{Path(self.sm.getFileName(location)).name}:{self.sm.getLineNumber(location)}"

    def _file(self, *locations) -> Path | None:
        """The input file all of `locations` are in, or None if they cannot be edited.

        Text from a macro expansion or an included file has offsets that do not
        refer to any input file.
        """
        found = set()
        for location in locations:
            if self.sm.isMacroLoc(location):
                return None
            path = Path(self.sm.getFileName(location))
            found.add(self._by_resolved.get(path.resolve()))
        return found.pop() if len(found) == 1 else None


def _targets(expr) -> list:
    """The names an assignment writes to; empty for any other expression."""
    if expr is None or expr.kind != ast.ExpressionKind.Assignment:
        return []
    names, todo = [], [expr.left]
    while todo:
        e = todo.pop()
        if e.kind in _REFERENCES:
            names.append(e)
        elif e.kind == ast.ExpressionKind.Concatenation:
            todo += e.operands
        elif e.kind in _SELECTS:
            todo.append(e.value)
    return names


def _type_problem(type_) -> str | None:
    """Why `logic` ports cannot carry a type, as the end of "the net ...", or None.

    A `logic` vector does not convert back to an enum without a cast, nor to an
    unpacked type at all, and it rounds a real number.
    """
    if type_.isEnum:
        return "is an enum, which cannot pass through a feedthrough yet unless in a packed struct"
    if type_.isIntegral:
        return None
    if type_.isFloating:
        kind = "a real number"
    elif type_.isString:
        kind = "a string"
    elif type_.isUnpackedArray:
        kind = "an unpacked array"
    elif type_.isUnpackedStruct:
        kind = "an unpacked struct"
    else:
        kind = f"of type `{type_}`"
    return f"is {kind}; only packed types can pass through a feedthrough"


def _is_constant(expr) -> bool:
    return expr.kind in (
        ast.ExpressionKind.IntegerLiteral,
        ast.ExpressionKind.UnbasedUnsizedIntegerLiteral,
    )


def _text(expr) -> str:
    return str(expr.syntax).strip() if expr.syntax is not None else str(expr.kind)
