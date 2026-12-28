# 0001: Python, with pyslang as the SystemVerilog frontend

- **Status:** Accepted, changed in part by 0013
- **Date:** 2026-12-25

## Context

`abut` has to understand real SystemVerilog: parameters, packages, generate
blocks, port directions and widths after elaboration. Writing a parser is out
of scope. Later work, such as choosing routes, may need graph algorithms,
geometry and optimization.

## Options considered

- **Python + pyslang.** slang is the most complete open source SystemVerilog
  frontend. pyslang is its official Python binding, installable with pip, and
  exposes both the elaborated design and the exact source range of every piece
  of syntax. Python has networkx, shapely, OR-Tools and similar libraries.
- **C++ + slang.** Faster, and the same frontend, but slower to develop and
  harder for contributors.
- **Rust + sv-parser.** Fast and safe, but sv-parser only parses; it does not
  elaborate, so widths and parameters would have to be resolved by hand.
- **Python + Verilator or Yosys output.** These read SystemVerilog well but
  transform it, losing the link back to the source text that the rewriter
  needs.

## Decision

Python 3.14+, with pyslang for the frontend. Only `frontend.py` imports pyslang; the rest works on `abut.model`.

## Consequences

- Full elaboration from the start, with source locations for editing.
- Keeping pyslang in one module means the frontend could be replaced, or moved
  to C++ for speed, without touching the planner.
- pyslang's Python API is thin and sparsely documented; the frontend has to be
  written against slang's C++ documentation.
