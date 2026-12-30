# 0015: File lists, and modules without source

- **Status:** Accepted
- **Date:** 2026-12-29

## Context

Trying `abut` on a real chip takes work before it can start:

- Chip projects keep their sources in file lists, which name files, folders, macros and other
  lists. `abut` needs every file on the command line.
- Some modules have no source, or none that can be shared: memories, pads, PLLs, licensed
  blocks. `abut` stops at the first of them, though it seldom needs them. An empty module
  written by hand for each gets around it.

## Options considered

- **Who reads the lists.** pyslang can. It gives the files behind symbolic links their real
  names, though, and `abut` would then write them under the wrong ones. It also prints its
  errors itself. The common part of the format is small.
- **What to do with other tools' options in a list.** Skipping them is convenient, but `abut`
  cannot know which of them take a value, or matter.
- **When to accept missing modules.** Always would hide a forgotten file or a misspelled name.
  Naming each module is safest, but a chip can have dozens. One option for all of them,
  with a list of what is missing on every run, is between the two.
- **A net that connects to a missing module in the top module.** Its port could read or drive
  the net. Guessing from the other connections could be wrong.

## Decision

- `-f` and `-F` read a file list, as in other tools: paths are relative to the current
  directory for `-f`, and to the list for `-F`. Lists can have files, `+incdir+`, `+define+`,
  `-I`, `-D`, `-v`, `-y`, `+libext+`, `-f`, `-F`, comments and environment variables.
- Anything else that starts with `-` or `+` is an error, as is a variable that is not set.
  Directories that do not exist are skipped, because shared lists often name some.
- pyslang still finds the modules in `-y` and `-v` libraries. `abut` writes every file that was
  read, including those.
- `--allow-missing-modules` accepts modules without source. `abut` prints their names every
  time. The Bazel rule has the same option.
- A net's connection to such a module counts as a read that `abut` cannot move. It stays on the
  original net and is reported, and the route has to say which sinks it goes `to`. If nothing
  else drives the net, a route for it is an error.
- Routes cannot go to or through an instance without source.
- Where `abut` looks (the top module and opened wrappers), two things stop with an error,
  because they hide which nets are used: `.*` on such an instance, and a name that refers to
  something inside one.

## Consequences

- The empty modules are still needed to route a net to or from a module without source.
- Missing packages, interfaces and included files are still errors.
- The list format is `abut`'s own to maintain.
