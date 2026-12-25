# 0003: Routes are an input; placement is out of scope

- **Status:** Proposed
- **Date:** 2026-12-25

## Context

Inserting a feedthrough needs a path: which blocks a net crosses, and in what
order. Something has to choose that path, and a good choice depends on
placement, pin positions and edge capacity.

## Options considered

- **Take the paths as input.** `abut` does one job, and works with any
  placement flow, or none. The user has to work out the paths.
- **Read a placement and find the paths.** Convenient for simple cases, and
  `abut` could check that connected blocks abut. An early version did this with
  one block per grid cell. Real floorplans need shapes, pins and capacities,
  which is a placement tool's job.

## Decision

A TOML routes file, read with the standard library's `tomllib`. Each
`[[route]]` names a `net`, the instances it goes `via` in order from the
driver, and optionally the sinks it goes `to` (default: all of them). The
routes of one net must form a tree. Nets without a route are left alone.

`abut` knows nothing about placement. Examples describe theirs in comments.

## Consequences

- `abut` cannot tell whether a path is physically sensible, or whether a net
  is missing a route it needs.
- Open source placement and pin assignment tools could be integrated later by
  having them generate routes; the planner and rewriter would not change.
