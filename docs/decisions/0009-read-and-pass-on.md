# 0009: Blocks that read a net and pass it on

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

An enable or a configuration bus often goes to every block in a row. Each block uses it,
and the next one needs it from there. `abut` stopped if a block on a route also read the
net, so the outputs had to be added by hand.

## Options considered

Where the block's feedthrough gets the signal:

- **From a new input,** like any other feedthrough. Nothing else changes, but the block then
  has two input pins for one signal, on the same edge. That takes room on the edge, and if
  blocks touch, the neighbor's single output pin cannot meet both.
- **From the port that the block already has for the net.** The block only gets an output.
  This needs a port that carries exactly the routed bits.

## Decision

The feedthrough continues the block's own port:

```toml
[[route]]
net = "en"
via = ["u_t0", "u_t1"]    # u_t0, u_t1 and u_t2 all read it
```

```systemverilog
// in the module of u_t0 and u_t1, which reads the net at its port `en`
output logic ft_en_out
assign ft_en_out = en;
```

- **A block on the route that reads the net gets it where the route arrives,** whether or not
  `to` lists it. `u_t1` reads what `u_t0` passes on.
- **The route has to go to something beyond its last block.** The end of a row belongs in
  the sinks, not in `via`.
- **One port of the block must connect to exactly the net or part that is routed.** If it
  reads fewer bits, or connects to a concatenation, `abut` stops. It does not add a second
  input instead, because the pins of a block should not depend on such details.
- **Registers** are between the port and the output. The block itself reads the signal before
  its own register, and the blocks beyond it one cycle later each.
- **Instances that share a layout** must agree on where a feedthrough of a given name comes
  from. If one reads the net and another only passes it on, they need two feedthroughs, with
  different `feedthrough` names.

## Consequences

- Broadcast nets through a row of blocks need no edits to the RTL, and take one input and
  one output pin per bit in each block.
- Without registers, the path gets longer with each block. With them, the blocks see the
  signal in different cycles, so what they use together with it has to be delayed by the
  same amount. `[[aligned]]` checks this for nets that are listed there.
- A block that reads 8 bits of a 32-bit net cannot pass on all 32. The net has to be routed
  in parts, or the block given a port for all of it.
