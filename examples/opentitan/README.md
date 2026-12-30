# Routing two OpenTitan chips

A test of `abut` on designs that were not written for it: Earl Grey and Darjeeling, two
chips of the open source [OpenTitan](https://github.com/lowRISC/opentitan) project.

It is a test of the RTL edits, not of a floorplan. There is no placement, so each connection
goes through a randomly chosen block, and the design is not simulated.

## Running it

With `abut` installed and Git on your `PATH`:

```sh
python run.py                   # both chips
python run.py earlgrey --lint   # one chip, and lint the output with Verilator
```

This downloads about 23 MB of RTL from GitHub, at commit
[`33741b2`](https://github.com/lowRISC/opentitan/tree/33741b2936d0e9f2f9b5394cabd9daf6dc861fe0),
and puts everything in `build/opentitan` at the root of this repository. It takes 3 to
4 minutes and up to 3.5 GB of memory. Linting adds about a minute per chip.

The script fails if a connection is wrong or if Verilator reports an error.

To look at a chip yourself after that, start in the directory with the RTL:

```sh
cd ../../build/opentitan/rtl
abut nets --top top_earlgrey --open earlgrey_pd_main -f ../../../examples/opentitan/earlgrey.f
```

## What it does

1. It lists the connections between blocks. The blocks are those inside the module for each
   power domain, not the two domains themselves.
2. It tries a route for each connection by itself, through a random block of the domain that
   the sink is in.
3. It combines as many of these routes as go together, and writes the design with
   `abut route`. Random routes get in each other's way: two routes for one net may need the
   same block, for example.
4. It reads the output back and follows every input bit of every block to the bit that drives
   it. That bit has to be the same as in the original design, and every route has to go
   through its block. This uses `abut`'s own reader, but not its plan. Linting is a check by
   another tool.

## Results

From December 29, 2026, on a laptop with an AMD Ryzen 7 PRO 6850U processor:

| | Earl Grey | Darjeeling |
| --- | ---: | ---: |
| Connections between blocks | 1,248 | 899 |
| Can go through another block | 1,244 | 899 |
| Routes in one design | 1,205 | 863 |
| Seconds for `abut route` | 6.0 | 5.2 |
| Input bits that go through a feedthrough | 36,278 | 37,352 |
| Input bits traced | 37,595 | 40,860 |
| Input bits that cannot be traced | 301 | 106 |
| Wrong connections | 0 | 0 |
| Verilator errors | 0 | 0 |

- The four connections that failed are for clocks and resets. The chosen block already reads
  the net, but through a port that connects to only a part of it, or to other nets as well.
  `abut` stops with an error for these; see
  [Current limits](../../docs/architecture.md#current-limits).
- The bits that cannot be traced do not come from a single output bit, in the original
  either. They come from logic or constants, for example.
- The results depend on the random blocks. With `--seed 2`, 1,241 and 899 connections can go
  through another block, and 1,203 and 867 routes go together. No connection is wrong.

## Files

| File | |
| ---- | - |
| `run.py` | The script |
| `earlgrey.f`, `darjeeling.f` | The chips' source files, taken from OpenTitan's FuseSoC core files |

`tests/test_opentitan_example.py` runs the same steps on a small design, and checks that wrong
connections are found.

OpenTitan is under the Apache License 2.0. None of its RTL is in this repository.
