# abut documentation

Documentation for `abut`, an open source EDA tool for adding feedthroughs
to SystemVerilog designs.

## Using abut

- [Why abut blocks?](why-abutment.md): what abutment and near-abutment gain and
  cost, and why they need feedthroughs.
- [Designing with abutted blocks](design-flow.md): the steps from RTL to a finished
  layout, and where `abut` fits in.
- [Giving abut your design](sources.md): file lists, and modules without source.
- [Using abut with OpenROAD-flow-scripts](openroad.md): running `abut` as part
  of synthesis.
- [Using abut with Bazel](bazel.md): a rule that adds feedthroughs as part of a build.

## About the project

- [Architecture](architecture.md): how the tool is put together, and its
  current limits.
- [Glossary](glossary.md): the terms used throughout the project.
- [Design decisions](decisions/README.md): a record of design decisions, why
  they were made and what was considered instead.
