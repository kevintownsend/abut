# Design decisions

This directory records the project's significant design decisions, one file
per decision, so that the reasoning behind them is not lost.

## Adding a decision

1. Copy [`template.md`](template.md) to `NNNN-short-title.md`, using the next
   free number (for example `0016-pin-placement.md`).
2. Fill it in and set its status to `Proposed`.
3. When it is agreed, set the status to `Accepted`.

Do not rewrite a decision once it is accepted. To change it, write a new one
and mark the old one `Superseded by NNNN`, or `Accepted, changed in part by NNNN` if
the rest still holds.

## Index

| No. | Decision | Status |
| --- | -------- | ------ |
| [0001](0001-python-and-pyslang.md) | Python, with pyslang as the SystemVerilog frontend | Accepted, changed in part by 0013 |
| [0002](0002-rewrite-by-source-edits.md) | Insert feedthroughs by editing the original source text | Accepted |
| [0003](0003-routes-file.md) | Routes are an input; placement is out of scope | Accepted |
| [0004](0004-feedthrough-representation.md) | How a feedthrough appears in the RTL | Accepted, changed in part by 0005, 0006 and 0009 |
| [0005](0005-repeated-modules.md) | The user chooses which instances of a module share a layout | Accepted |
| [0006](0006-registered-feedthroughs.md) | Registered feedthroughs | Accepted |
| [0007](0007-parts-of-nets.md) | Slices, struct fields and other parts of nets | Accepted, changed in part by 0012 |
| [0008](0008-top-level-ports.md) | Nets that touch the top module's ports | Accepted |
| [0009](0009-read-and-pass-on.md) | Blocks that read a net and pass it on | Accepted |
| [0010](0010-nested-blocks.md) | Blocks inside other blocks | Accepted, step 3 not built yet |
| [0011](0011-plain-assigns.md) | Nets joined by plain assigns | Accepted |
| [0012](0012-split-connections.md) | Ports that read bits from several drivers | Accepted |
| [0013](0013-python-3-11.md) | Support Python 3.11 and later | Accepted |
| [0014](0014-bazel-rule.md) | A Bazel rule | Accepted |
| [0015](0015-real-designs.md) | File lists, and modules without source | Accepted |
