"""Read SystemVerilog with pyslang and build the design model.

This is the only module that uses pyslang. pyslang elaborates the design,
which gives resolved port directions, widths and parameter values, and keeps
exact source ranges for every piece of syntax, which the rewriter needs.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from pyslang import Bag, DiagnosticEngine, Diags, SourceManager, ast, driver, parsing, syntax

from .errors import AbutError
from .filelist import Sources
from .model import (
    PORT,
    Connection,
    Copy,
    Declaration,
    Design,
    Direction,
    Instance,
    ModuleDef,
    Net,
    Span,
    Use,
)
from .parts import NetType, Part, Step

_DIRECTIONS = {
    ast.ArgumentDirection.In: Direction.IN,
    ast.ArgumentDirection.Out: Direction.OUT,
    ast.ArgumentDirection.InOut: Direction.INOUT,
}
# What a port of the top module is to the net inside.
_SEEN_FROM_INSIDE = {
    Direction.IN: Direction.OUT,
    Direction.OUT: Direction.IN,
    Direction.INOUT: Direction.INOUT,
}

_REFERENCES = (ast.ExpressionKind.NamedValue, ast.ExpressionKind.HierarchicalValue)
_DECLARATIONS = ("DataDeclarationSyntax", "NetDeclarationSyntax")
_CONSTANTS = (ast.SymbolKind.Parameter, ast.SymbolKind.EnumValue, ast.SymbolKind.Genvar)
_SELECTS = (
    ast.ExpressionKind.ElementSelect,
    ast.ExpressionKind.RangeSelect,
    ast.ExpressionKind.MemberAccess,
)


def load_design(
    sources: Sources | Sequence[Path],
    top: str,
    open_instances: Collection[str] = (),
    open_modules: Collection[str] = (),
    allow_missing: bool = False,
) -> Design:
    """Elaborate a design, given as `Sources` or only its files.

    `open_instances` are paths of instances to look inside, such as `u_cl`. Any that do not
    exist are left out. `open_modules` opens every instance of a module. `allow_missing`
    accepts instances of modules that have no source.
    """
    if not isinstance(sources, Sources):
        sources = Sources([Path(f) for f in sources])
    source_manager = SourceManager()  # it has the text, so it has to outlive the compilation
    compilation, files = _parse(sources, source_manager)
    diagnostics = list(compilation.getAllDiagnostics())
    unknown = [d for d in diagnostics if d.code == Diags.UnknownModule]
    if allow_missing:
        diagnostics = [d for d in diagnostics if d.code != Diags.UnknownModule]
    if any(d.isError() for d in diagnostics):
        report = DiagnosticEngine.reportAll(compilation.sourceManager, diagnostics)
        if unknown and not allow_missing:
            report += ("\nto go on without the source of unknown modules, use "
                       "--allow-missing-modules")
        raise AbutError(f"the design has errors:\n{report}")

    root = compilation.getRoot()
    tops = {t.name: t for t in root.topInstances}
    if top not in tops:
        found = ", ".join(sorted(tops)) or "none"
        raise AbutError(f"top module '{top}' not found (top modules found: {found})")

    counts = _count_instances(tops[top])
    reaching = _reaching_names(compilation, tops[top])
    missing = _missing_instances(tops[top], tops[top]) if unknown else []

    def build(symbol, path: str, parent: Design | None) -> Design:
        builder = _Builder(compilation, files, tops[top], path, counts, reaching, missing)
        design = builder.build(symbol)
        design.parent = parent
        for inst in design.instances.values():
            if inst.name in open_instances or inst.module in open_modules:
                child = builder.children[inst.name]
                design.wrappers[inst.name] = build(child, inst.name, design)
        return design

    design = build(tops[top], "", None)
    design.other_users = _other_users(compilation, {top, *counts})
    design.missing_modules = sorted({m.symbol.definitionName for m in missing})
    opened = {scope.top for scope in design.scopes()} - {design.top}
    for name in open_modules:
        if name not in opened:
            raise AbutError(f"module `{name}` cannot be opened: it has no instances in the top "
                            "module, or in another module that is opened")
    return design


def _parse(sources: Sources,
           source_manager: SourceManager) -> tuple[ast.Compilation, list[Path]]:
    """Read the files, and find missing modules in the libraries. Returns all files it read."""
    loader = driver.SourceLoader(source_manager)
    for d in sources.include_dirs:
        if not Path(d).is_dir():
            raise AbutError(f"no such include directory: {d}")
        source_manager.addUserDirectories(str(d))
    # pyslang follows symbolic links, but the output has the names that the user knows.
    known: dict[Path, Path] = {}
    for f in sources.files:
        if not f.is_file():
            raise AbutError(f"no such file: {f}")
        if known.setdefault(f.resolve(), f) is f:  # lists can name a file twice
            loader.addFiles(str(f))
    for f in sources.library_files:
        if known.setdefault(f.resolve(), f) is f:
            loader.addLibraryFiles("", str(f))
    for d in sources.library_dirs:
        loader.addSearchDirectories(str(d))
        for f in d.iterdir():
            known.setdefault(f.resolve(), f)
    for extension in sources.library_extensions:
        loader.addSearchExtension(extension)

    preprocessor = parsing.PreprocessorOptions()
    preprocessor.predefines = list(sources.defines)
    compilation = ast.Compilation()
    files = []
    for tree in loader.loadAndParseSources(Bag([preprocessor])):
        compilation.addSyntaxTree(tree)
        assert isinstance(tree.root, syntax.CompilationUnitSyntax)
        # Its start can be in an included file, but not its end.
        name = source_manager.getFullPath(tree.root.endOfFile.location.buffer)
        files.append(known[Path(name).resolve()])
    if loader.errors:
        raise AbutError("; ".join(loader.errors))
    return compilation, files


def _count_instances(top) -> Counter:
    """How many instances of each module are anywhere under the top module."""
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


def _reaching_names(compilation: ast.Compilation, top) -> list[ast.Expression] | None:
    """The names that may refer to a net of a module from inside the blocks in it.

    These are the hierarchical names. None if there may be others: a module that is declared
    inside another one can use the nets of the outer one by their plain names.
    """
    for definition in compilation.getDefinitions():
        parent = definition.syntax.parent if definition.syntax is not None else None
        if parent is not None and not isinstance(parent, syntax.CompilationUnitSyntax):
            return None
    found: list[ast.Expression] = []
    top.visit(lookup_table={ast.ExpressionKind.HierarchicalValue: found.append})
    return found


@dataclass(frozen=True)
class _Missing:
    """An instance of a module without source."""

    symbol: ast.UninstantiatedDefSymbol
    path: str  # from the top module


def _missing_instances(top, inside, own: bool = False) -> list[_Missing]:
    """The instances without source in an instance, or only those in its own module."""
    found = []

    def add(symbol) -> None:
        path = symbol.hierarchicalPath.removeprefix(f"{top.name}.")
        found.append(_Missing(symbol, path))

    def on_block(block) -> ast.VisitAction:
        return ast.VisitAction.Skip if block.isUninstantiated else ast.VisitAction.Advance

    visitors: dict[Any, Any] = {ast.SymbolKind.UninstantiatedDef: add,
                                ast.SymbolKind.GenerateBlock: on_block}
    if own:
        visitors[ast.SymbolKind.InstanceBody] = lambda _: ast.VisitAction.Skip
    for member in inside.body:
        member.visit(lookup_table=visitors)
    return found


def _other_users(compilation: ast.Compilation, used: set[str]) -> dict[str, list[str]]:
    """The modules that each module is used by, among those that are not in `used`.

    These may not be elaborated, so this reads their syntax.
    """
    users: dict[str, set[str]] = {}
    for definition in compilation.getDefinitions():
        if definition.name in used or definition.syntax is None:
            continue

        def visit(node, user=definition.name):
            if isinstance(node, syntax.HierarchyInstantiationSyntax):
                users.setdefault(node.type.valueText, set()).add(user)
            skip = isinstance(node, (syntax.ExpressionSyntax, syntax.StatementSyntax,
                                     syntax.HierarchyInstantiationSyntax))
            return ast.VisitAction.Skip if skip else ast.VisitAction.Advance

        definition.syntax.visit(visit)
    return {module: sorted(found) for module, found in users.items()}


@dataclass(frozen=True)
class _Piece:
    """A net, or a part of one, in an expression."""

    expr: ast.Expression  # the name with its selects
    name: ast.ValueExpressionBase
    part: Part
    low: int | None  # its lowest bit in the expression, or None if it is there twice or cut off
    sign_extended: bool


class _Builder:
    """Builds the model of one module: the top module, or a wrapper in it."""

    def __init__(self, compilation: ast.Compilation, files: list[Path], root, path: str,
                 counts: Counter, reaching: list[ast.Expression] | None,
                 missing: list[_Missing]):
        self.compilation = compilation
        self.root = root  # the top module's instance
        self.path = path
        self.counts = counts  # from `_count_instances`
        self.reaching = reaching  # from `_reaching_names`
        self.missing = missing  # from `_missing_instances`
        self.children: dict[str, ast.Symbol] = {}  # the pyslang symbol of each instance
        self.sm = compilation.sourceManager
        self.files = files
        # pyslang may report a file under a different spelling of its path;
        # always hand back the path the caller gave.
        self._by_resolved = {f.resolve(): f for f in files}
        self._by_reported: dict[str, Path | None] = {}  # the same, by the path pyslang reports
        self._texts: dict[Path, bytes] = {}
        self._port_types: dict[tuple, Any] = {}  # from `_port_types`, for the lists seen so far
        # The connections in the text of each instance, by port; `.*` is under "*".
        self._written: dict[tuple, dict[str, Any]] = {}
        self._symbols: dict[str, ast.Symbol] = {}  # the pyslang symbol of each net
        self._connected: set[tuple] = set()  # the names that are in a net's `connections`

    def _qualified(self, name: str) -> str:
        return f"{self.path}.{name}" if self.path else name

    @property
    def _module_text(self) -> str:
        return self.path or "the top module"

    def build(self, top) -> Design:
        # To evaluate the bounds of selects, which may use parameters.
        self._context = ast.EvalContext(ast.ASTContext(top.body, ast.LookupLocation.max))

        top_ports = {p.name: p.direction for p in top.body.portList
                     if p.kind == ast.SymbolKind.Port}
        nets: dict[str, Net] = {}
        instances: dict[str, Instance] = {}
        modules: dict[str, ModuleDef] = {}
        first_instance = None  # location of the first instance statement
        assigns = []  # the two sides and the syntax of each `assign` and `wire a = b;`

        for member in top.body:
            if member.kind == ast.SymbolKind.InstanceArray:
                raise AbutError("instance arrays are not supported yet: "
                                + self._qualified(member.name))
            if member.kind in (ast.SymbolKind.Net, ast.SymbolKind.Variable):
                self._symbols[member.name] = member
                net = Net(
                    name=member.name,
                    type=_net_type(member.type),
                    declaration=self._declaration(member),
                )
                nets[member.name] = net
                if member.name in top_ports:
                    net.connections.append(Connection(
                        instance=PORT,
                        port=member.name,
                        direction=_SEEN_FROM_INSIDE[_DIRECTIONS[top_ports[member.name]]],
                        width=net.type.width,
                        part=net.whole,
                        expr=net.declaration.span,
                    ))
                if member.kind == ast.SymbolKind.Net and member.initializer is not None:
                    assigns.append((member, member.initializer, member.syntax))
                continue
            if member.kind == ast.SymbolKind.ContinuousAssign:
                if member.delay is None and member.assignment.kind == ast.ExpressionKind.Assignment:
                    assigns.append((member.assignment.left, member.assignment.right,
                                    member.syntax))
                continue
            if member.kind != ast.SymbolKind.Instance:
                continue

            inst = self._instance(member)
            instances[inst.name] = inst
            self.children[inst.name] = member
            hier = member.syntax.parent  # the whole `mod u_x (...);` statement
            if first_instance is None:  # members come in source order
                first_instance = hier.sourceRange.start

            definition = member.definition
            if definition.name not in modules:
                modules[definition.name] = self._module(definition, self.counts[definition.name])

            for pc in member.portConnections:
                self._connection(member, pc, nets)

        copies: dict[str, Copy] = {}
        for left, right, statement in assigns:
            self._copy(left, right, statement, nets, copies)
        self._other_uses(top.body, nets)
        missing = _missing_instances(self.root, top, own=True) if self.missing else []
        self._check_missing(top, missing)

        if first_instance is None:
            if self.path:
                raise AbutError(f"{self.path} (module `{top.definition.name}`) has no blocks "
                                "inside it")
            raise AbutError(f"top module '{top.name}' has no instances")
        top_file = self._file(first_instance)
        decl_insert = 0
        if top_file is not None:
            # New declarations go on their own line, just before the first instance.
            text = self._text(top_file)
            decl_insert = text.rfind(b"\n", 0, first_instance.offset) + 1
            header = top.definition.syntax.header.sourceRange.end
            if self._file(header) == top_file and decl_insert < header.offset:
                decl_insert = first_instance.offset  # the module's header is on that line too

        return Design(
            top=top.definition.name,
            top_file=top_file,
            decl_insert=decl_insert,
            instances=instances,
            modules=modules,
            nets=nets,
            files=self.files,
            definitions={d.name for d in self.compilation.getDefinitions()},
            generated=self._generated(top.body),
            missing={m.path: m.symbol.definitionName for m in missing},
            copies=copies,
            path=self.path,
        )

    def _generated(self, scope, inside: bool = False) -> list[str]:
        """The instances in generate blocks. A loop repeats the same text, so they count once."""
        found: list[str] = []
        for member in scope:
            if member.kind in (ast.SymbolKind.Instance, ast.SymbolKind.InstanceArray):
                if inside:
                    name = self._qualified(member.name)
                    found.append(f"{name} at {self._place(member.location)}")
            elif member.kind == ast.SymbolKind.GenerateBlock:
                if not member.isUninstantiated:
                    found += self._generated(member, inside=True)
            elif member.kind == ast.SymbolKind.GenerateBlockArray:
                for entry in member.entries:
                    found += self._generated(entry, inside=True)
        return list(dict.fromkeys(found))

    def _instance(self, member) -> Instance:
        s = member.syntax  # HierarchicalInstanceSyntax: `u_x (...)`
        kinds = [type(c).__name__ for c in s.connections]
        name = s.parent.type.range
        return Instance(
            name=self._qualified(member.name),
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

    def _declaration(self, member) -> Declaration:
        s = member.syntax
        statement = s.parent if type(s).__name__ == "DeclaratorSyntax" else s
        start, end = statement.sourceRange.start, statement.sourceRange.end
        file = self._file(start, end)
        type_ = dimensions = None
        type_node = self._declared_type(statement)
        # The type or a dimension alone can come from a macro, as in "wire `REQ n;".
        pieces = [n for n in (type_node, *s.dimensions) if n is not None and str(n).strip()]
        ranges = [n.sourceRange for n in pieces]
        if type_node is not None and file is not None and all(
                self._file(r.start, r.end) == file for r in ranges):
            text = self._text(file)

            def source(node) -> str:
                return text[node.sourceRange.start.offset : node.sourceRange.end.offset].decode()

            type_ = str(type_node).strip() and source(type_node)
            if type(type_node).__name__ == "ImplicitTypeSyntax":  # `wire [7:0] n;`
                type_ = f"logic {type_}".strip()
            dimensions = "".join(f" {source(d)}" for d in s.dimensions)
        elif _is_vector(member.type):
            type_ = str(member.type.canonicalType)  # such as `logic signed[7:0]`
        # Repeating an enum would declare its values twice.
        if type_ is not None and re.search(r"\benum\b", type_):
            type_ = None
        return Declaration(type_, dimensions or "", Span(file, start.offset, end.offset))

    def _connection(self, member, pc, nets: dict[str, Net]) -> None:
        instance = self._qualified(member.name)
        port = f"{instance}.{pc.port.name}"
        if pc.port.kind == ast.SymbolKind.InterfacePort:
            raise AbutError(f"{port}: interfaces are not supported yet")
        expr = pc.expression
        if expr is None:
            return  # unconnected port

        # Output ports are modeled as an assignment to the connected expression.
        target = expr.left if expr.kind == ast.ExpressionKind.Assignment else expr
        width = pc.port.type.bitWidth
        # An output that is wider or narrower than its net is converted on the way.
        simple = target is expr or target.type.bitWidth == width

        def check(e) -> None:
            if not self._is_net(e) and e.symbol.kind not in _CONSTANTS:
                raise AbutError(f"{port}: `{_text(e)}` is not declared in {self._module_text}")

        target.visit(lookup_table=dict.fromkeys(_REFERENCES, check))

        for piece in self._parts(target):
            name, part = piece.name, piece.part
            self._connected.add(_key(name))
            expr_span, template = self._connection_edit(member.syntax, pc.port.name, name)
            nets[name.symbol.name].connections.append(
                Connection(
                    instance=instance,
                    port=pc.port.name,
                    direction=_DIRECTIONS[pc.port.direction],
                    width=width,
                    part=part,
                    expr=expr_span,
                    template=template,
                    port_low=piece.low if simple else None,
                    whole=self._span(piece.expr) if template == "{}" else expr_span,
                    sign_extended=piece.sign_extended,
                )
            )

    def _copy(self, left, right, statement, nets: dict[str, Net],
              copies: dict[str, Copy]) -> None:
        """Record an `assign` that only gives bits another name. Any other is logic.

        It can also set some of the bits to constants, which no connection is recorded for.
        """
        def pieces(expr) -> list[tuple[str, _Piece | None, Part, int]]:
            """The nets on one side; empty if there is anything else but constants."""
            if isinstance(expr, ast.Symbol):  # in `wire a = b;`
                net = nets[expr.name]
                return [(expr.name, None, net.whole, 0)] if net.type.packed else []
            if not expr.type.isIntegral:
                return []
            found: list[tuple[str, _Piece | None, Part, int]] = []
            assert isinstance(expr, ast.Expression)
            for piece in self._parts(expr):
                if piece.low is None:
                    return []
                found.append((piece.name.symbol.name, piece, piece.part, piece.low))
            covered = sum(part.width for _, _, part, _ in found) + self._constant_bits(expr)
            return found if covered == expr.type.bitWidth else []

        sources, targets = pieces(right), pieces(left)
        # A delay in a net's declaration applies to every `assign` to it.
        symbols = [left] if isinstance(left, ast.Symbol) else [
            piece.name.symbol for _, piece, _, _ in targets if piece is not None]
        if any(isinstance(s, ast.NetSymbol) and s.delay is not None for s in symbols):
            return
        if not sources or not targets:
            return
        width = sum(part.width for _, _, part, _ in targets)
        if width != right.type.bitWidth:
            return
        # Nets that copy each other have no source.
        reached = {name for name, *_ in targets}
        while more := {name for copy in copies.values() for name, _ in copy.targets
                       if copy.source.port in reached} - reached:
            reached |= more
        if any(name in reached for name, *_ in sources):
            return

        place = self._place(statement.sourceRange.start)
        whole = statement  # one statement can have several, as in `assign a = b, c = d;`
        while not isinstance(whole, (syntax.ContinuousAssignSyntax, syntax.NetDeclarationSyntax)):
            whole = whole.parent
        for source, piece, part, low in sources:
            assert piece is not None
            name = f"(assign at {place})"
            count = 1
            while name in copies:
                count += 1
                name = f"(assign at {place}, net {count})"
            edit = self._span(piece.name)
            copy = Copy(name, Connection(name, source, Direction.IN, part.width, part, edit,
                                         whole=self._span(piece.expr)), [],
                        whole.sourceRange.start.offset)
            nets[source].connections.append(copy.source)
            self._connected.add(_key(piece.name))
            for target, _, to, at in targets:
                here, there = Part(low, part.width), Part(at, to.width)
                if here.overlaps(there):
                    common = here.common(there)
                    driven = Part(to.low + common.low - at, common.width)
                    connection = Connection(name, target, Direction.OUT, common.width, driven,
                                            edit, port_low=common.low - low)
                    copy.targets.append((target, connection))
                    nets[target].connections.append(connection)
            copies[name] = copy
        self._connected.update(_key(p.name) for _, p, _, _ in targets if p is not None)

    def _is_net(self, expr) -> bool:
        return self._symbols.get(expr.symbol.name) is expr.symbol

    def _span(self, expr) -> Span:
        start, end = expr.sourceRange.start, expr.sourceRange.end
        return Span(self._file(start, end), start.offset, end.offset)

    def _parts(self, expr, low: int | None = 0, extended: bool = False) -> Iterator[_Piece]:
        """The nets, or parts of nets, that an expression joins together.

        Anything that computes a value is logic, which `_other_uses` records.
        """
        if expr.kind == ast.ExpressionKind.Conversion:
            before, after = expr.operand.type.bitWidth, expr.type.bitWidth
            yield from self._parts(expr.operand, low if before <= after else None,
                                   extended or before < after)
        elif expr.kind == ast.ExpressionKind.Concatenation:
            at = sum(operand.type.bitWidth for operand in expr.operands)
            for operand in expr.operands:
                at -= operand.type.bitWidth
                yield from self._parts(operand, None if low is None else low + at)
        elif expr.kind == ast.ExpressionKind.Replication:
            yield from self._parts(expr.concat, None)
        elif found := self._part(expr):
            yield _Piece(expr, *found, low, extended and expr.type.isSigned)

    def _constant_bits(self, expr) -> int:
        """How many bits of a concatenation are constants."""
        if expr.kind == ast.ExpressionKind.Conversion and (
                expr.operand.type.bitWidth == expr.type.bitWidth):
            return self._constant_bits(expr.operand)
        if expr.kind != ast.ExpressionKind.Concatenation:
            return 0
        return sum(
            self._constant_bits(operand)
            or (0 if operand.eval(self._context).value is None else operand.type.bitWidth)
            for operand in expr.operands)

    def _part(self, expr) -> tuple[ast.ValueExpressionBase, Part] | None:
        """The net and bits that a name with constant selects refers to."""
        steps: list[Step] = []
        while expr.kind in _SELECTS:
            step = self._step(expr)
            if step is None:
                return None
            steps.insert(0, step)
            expr = expr.value
        if expr.kind not in _REFERENCES or not self._is_net(expr):
            return None
        part = _net_type(expr.symbol.type).locate(steps)
        return (expr, part) if part else None

    def _step(self, expr) -> Step | None:
        def constant(e) -> int | None:
            value = e.eval(self._context).value
            try:
                return None if value is None else int(value)
            except (TypeError, ValueError):  # it has unknown bits
                return None

        if expr.kind == ast.ExpressionKind.MemberAccess:
            return expr.member.name
        if expr.kind == ast.ExpressionKind.ElementSelect:
            return constant(expr.selector)
        first, last = constant(expr.left), constant(expr.right)
        if first is None or last is None:
            return None
        if expr.selectionKind == ast.RangeSelectionKind.IndexedUp:  # [first +: size]
            return first, first + last - 1
        if expr.selectionKind == ast.RangeSelectionKind.IndexedDown:
            return first, first - last + 1
        return first, last

    def _connection_edit(self, syntax, port: str, target) -> tuple[Span, str]:
        """Where and how to connect another net to `port`; see `Connection`."""
        def span(start, end) -> Span:
            return Span(self._file(start, end), start.offset, end.offset)

        close = syntax.closeParen.location
        key = close.buffer, close.offset
        if key not in self._written:  # once for each instance, as it can have many ports
            self._written[key] = {
                "*" if type(c).__name__ == "WildcardPortConnectionSyntax" else c.name.valueText: c
                for c in syntax.connections
                if type(c).__name__ in ("WildcardPortConnectionSyntax",
                                        "NamedPortConnectionSyntax")}
        written = self._written[key]
        if port in written:
            if not written[port].openParen:
                end = written[port].name.range.end
                return span(end, end), "({})"
        elif "*" in written:
            return span(close, close), f", .{port}({{}})"
        return span(target.sourceRange.start, target.sourceRange.end), "{}"

    def _other_uses(self, body, nets: dict[str, Net]) -> None:
        """Record every use of a net that is not one of its `connections`."""
        driven: set[tuple] = set()
        parts: dict[tuple, Part] = {}  # for names inside a select with constant bounds

        # The visitor reaches an assignment or a select before the names inside it.
        # It also models connections to output and inout ports as assignments.
        def on_assignment(expr) -> None:
            driven.update(_key(e) for e in _targets(expr) if self._is_net(e))

        def on_select(expr) -> None:
            found = self._part(expr)
            if found:
                parts.setdefault(_key(found[0]), found[1])  # the outermost select

        def on_reference(expr, missing: _Missing | None = None) -> None:
            key = _key(expr)
            if not self._is_net(expr) or key in self._connected:
                return
            net = nets[expr.symbol.name]
            uses = net.other_drivers if key in driven else net.other_reads
            place = self._place(expr.sourceRange.start)
            if missing is not None:
                place += f" ({missing.path}, which has no source)"
            use = Use(place, parts.get(key, net.whole), missing is not None)
            if use not in uses:  # a generate loop repeats the same text
                uses.append(use)

        # The visitor does not look at the connections of instances without source.
        for missing in self.missing:
            for connection in missing.symbol.portConnections:
                connection.expr.visit(lookup_table={
                    **dict.fromkeys(_SELECTS, on_select),
                    **dict.fromkeys(_REFERENCES, partial(on_reference, missing=missing)),
                })

        visitors: dict[Any, Any] = {
            ast.ExpressionKind.Assignment: on_assignment,
            **dict.fromkeys(_SELECTS, on_select),
            **dict.fromkeys(_REFERENCES, on_reference),
        }
        if self.reaching is None or any(self._is_net(e) for e in self.reaching):
            self.root.visit(lookup_table=visitors)  # the names can be anywhere
            return
        # Most of a design is inside the blocks, and none of it uses these nets.
        visitors[ast.SymbolKind.InstanceBody] = lambda _: ast.VisitAction.Skip
        for member in body:
            member.visit(lookup_table=visitors)

    def _check_missing(self, top, own: list[_Missing]) -> None:
        """Reject what hides the use of a net by an instance without source."""
        for missing in own:
            written = missing.symbol.syntax
            assert isinstance(written, syntax.HierarchicalInstanceSyntax)
            kinds = [type(c).__name__ for c in written.connections]
            if "WildcardPortConnectionSyntax" in kinds:
                raise AbutError(
                    f"{missing.path} connects with `.*` at {self._place(missing.symbol.location)}, "
                    f"and module `{missing.symbol.definitionName}` has no source to tell which "
                    "nets that is; write an empty module with its ports")

        # pyslang gives no expression for one that has a name inside such an instance.
        prefix = f"{self.path}." if self.path else ""
        inside = {m.path.removeprefix(prefix): m for m in self.missing
                  if m.path.startswith(prefix)}

        def visit(node) -> ast.VisitAction:
            if isinstance(node, syntax.DefParamSyntax):
                return ast.VisitAction.Skip
            if isinstance(node, syntax.ScopedNameSyntax):
                name = re.sub(r"\s", "", str(node))
                for path, missing in inside.items():
                    if name.startswith((f"{path}.", f"{path}[")):
                        raise AbutError(
                            f"`{name}` at {self._place(node.sourceRange.start)} is inside "
                            f"{missing.path}, and module `{missing.symbol.definitionName}` has no "
                            "source; write an empty module that has it")
                return ast.VisitAction.Skip
            return ast.VisitAction.Advance

        if inside:
            top.definition.syntax.visit(visit)

    def _declared_type(self, statement):
        """The syntax of the type in a net's or a port's declaration, or None if there is none."""
        kind = type(statement).__name__
        if kind in _DECLARATIONS:
            return statement.type
        if kind == "PortDeclarationSyntax":
            return getattr(statement.header, "dataType", None)
        if kind != "ImplicitAnsiPortSyntax":
            return None
        start = statement.sourceRange.start
        key = start.buffer, start.offset
        if key not in self._port_types:  # find those of the whole list, as it can be long
            self._port_types.update(_port_types(statement.parent))
        return self._port_types[key]

    def _text(self, file: Path) -> bytes:
        if file not in self._texts:
            self._texts[file] = file.read_bytes()
        return self._texts[file]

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
            name = self.sm.getFileName(location)
            if name not in self._by_reported:
                self._by_reported[name] = self._by_resolved.get(Path(name).resolve())
            found.add(self._by_reported[name])
        return found.pop() if len(found) == 1 else None


def _port_types(port_list) -> dict[tuple, Any]:
    """The syntax of the type of each port in an ANSI port list, or None, by where the port is."""
    # In `input req_t a, b`, the second port has the direction and type of the first.
    types: dict[tuple, Any] = {}
    found = None
    for port in port_list.ports:
        header = getattr(port, "header", None)
        if header is None:  # a comma
            continue
        if str(header).strip():
            found = getattr(header, "dataType", None)
        start = port.sourceRange.start
        types[start.buffer, start.offset] = found
    return types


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

    A `logic` vector does not convert to an unpacked type, and it rounds a real number.
    """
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


def _key(expr) -> tuple:
    """Identifies one use of a name in the source."""
    start = expr.sourceRange.start
    return expr.symbol.name, start.buffer, start.offset


def _is_vector(type_) -> bool:
    """Whether a type is made of plain bits, with any number of packed dimensions."""
    type_ = type_.canonicalType
    while type(type_).__name__ == "PackedArrayType":
        type_ = type_.elementType.canonicalType
    return type(type_).__name__ in ("ScalarType", "PredefinedIntegerType")


def _net_type(type_) -> NetType:
    type_ = type_.canonicalType
    kind = type(type_).__name__
    problem = _type_problem(type_)
    width = max(type_.bitstreamWidth, 1)  # 0 for a string
    if kind in ("PackedArrayType", "FixedSizeUnpackedArrayType"):
        return NetType(width, type_.isIntegral, problem, (type_.range.left, type_.range.right),
                       _net_type(type_.elementType))
    if kind in ("PackedStructType", "PackedUnionType", "UnpackedStructType"):
        fields, end = [], 0
        for f in type_:
            if f.kind == ast.SymbolKind.Field:
                inner = _net_type(f.type)
                fields.append((f.name, f.bitOffset if type_.isIntegral else end, inner))
                end += inner.width
        return NetType(width, type_.isIntegral, problem, fields=tuple(fields))
    if type_.isIntegral and width > 1:  # an enum, or a type such as `int`
        return NetType(width, True, problem, (width - 1, 0), NetType(1), is_enum=type_.isEnum)
    return NetType(width, type_.isIntegral, problem, is_enum=type_.isEnum)


def _text(expr) -> str:
    return str(expr.syntax).strip() if expr.syntax is not None else str(expr.kind)
