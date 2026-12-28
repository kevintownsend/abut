# 0012: Ports that read bits from several drivers

- **Status:** Accepted
- **Date:** 2026-12-27

## Context

One port often collects bits from many blocks:

```systemverilog
module top ();
    logic [2:0][1:0] alerts;

    b       u_b (.alert(alerts[0]));
    c       u_c (.alert(alerts[1]));
    d       u_d (.alert(alerts[2]));
    f       u_f ();
    handler u_h (.alerts(alerts));
endmodule
```

Each element has its own driver, so each needs its own route. But `u_h` reads all of them in one
connection, which a route for `alerts[1]` cannot move. `abut` stops with "also reads other bits".
Today the user has to write `.alerts({alerts[2], alerts[1], alerts[0]})` first
([decision 0007](0007-parts-of-nets.md)).

In two OpenTitan tops this was 165 of 1,895 connections, mostly alerts and errors.

## Options considered

How the port gets bits from several nets:

- **A concatenation in the connection:** `.alerts({alerts[2], alerts__ft_u_f[1], alerts[0]})`.
  This is what a user would write by hand, and `abut` can already read and route it. It gets
  long if many elements have routes of their own.
- **A net for the port,** `alerts__to_u_h`, that `assign` statements put together. The
  connection stays short, but there are more names and lines to read, and one more net between
  the driver and the port in every report.
- **An assignment pattern,** such as `'{state: ..., data: ...}`. It names the fields of a
  struct, but Yosys does not accept it.

When to split a connection:

- **Whenever a route carries only some of its bits.** There is one rule, and it also covers a
  struct that enters a wrapper.
- **Only if the bits have different drivers.** For a bus with one driver, `abut` would still
  stop. This catches a user who routes `bus[7:0]` and forgets `bus[15:8]`, but it is a second
  rule to learn, and sometimes the split is what the user wants.

## Decision

`abut` splits the connection into a concatenation, whenever a route carries only some of the
bits that it reads:

```toml
[[route]]
net = "alerts[1]"
via = ["u_f"]
```

```systemverilog
f       u_f (.ft_alerts_1_in(alerts[1]), .ft_alerts_1_out(alerts__ft_u_f[1]));
handler u_h (.alerts({alerts[2], alerts__ft_u_f[1], alerts[0]}));
```

### The concatenation

- **Bits without a route stay on the original net,** also if nothing drives them.
- **Neighboring bits on the same net stay together,** as in
  `{alerts__ft_u_g[7:4], alerts[3:0]}`. The length depends on how often the net changes along
  the port, not on the number of elements.
- **A long one is written with one piece on each line.**
- **The fields of a struct are listed from the first to the last,** which is their bit order:
  `.req({req__ft_u_f.state, req.data})`.
- **An enum needs a cast,** `p::state_t'({...})`, if a route carries only some of its bits.
  `abut` stops if the enum is inside another type, because it does not know its name there.

### Routes

- **Several routes can go to one port,** if they carry different bits. This changes decision
  0007, where two routes could not move the same connection. If they share bits, `abut` still
  stops.
- **Parts can arrive in different cycles.** `abut` warns about that already, and `[[aligned]]`
  makes it an error.
- **`abut plan` lists the bits that stay behind** when it splits a connection, such as
  `u_h.alerts: alerts[0], alerts[2] have no route`. This is how a user sees a forgotten half of
  a bus.
- **`abut nets`** no longer notes these connections.

### Where it applies

- **Ports of blocks and of wrappers.** A route for one field can then also go through a block
  outside the wrapper, on its way to a block inside.
- **Plain assigns** ([decision 0011](0011-plain-assigns.md)). `assign all = alerts;` becomes
  `assign all = {alerts[2], alerts__ft_u_f[1], alerts[0]};`.

### Not included

- **Signed nets that the port extends.** A concatenation is unsigned, so the new bits would
  become 0 instead of copies of the sign. `abut` stops.
- **Unpacked arrays and structs.** They need an assignment pattern.
- **A block that reads all of a net and passes one part on.** Decision
  [0009](0009-read-and-pass-on.md) still asks for a port with exactly those bits.
- **Moving a driver that has more bits than the route,** for a route to an output port. That is
  the same problem at the other end.

### Order of work

Each step is useful without the next:

1. Connections to blocks and wrappers.
2. Plain assigns.

## Consequences

- Nets that collect bits from many blocks can be routed without changes to the top module.
- **Some routes that stopped now work,** so a user who forgets part of a bus gets a line in the
  report instead of an error.
- **Selects with parameters become numbers.** `.p(bus[W-1:0])` becomes
  `.p({bus__ft_u_f[15:8], bus[7:0]})`, which is only right for the `W` that `abut` saw. The same
  is already true of the feedthrough's width.
- The rewriter has to replace the whole connection, not only the net's name, and join the edits
  of several routes into one. Its text cannot come from a macro or an included file, as before.
- The planner has to plan all routes to a port before the rewriter can write its connection.
