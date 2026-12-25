# Design decisions

This directory records the project's significant design decisions, one file
per decision, so that the reasoning behind them is not lost.

## Adding a decision

1. Copy [`template.md`](template.md) to `NNNN-short-title.md`, using the next
   free number (for example `0005-pin-placement.md`).
2. Fill it in and set its status to `Proposed`.
3. When it is agreed, set the status to `Accepted`.

Do not rewrite a decision once it is accepted. To change it, write a new one
and mark the old one `Superseded by NNNN`.

## Index

| No. | Decision | Status |
| --- | -------- | ------ |
| [0001](0001-python-and-pyslang.md) | Python, with pyslang as the SystemVerilog frontend | Proposed |
| [0002](0002-rewrite-by-source-edits.md) | Insert feedthroughs by editing the original source text | Proposed |
| [0003](0003-floorplan-format.md) | Floorplan as a TOML grid, routing on an abutment graph | Proposed |
| [0004](0004-feedthrough-representation.md) | How a feedthrough appears in the RTL | Proposed |
