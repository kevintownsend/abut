# 0002: Insert feedthroughs by editing the original source text

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

The output is RTL that designers will read, review and keep editing. It has to
look like their code.

## Options considered

- **Text edits at source offsets** recorded by the frontend: insert ports,
  declarations and connections; replace connection expressions.
- **Regenerate** each changed module from the elaborated design. Simpler to
  get right in general, but it loses comments, formatting, macros, `ifdef`s
  and parameter expressions.
- **Wrapper modules** around each block, leaving the original files untouched.
  This avoids editing user code but adds a level of hierarchy that physical
  design flows may not want.

## Decision

Text edits. The rewriter only inserts at, or replaces, ranges the frontend
recorded, applies them from the end of each file backwards, and refuses
overlapping edits.

## Consequences

- Unedited text, including comments, is preserved byte for byte, and diffs are
  small enough to review.
- Each new kind of syntax, such as non-ANSI ports or ordered connections, needs
  its own edit logic.
- Wrapper modules are still worth adding later, for blocks that cannot be
  edited (IP or generated code).
