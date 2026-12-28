# 0014: A Bazel rule

- **Status:** Accepted
- **Date:** 2026-12-28

## Context

Some chip projects build with Bazel. They can call `abut` from a `genrule`, but then each
project has to install `abut` and pyslang inside the build, and list the output files.

## Options considered

- **How the rule takes the design.** Plain files work in any project.
  [rules_verilog](https://github.com/hw-bzl/rules_verilog) is in Bazel's registry, and its
  `verilog_library` knows the headers, macros and dependencies, which would otherwise be
  listed again. Taking both costs little.
- **Which Python runs `abut`.** The project's own would avoid downloading another one, but it
  can be too old, and its packages can conflict with pyslang. A fixed one always works.
- **The output.** One directory is simple to declare, but many rules want separate files.
  `abut` writes each input file under its own name, so the files are known in advance.
- **Where the rule is published.** In Bazel's registry, it would need versions and releases.
  Most users are expected to follow `main` or a fork, which Bazel can use directly.

## Decision

- `abut_route` in `bazel/defs.bzl` takes `verilog_library` targets, files, or both. Its result
  can be used as either.
- It runs `abut` with its own Python 3.13, and with the package versions in
  `bazel/requirements_lock.txt`.
- It declares each output file, and what `abut` prints as a separate report.
- It is used from a commit of this repository, not from Bazel's registry.
- Only `route` has a rule. `bazel run @abut` runs the other commands.

## Consequences

- Projects that use the rule also fetch rules_python, rules_verilog and a Python.
- The lock file has to be updated when the pyslang version in `pyproject.toml` changes.
- Two source files with the same name are an error, as they are on the command line.
- CI builds [examples/bazel](../../examples/bazel/BUILD.bazel) with Bazel 8 and 9, as a project
  of its own.
