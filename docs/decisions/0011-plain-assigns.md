# 0011: Nets joined by plain assigns

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

Some top modules join blocks with an `assign` between two nets:

```systemverilog
module top (input logic clk, output logic [7:0] y, output logic q);
    logic [7:0]  a_data, d_data, c_y;
    logic [15:0] c_in;
    assign c_in[7:0]  = a_data;
    assign c_in[15:8] = d_data;
    assign y = c_y;

    a u_a (.clk(clk), .data(a_data));
    b u_b (.clk(clk), .q(q));
    c u_c (.clk(clk), .in(c_in), .y(c_y));
    d u_d (.clk(clk), .data(d_data));
endmodule
```

Tools that generate top modules write this. Topwrap does when it connects slices, and
topstitch does for some outputs of the top module.

To `abut` an `assign` is logic. It does not see that `u_a` drives `u_c`, so `abut nets` lists
neither of the connections to `u_c`, only a note for each. A route for `a_data` or `y` stops. But
these assigns compute nothing: they only give the same bits a second name.

## Options considered

What a route does to an `assign` on its way:

- **Change what it reads.** `assign c_in[7:0] = a_data;` becomes
  `assign c_in[7:0] = a_data__ft_u_b;`. This is one small edit, and nothing after the `assign`
  changes. But everything that reads the copy then moves together.
- **Connect each reader to the feedthrough,** and leave the `assign` alone. Readers can take
  different paths. But a reader often has only part of its port from this net, like `u_c`
  above, so its connection would have to be rebuilt from several nets.
- **Remove such assigns first,** by merging the two nets. The rest of `abut` needs nothing new,
  but this rewrites code that has nothing to do with any route, against
  [decision 0002](0002-rewrite-by-source-edits.md).

What a route calls the net:

- **The name at the driver,** `a_data`. Each connection has one name, and it is the one that
  `abut nets` shows.
- **Either name.** This is easier to write, but two routes for the same bits could look
  unrelated, and a copy such as `c_in` can have several drivers.

## Decision

`abut` follows a plain `assign` from the net it reads, the **source**, to the net it drives, the
**copy**. A route changes what the `assign` reads:

```toml
[[route]]
net = "a_data"
via = ["u_b"]        # on to u_c, which reads it as c_in[7:0]

[[route]]
net = "c_y"
via = ["u_d"]
to = ["y"]           # the output port
```

```systemverilog
module top (input logic clk, output logic [7:0] y, output logic q);
    logic [7:0]  a_data, d_data, c_y;
    logic [15:0] c_in;
    logic [7:0] a_data__ft_u_b;
    logic [7:0] c_y__ft_u_d;
    assign c_in[7:0]  = a_data__ft_u_b;
    assign c_in[15:8] = d_data;
    assign y = c_y__ft_u_d;

    a u_a (.clk(clk), .data(a_data));
    b u_b (.clk(clk), .q(q), .ft_a_data_in(a_data), .ft_a_data_out(a_data__ft_u_b));
    c u_c (.clk(clk), .in(c_in), .y(c_y));
    d u_d (.clk(clk), .data(d_data), .ft_c_y_in(c_y), .ft_c_y_out(c_y__ft_u_d));
endmodule
```

### What counts as plain

- **Each side is a net, a part of one with constant bounds, or a concatenation of these.**
  Both sides have the same width. The right side can also have constants, as in
  `assign irq = {irq_b, irq_a, 1'b0};`: they fill their bits and change nothing else.
- **`wire [7:0] c = a;` counts too.** It means the same. `logic [7:0] c = a;` does not: it only
  sets the value that `c` starts with.
- **Everything else is still logic,** such as `~a`, `a & b`, an `assign` with a delay, or
  `always_comb`. `abut` keeps leaving that on the original net, with a note.

### Names

- **A route uses the source's name.** If it uses the copy's, `abut` stops and gives the right one.
- **`to` still lists blocks,** so `u_c` above, although it is connected to `c_in`. An output port
  has its own name, as in [decision 0008](0008-top-level-ports.md).
- **Assigns can follow each other,** as in `assign b = a; assign c = b;`. All of it is `a`.

### Readers of a copy

- **They all move together,** because they share the `assign`. If a route goes to only some of
  them, or two routes take different paths to them, `abut` stops and names the others. They
  can be connected to the source directly instead.
- **A block that passes the net on is one of these readers.** It can only do so if nothing else
  reads the copy.
- **Blocks connected to the source** are not affected. They can have their own routes, or none.
- **If logic also reads the copy,** `abut` stops. It would get the delay of the route's
  registers without asking.

### Outputs and inputs

- **An output driven by an `assign` is simpler than in decision 0008.** The driver already has a
  net of its own, so it does not move. Readers of `c_y` stay where they are.
- **`assign y = x;` from an input straight to an output** can now have a route. Decisions 0008 and
  [0010](0010-nested-blocks.md) left this out.

### Existing features

- **`abut nets`** lists connections through plain assigns like any other, under the source's
  name. The notes about them go away.
- **`[[aligned]]`** and the warning about parts that arrive in different cycles follow assigns
  too. The warning also covers a copy like `c_in`, whose parts can now have different routes.
- **Inside a wrapper,** the same rules apply. This lifts the limit of decision 0010 on ports that
  are joined to a block by an `assign`.

### Not included

- **A net that crosses an opened wrapper through an `assign`** from an input to an output. Its
  route would enter and leave the wrapper without a block there.
- **Assigns in generate blocks,** as for blocks.
- **Different paths for the readers of one copy.** This can be added later, by giving some of
  them a copy of their own.

### Order of work

Each step is useful without the next:

1. Follow plain assigns in `abut nets`.
2. Routes through them.

## Consequences

- `abut` works on more generated tops without changes to the generator.
- `abut nets` misses fewer connections. This matters more than the routes: a missed one can
  leave a net without a feedthrough until the layout shows it.
- **Some files that worked can now stop or change.** A route without `to` now also goes to the
  readers behind an `assign`. Before, `abut` stopped there and asked for `to`, so no output
  changes without notice. `[[aligned]]` can find a mismatch that it did not see before.
- New nets have to be declared before the first `assign` that uses them. Declaring
  them just before the first block, as for other nets, is too late in the example above.
- An `assign` whose text comes from a macro or an included file cannot be changed, as for port
  connections.
