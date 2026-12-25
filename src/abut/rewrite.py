"""Apply a plan by editing the original SystemVerilog text.

The rewriter makes small insertions and replacements at source offsets the
frontend recorded, so everything it does not touch (formatting, comments,
macros, `ifdef`s) comes through unchanged. Regenerating the files from the
elaborated design would lose all of that.
"""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .errors import AbutError
from .model import Design
from .planner import Plan


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    text: str


def rewrite(design: Design, plan: Plan) -> dict[Path, str]:
    """Return the new text of every design file, keyed by its original path."""
    sources = {f: f.read_bytes() for f in design.files}
    edits: dict[Path, list[Edit]] = defaultdict(list)

    by_module = defaultdict(list)
    by_instance = defaultdict(list)
    for ft in plan.feedthroughs:
        by_module[ft.module].append(ft)
        by_instance[ft.instance].append(ft)

    # 1. Add the feedthrough ports and pass-through assignments to each module.
    for name, fts in by_module.items():
        module = design.modules[name]
        file = _editable(module.file, f"module `{name}`")
        text = sources[file]
        if module.ports_close is None:
            raise AbutError(
                f"module `{name}` needs a feedthrough but has no ANSI port list "
                "(`module {name} (input ..., output ...);`); other styles are not supported yet"
            )
        indent = _indent_at(text, module.ports_end or module.endmodule)
        decls = []
        for ft in fts:
            decls.append(f"{indent}input  {_logic(ft.width)}{ft.in_port}")
            decls.append(f"{indent}output {_logic(ft.width)}{ft.out_port}")
        if module.ports_end is not None:
            edits[file].append(
                Edit(module.ports_end, module.ports_end, ",\n" + ",\n".join(decls))
            )
        else:
            edits[file].append(
                Edit(module.ports_close, module.ports_close, "\n" + ",\n".join(decls) + "\n")
            )
        body = "".join(
            f"\n{indent}// abut: feedthrough for {ft.net}\n"
            f"{indent}assign {ft.out_port} = {ft.in_port};\n"
            for ft in fts
        )
        edits[file].append(Edit(module.endmodule, module.endmodule, body))

    # 2. Declare the new nets in the top module.
    if plan.new_nets:
        file = _editable(design.top_file, f"the first instance in `{design.top}`")
        text = sources[file]
        indent = _indent_at(text, design.decl_insert)
        lines = [f"{indent}// abut: nets driven by feedthroughs\n"]
        lines += [f"{indent}{_logic(w)}{n};\n" for n, w in plan.new_nets.items()]
        edits[file].append(
            Edit(design.decl_insert, design.decl_insert, "".join(lines) + "\n")
        )

    # 3. Connect the feedthrough ports on each instance.
    for name, fts in by_instance.items():
        inst = design.instances[name]
        if inst.uses_ordered_ports:
            raise AbutError(
                f"instance {name} connects its ports by position; abut needs named "
                "connections (`.port(net)`) to add feedthrough ports"
            )
        conns = []
        for ft in fts:
            conns.append(f".{ft.in_port}({ft.in_net})")
            conns.append(f".{ft.out_port}({ft.out_net})")
        sep = ", " if inst.has_connections else ""
        file = _editable(inst.file, f"instance {name}")
        edits[file].append(Edit(inst.close_paren, inst.close_paren, sep + ", ".join(conns)))

    # 4. Move each sink beyond a feedthrough onto the feedthrough's output.
    for rc in plan.reconnects:
        conn = next(
            c for c in design.nets[rc.old_net].connections
            if c.instance == rc.instance and c.port == rc.port
        )
        file = _editable(conn.expr.file, f"the connection to {rc.instance}.{rc.port}")
        edits[file].append(Edit(conn.expr.start, conn.expr.end, conn.template.format(rc.new_net)))

    return {f: _apply(f, sources[f], edits.get(f, [])).decode() for f in design.files}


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
    for later, earlier in zip(ordered, ordered[1:]):
        if earlier.end > later.start:
            raise AbutError(f"internal error: overlapping edits in {path}")
    for e in ordered:
        text = text[: e.start] + e.text.encode() + text[e.end :]
    return text


def _editable(file: Path | None, what: str) -> Path:
    if file is None:
        raise AbutError(
            f"{what} must be edited, but its text comes from a macro or an included "
            "file; this is not supported yet"
        )
    return file


def _logic(width: int) -> str:
    return "logic " if width == 1 else f"logic [{width - 1}:0] "


def _indent_at(text: bytes, offset: int) -> str:
    """The indentation of the line containing `offset`, or four spaces if none."""
    line_start = text.rfind(b"\n", 0, max(offset - 1, 0)) + 1
    line = text[line_start:offset]
    indent = line[: len(line) - len(line.lstrip(b" \t"))].decode()
    return indent or "    "
