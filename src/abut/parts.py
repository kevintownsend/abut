"""Parts of nets: slices, bits, struct fields and array elements.

A part is a range of bits, counted from 0 whatever the net's own bounds are, so
two ways of writing the same bits compare equal. A `NetType` translates between
bits and SystemVerilog selects such as `[7:0]` or `.data[3]`.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

# One step of a select: an index, a range of indices or a field name.
Step = int | tuple[int, int] | str


@dataclass(frozen=True)
class Part:
    """The bits [low, low + width) of a net."""

    low: int
    width: int

    @property
    def end(self) -> int:
        return self.low + self.width

    def covers(self, other: Part) -> bool:
        return self.low <= other.low and other.end <= self.end

    def overlaps(self, other: Part) -> bool:
        return self.low < other.end and other.low < self.end

    def without(self, gone: Part) -> list[Part]:
        """What is left without some bits, from the highest bit to the lowest."""
        left = Part(gone.end, self.end - gone.end), Part(self.low, gone.low - self.low)
        return [p for p in left if p.width > 0] if self.overlaps(gone) else [self]

    def common(self, other: Part) -> Part:
        low = max(self.low, other.low)
        return Part(low, min(self.end, other.end) - low)


@dataclass(frozen=True)
class NetType:
    """What `abut` needs to know about a type.

    Unpacked types have no bit order of their own; they get one here, only to
    tell their parts apart.
    """

    width: int
    packed: bool = True
    problem: str | None = None  # why a feedthrough's plain `logic` ports cannot carry it
    bounds: tuple[int, int] | None = None  # [left:right] of an array or a vector
    element: NetType | None = None
    fields: tuple[tuple[str, int, NetType], ...] = ()  # name, lowest bit, type
    is_enum: bool = False  # plain bits do not convert to an enum by themselves

    def locate(self, steps: list[Step]) -> Part | None:
        """The bits that a select refers to, or None if there is no such part."""
        type_, part = self, Part(0, self.width)
        for step in steps:
            if isinstance(step, str):
                field = next((f for f in type_.fields if f[0] == step), None)
                if field is None:
                    return None
                type_ = field[2]
                part = Part(part.low + field[1], type_.width)
                continue
            if type_.bounds is None or type_.element is None:
                return None
            first, last = step if isinstance(step, tuple) else (step, step)
            if not all(min(type_.bounds) <= i <= max(type_.bounds) for i in (first, last)):
                return None
            low, high = sorted((type_._position(first), type_._position(last)))
            size = type_.element.width
            part = Part(part.low + low * size, (high - low + 1) * size)
            type_ = type_._slice(low, high) if isinstance(step, tuple) else type_.element
        return part

    def describe(self, part: Part) -> tuple[str, NetType] | None:
        """The select for some bits and their type, or None if no single select has them.

        The select for all bits is empty.
        """
        if part == Part(0, self.width):
            only_child = self.bounds is not None and self.bounds[0] == self.bounds[1]
            if self.packed or not (only_child or len(self.fields) == 1):
                return "", self
        if self.element is not None:
            size = self.element.width
            low, high = part.low // size, (part.end - 1) // size
            if low == high:
                inner = self.element.describe(Part(part.low - low * size, part.width))
                return inner and (f"[{self._index(low)}]{inner[0]}", inner[1])
            if part.low % size or part.end % size:
                return None
            return f"[{self._index(high)}:{self._index(low)}]", self._slice(low, high)
        for name, low, type_ in self.fields:
            if Part(low, type_.width).covers(part):
                inner = type_.describe(Part(part.low - low, part.width))
                if inner:
                    return f".{name}{inner[0]}", inner[1]
        return None

    def split(self, part: Part) -> list[tuple[str, NetType]]:
        """The selects that together have some bits, from the highest bit to the lowest.

        They are as few as possible, such as one field and a slice of the next.
        """
        found = self.describe(part)
        if found:
            return [found]
        if self.element is not None:
            size = self.element.width
            # Whole elements in the middle, and a part of one at each end.
            middle = -(-part.low // size) * size, part.end // size * size
            cuts = sorted({part.low, part.end, *(c for c in middle if part.low < c < part.end)})
            result = []
            for low, end in itertools.pairwise(cuts):
                whole = self.describe(Part(low, end - low))
                at = low // size
                result.append([whole] if whole else self.element._split_as(
                    f"[{self._index(at)}]", Part(at * size, size), Part(low, end - low)))
            return [select for selects in reversed(result) for select in selects]
        fields = [(f".{name}", Part(low, type_.width), type_) for name, low, type_ in self.fields]
        # The fields of a union have the same bits, so one of them is enough.
        fields = [f for f in fields if f[1].covers(part)][:1] or sorted(
            (f for f in fields if f[1].overlaps(part)), key=lambda f: -f[1].low)
        return [x for name, bits, type_ in fields for x in type_._split_as(name, bits, part)]

    def _split_as(self, name: str, bits: Part, part: Part) -> list[tuple[str, NetType]]:
        """The same for an element or a field that is at `bits`."""
        common = bits.common(part)
        return [(name + rest, type_)
                for rest, type_ in self.split(Part(common.low - bits.low, common.width))]

    def _position(self, index: int) -> int:
        """How many elements are below an index."""
        assert self.bounds is not None
        return abs(index - self.bounds[1])

    def _index(self, position: int) -> int:
        assert self.bounds is not None
        left, right = self.bounds
        return right + position if left >= right else right - position

    def _slice(self, low: int, high: int) -> NetType:
        assert self.element is not None
        return NetType(
            width=(high - low + 1) * self.element.width,
            packed=self.packed,
            problem=None if self.packed else self.problem,
            bounds=(self._index(high), self._index(low)),
            element=self.element,
        )


_STEP = re.compile(
    r"\[\s*(-?\d+)\s*(?::\s*(-?\d+)\s*)?\]"  # [3] or [7:0]
    r"|\.([A-Za-z_][A-Za-z0-9_$]*)"  # .field
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def parse_part(text: str) -> tuple[str, list[Step]] | None:
    """Split text such as `req.data[3:0]` into a net and a select."""
    name = _NAME.match(text)
    if name is None:
        return None
    at, steps = name.end(), []
    while at < len(text):
        step = _STEP.match(text, at)
        if step is None:
            return None
        left, right, field = step.groups()
        steps.append(field or (int(left) if right is None else (int(left), int(right))))
        at = step.end()
    return name.group(), steps


def identifier(net: str, select: str) -> str:
    """A name for a part of a net: `bus_7_0` for `bus[7:0]`."""
    return "_".join([net, *re.findall(r"\w+", select)])
