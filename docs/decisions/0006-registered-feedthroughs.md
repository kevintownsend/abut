# 0006: Registered feedthroughs

- **Status:** Proposed
- **Date:** 2026-12-25

## Context

A feedthrough is a wire ([decision 0004](0004-feedthrough-representation.md)). A net
that crosses several blocks, or one long one, may not reach its sink within a clock
cycle, however many buffers place and route adds. It then needs a register on the way.
Decision 0004 expected this.

This is different from everything `abut` does so far. A register delays the signal by a
cycle, so the output no longer behaves exactly like the input. Whether the design still
works depends on what it does with the signal, which `abut` cannot tell.

"Registered" here means with a flip-flop. "Buffered" is for feedthroughs with repeaters,
which add no cycles and are left to place and route.

## Options considered

- **The user adds registers to the RTL.** Nothing new in `abut`, and the RTL shows the
  latency. But where a register has to go depends on the floorplan, so the blocks'
  RTL changes with it. Avoiding that is the purpose of `abut`.
- **`abut` adds registers that the routes file asks for.** The floorplan stays out of
  the RTL. The original RTL no longer has the latency of the real design, so
  simulating it is not enough.
- **The RTL declares the latency, and `abut` places it.** The top module has a delay of
  N cycles on the net, and `abut` moves those registers into the blocks on the route.
  The output behaves exactly like the input, and `abut` can check that the numbers
  agree. But `abut` has to recognize the delay, and the RTL has to change when a route
  needs more cycles.
- **`abut` decides where registers are needed.** It would have to know distances and
  timing, which are out of scope ([decision 0003](0003-routes-file.md)).

## Decision

The routes file says where registers go. Feedthroughs stay wires unless it does. This
is simpler than declaring the latency in the RTL and keeps the floorplan in one place,
at the price of having to simulate `abut`'s output.

```toml
[[module]]
name = "b"
clock = "clk"        # a port of b

[[route]]
net = "a_to_d"
via = [{ instance = "u_b", registers = 1 }]
```

Block `b` gets the same ports as before, joined by a register instead of an `assign`:

```systemverilog
always_ff @(posedge clk) begin
    ft_a_to_d_out <= ft_a_to_d_in;
end
```

- **`registers`** is the number of registers in a row, for blocks that take more than a
  cycle to cross. Given on the route itself, it applies to every block in `via` that does
  not have its own, as `feedthrough` does.
- **`clock`** names a one-bit input port of the block. `abut` never guesses it, and stops
  if a registered feedthrough has none. A module with one instance can have a
  `[[module]]` entry with only a `clock`.
- **Only the rising edge, and no reset.** See below.
- **Registered blocks on a net must share a clock.** `abut` checks that their clock ports
  connect to the same top-level net. It cannot check that the driver and sinks use that
  clock too.
- **Routes of one net that share a block** must agree on its registers, as they do on its
  feedthrough's name.

### Latency

The latency of a sink is the number of registers on its route. `abut plan` and
`abut route` report it for every sink of a net with registers:

```
a_to_d: u_a -> u_b -> u_d, 1 cycle
```

Sinks of one net can have different latencies. That is allowed, since they may not depend
on each other, and the report shows it.

### Nets that belong together

If data arrives a cycle later, its valid signal must too. The user can say which nets
have to stay aligned:

```toml
[[aligned]]
nets = ["a_to_d", "a_to_d_valid"]
```

For each instance that reads more than one of them, their latencies must be equal, or
`abut` stops. A net without a route has a latency of 0. `abut` also stops if a net is
never read together with another one in the list, since there is nothing to check. It
does not add registers to make latencies equal.

### Repeated modules

Registers are part of a layout, like a feedthrough's width
([decision 0005](0005-repeated-modules.md)). All uses of the same feedthrough in a group
must have the same number.

### No reset

After power-up, a registered feedthrough holds an unknown value until its clock has run
for as many cycles as it has registers. This is harmless for data, but not for signals
such as valid. It is safe if the driver holds them inactive during reset, and reset lasts,
with the clock running, for longer than the latency.

A reset would need a port, a polarity, a value and a choice between synchronous and
asynchronous. It can be added if this turns out not to be enough.

### Not covered

- **Handshakes.** Registering `valid` and `ready` separately loses data: the sender sees
  `ready` fall too late. That needs a FIFO, a skid buffer or credits, in the RTL.
- **Clocks, resets and signals that cross clock domains** should not go through a
  registered feedthrough. `abut` cannot recognize them, so the documentation has to say
  so.
- **Clock enables and clock gating.** The register is always clocked.

## Consequences

- `abut` no longer always preserves behavior. It still does when no route has registers,
  and says so in its report when one does.
- **The output has to be verified, not only the original RTL.** A testbench that expects
  exact cycles may need changes. An equivalence checker will report a difference unless
  the same delay is added to the original.
- `abut`'s own tests cannot compare cycle by cycle. They can compare with a version of
  the original that has the expected delay written in by hand at each sink.
- Changing a route can now change latency, and so whether the design works. A new
  floorplan may need more than a new routes file.
- The register sits somewhere inside the block. Place and route decides where, so both
  the path to it and the path from it need to meet timing.
- This changes decision 0004, where a feedthrough is always an `assign`.
