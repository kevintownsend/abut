# Glossary

Terms used in `abut` and in its documentation. Add a term here the first time
the project depends on it having a precise meaning.

**Abutment-based floorplan**
: A floorplan in which blocks are placed edge to edge, with no top-level
  routing channels between them. Signals between blocks connect directly
  through pins on their shared edges.

**Feedthrough**
: A signal path that crosses a block without being used by it, so that two
  blocks which do not share an edge can still be connected.

**Route**
: The blocks a net passes through, in order, on its way from its driver to one
  or more of its sinks. Each block on a route gets one feedthrough.
