"""Apply a plan by editing the original SystemVerilog text.

The rewriter makes small insertions and replacements at source offsets the
frontend recorded, so everything it does not touch (formatting, comments,
macros, `ifdef`s) comes through unchanged. Regenerating the files from the
elaborated design would lose all of that.
"""

import itertools
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .errors import AbutError
from .hierarchy import is_port
from .model import Connection, Declaration, Design, ModuleDef, Span
from .planner import Feedthrough, Layout, Plan, feedthrough_ports, logic

_LINE_LENGTH = 100  # for the lines that abut writes


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    text: str


def rewrite(design: Design, plan: Plan) -> dict[Path, str]:
    """Return the new text of every design file, keyed by its original path."""
    sources = {f: f.read_bytes() for f in design.files}
    scopes = list(design.scopes())
    modules = {name: m for scope in scopes for name, m in scope.modules.items()}
    instances = {name: i for scope in scopes for name, i in scope.instances.items()}
    edits: dict[Path, list[Edit]] = defaultdict(list)

    # 1. Add the feedthroughs to each module, or to a copy of it.
    copies: dict[str, list[str]] = defaultdict(list)
    for layout in plan.layouts:
        if not (layout.is_copy or layout.feedthroughs):
            continue
        module = modules[layout.module]
        editable = module.can_copy or not layout.is_copy
        file = _editable(module.file if editable else None, f"module `{module.name}`")
        module_edits = _feedthrough_edits(module, layout, plan, sources[file])
        if layout.is_copy:
            module_edits += [Edit(start, end, layout.name) for start, end in module.name_spans]
            shifted = [Edit(e.start - module.start, e.end - module.start, e.text)
                       for e in module_edits]
            text = _apply(file, sources[file][module.start : module.end], shifted).decode()
            copies[module.name].append(
                f"\n\n// abut: copy of {module.name} for {', '.join(layout.instances)}\n{text}"
            )
        else:
            edits[file] += module_edits
    for name, texts in copies.items():
        module = modules[name]
        file = _editable(module.file, f"module `{name}`")
        at = _after_line_comment(sources[file], module.end)
        edits[file].append(Edit(at, at, "".join(texts)))

    # 2. Declare the new nets in the top module and its wrappers.
    for scope in scopes:
        if any(n.scope == scope.path for n in plan.new_nets):
            file = _editable(scope.top_file, f"the first instance in `{scope.top}`")
            edits[file] += _declaration_edits(scope, plan, file, sources[file])

    # 3. Point each instance at its module, and connect its feedthrough ports.
    renamed: dict[Span, str] = {}
    for layout in plan.layouts:
        for name in layout.instances:
            inst = instances[name]
            if layout.is_copy:
                file = _editable(inst.module_name.file, f"the module name of instance {name}")
                if inst.module_name not in renamed:
                    edits[file].append(
                        Edit(inst.module_name.start, inst.module_name.end, layout.name)
                    )
                if renamed.setdefault(inst.module_name, layout.name) != layout.name:
                    raise AbutError(
                        f"instance {name} is declared in one statement with an instance that is "
                        "in another group; declare them in separate statements"
                    )
            if not layout.feedthroughs:
                continue
            if inst.uses_ordered_ports:
                raise AbutError(
                    f"instance {name} connects its ports by position; abut needs named "
                    "connections (`.port(net)`) to add feedthrough ports"
                )
            conns = []
            for feedthrough in layout.feedthroughs:
                in_port, out_port = feedthrough_ports(feedthrough)
                ft = plan.feedthrough(name, feedthrough)
                if layout.own_ports[feedthrough] is None:
                    in_net = ft.in_net if ft else "'0"
                    conns.append(f".{in_port}({in_net})")
                out_net = ft.out_net if ft else ""
                if ft and ft.to_enum:  # a concatenation takes plain bits, and needs no type name
                    out_net = f"{{{out_net}}}"
                conns.append(f".{out_port}({out_net})")
            sep = ", " if inst.has_connections else ""
            file = _editable(inst.file, f"instance {name}")
            edits[file].append(Edit(inst.close_paren, inst.close_paren, sep + ", ".join(conns)))

    # 4. Move each sink beyond a feedthrough onto the feedthrough's output. For an output
    # port of the module, move the driver instead.
    for split in plan.splits:
        conn = split.connection
        what = _connection_text(conn)
        file = _editable(conn.whole.file, what)
        text = split.pieces[0]
        if len(split.pieces) > 1:
            cast = ""
            if split.enum:
                cast = f"{_cast_type(split.enum, what)}'("
            text = _concatenation(split.pieces, sources[file], conn.whole.start, cast)
        edits[file].append(Edit(conn.whole.start, conn.whole.end, conn.template.format(text)))
    done = {id(split.connection) for split in plan.splits}
    for rc in plan.reconnects:
        conn = rc.connection
        if not rc.moves or id(conn) in done:
            continue  # it is already connected to this net, or has several
        what = _connection_text(conn)
        file = _editable(conn.expr.file, what)
        new_net = rc.new_net
        # A select of a cast is not allowed, but a select of plain bits needs no cast.
        if rc.enum and not sources[file][conn.expr.end :].lstrip().startswith(b"["):
            new_net = f"{_cast_type(rc.enum, what)}'({new_net})"
        edits[file].append(Edit(conn.expr.start, conn.expr.end, conn.template.format(new_net)))

    return {f: _apply(f, sources[f], edits.get(f, [])).decode() for f in design.files}


def _connection_text(conn: Connection) -> str:
    if is_port(conn.instance):
        return f"the {conn.instance[1:-1]}"
    return f"the connection to {conn.instance}.{conn.port}"


def _cast_type(declaration: Declaration, what: str) -> str:
    if declaration.type is None:
        raise _cannot_repeat(f"{what} needs a cast to the type of the net it reads")
    return declaration.type


def _concatenation(pieces: list[str], text: bytes, at: int, cast: str) -> str:
    """Join nets into one expression, with each on its own line if one line is too short."""
    before = len(text[text.rfind(b"\n", 0, at) + 1 : at])
    line = f"{cast}{{{', '.join(pieces)}}}{')' if cast else ''}"
    if before + len(line) <= _LINE_LENGTH:
        return line
    indent = _indent_at(text, at)
    lines = ",\n".join(f"{indent}    {piece}" for piece in pieces)
    return f"{cast}{{\n{lines}\n{indent}}}{')' if cast else ''}"


def _declaration_edits(design: Design, plan: Plan, file: Path, text: bytes) -> list[Edit]:
    """Declare the new nets, each with the type of the net it continues."""
    places: dict[int, list[str]] = defaultdict(list)
    before_assign: set[int] = set()  # in ascending order below, so that these share a block
    first_use = {n.name: len(text) for n in plan.new_nets if n.scope == design.path}
    for r in plan.reconnects:
        copy = design.copies.get(r.connection.instance)
        if copy and r.scope == design.path and r.new_net in first_use:
            first_use[r.new_net] = min(first_use[r.new_net], copy.start)
    passing: dict[str, list[Feedthrough]] = defaultdict(list)  # by the net's name here
    for ft in plan.feedthroughs:
        if ft.instance in design.instances:
            passing[ft.local].append(ft)
    for net in sorted(plan.new_nets, key=lambda n: first_use.get(n.name, len(text))):
        if net.scope != design.path:
            continue
        original, declaration = net.original, net.declaration
        if declaration.type is None:
            raise _cannot_repeat(f"net `{original}` needs another net of the same type")
        # Normally before the first instance, or before an earlier `assign` that uses it, but
        # not before what the type may depend on.
        after = declaration.span.file == file and declaration.span.start > design.decl_insert
        at = _after_line_comment(text, declaration.span.end) if after else design.decl_insert
        use = first_use[net.name]
        if use < at:
            line = text.rfind(b"\n", 0, use) + 1
            declared = declaration.span.end if declaration.span.file == file else 0
            at = min((p for p in before_assign if p >= declared),
                     default=line if line >= declared else use)
            before_assign.add(at)
        places[at].append(f"{declaration.type} {net.name}{declaration.dimensions};")
        for ft in passing[original] if after else ():
            inst = design.instances[ft.instance]
            if inst.file == file and inst.close_paren < declaration.span.start:
                raise AbutError(
                    f"net `{original}` is declared after {ft.instance}, which it passes "
                    "through; move its declaration up"
                )
    result = []
    for at, declarations in places.items():
        indent = _indent_at(text, at)
        lines = [f"{indent}// abut: nets driven by feedthroughs"]
        lines += [f"{indent}{d}" for d in declarations]
        block = "\n".join(lines)
        if at in before_assign:
            starts_line = at == 0 or text[at - 1 : at] == b"\n"
            result.append(Edit(at, at, f"{block}\n" if starts_line else f"\n{block}\n"))
            continue
        result.append(Edit(at, at, f"{block}\n\n" if at == design.decl_insert else f"\n{block}"))
    return result


def _feedthrough_edits(module: ModuleDef, layout: Layout, plan: Plan, text: bytes) -> list[Edit]:
    """Add a layout's feedthrough ports, and the wires or registers between them, to its module."""
    if not layout.feedthroughs:
        return []
    if module.ports_close is None:
        raise AbutError(
            f"module `{module.name}` needs a feedthrough but has no ANSI port list "
            f"(`module {module.name} (input ..., output ...);`); other styles are not supported yet"
        )
    indent = _indent_at(text, module.ports_end or module.endmodule)
    decls = []
    body = ""
    for name, width in layout.feedthroughs.items():
        in_port, out_port = feedthrough_ports(name)
        own_port = layout.own_ports[name]
        if own_port is None:
            decls.append(f"{indent}input  {logic(width)}{in_port}")
        else:
            in_port = own_port
        decls.append(f"{indent}output {logic(width)}{out_port}")
        nets = sorted({ft.net for i in layout.instances if (ft := plan.feedthrough(i, name))})
        if name in layout.inside:
            continue  # the blocks in this wrapper carry it
        registers = layout.registers[name]
        if not registers:
            body += (
                f"\n{indent}// abut: feedthrough for {', '.join(nets)}\n"
                f"{indent}assign {out_port} = {in_port};\n"
            )
            continue
        body += f"\n{indent}// abut: registered feedthrough for {', '.join(nets)}\n"
        stages = [in_port, *(f"ft_{name}_r{i}" for i in range(1, registers)), out_port]
        for stage in stages[1:-1]:
            body += f"{indent}{logic(width)}{stage};\n"
        body += f"{indent}always_ff @(posedge {layout.clock}) begin\n"
        for a, b in itertools.pairwise(stages):
            body += f"{indent}    {b} <= {a};\n"
        body += f"{indent}end\n"
    if module.ports_end is not None:
        ports = Edit(module.ports_end, module.ports_end, ",\n" + ",\n".join(decls))
    else:
        ports = Edit(module.ports_close, module.ports_close, "\n" + ",\n".join(decls) + "\n")
    return [ports, Edit(module.endmodule, module.endmodule, body)]


def write_outputs(new_text: dict[Path, str], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    names = [f.name for f in new_text]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise AbutError(f"input files share a name, cannot write them to one directory: {dupes}")
    written = []
    for f, text in new_text.items():
        target = out_dir / f.name
        if target.resolve() == f.resolve():
            raise AbutError(f"output would overwrite input file {f}")
        target.write_text(text)
        written.append(target)
    return written


def _apply(path: Path, text: bytes, edits: list[Edit]) -> bytes:
    # Apply from the end of the file backwards so earlier offsets stay valid.
    ordered = sorted(edits, key=lambda e: (e.start, e.end), reverse=True)
    for later, earlier in itertools.pairwise(ordered):
        if earlier.end > later.start:
            raise AbutError(f"internal error: overlapping edits in {path}")
    for e in ordered:
        text = text[: e.start] + e.text.encode() + text[e.end :]
    return text


def _after_line_comment(text: bytes, offset: int) -> int:
    """`offset`, or the end of its line if only a `//` comment follows it there."""
    end = text.find(b"\n", offset)
    end = len(text) if end < 0 else end
    rest = text[offset:end].strip()
    return end if rest.startswith(b"//") else offset


def _cannot_repeat(need: str) -> AbutError:
    return AbutError(
        f"{need}, but its declaration cannot be repeated; declare it outside macros and included "
        "files, with a typedef for any enum"
    )


def _editable(file: Path | None, what: str) -> Path:
    if file is None:
        raise AbutError(
            f"{what} must be edited, but its text comes from a macro or an included "
            "file; this is not supported yet"
        )
    return file


def _indent_at(text: bytes, offset: int) -> str:
    """The indentation of the line containing `offset`, or four spaces if none."""
    line_start = text.rfind(b"\n", 0, max(offset - 1, 0)) + 1
    line = text[line_start:offset]
    indent = line[: len(line) - len(line.lstrip(b" \t"))].decode()
    return indent or "    "
