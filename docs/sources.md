# Giving abut your design

`abut nets`, `abut plan` and `abut route` all read the design the same way. They need every
source file, and they read the whole design, like a simulator does.

## File lists

If your project has a file list (`.f` file) for simulation or synthesis, `abut` can read it:

```sh
abut nets --top top -f rtl/top.f
abut route -r routes.toml -f rtl/top.f -o out
```

Use `-f` if the paths in the list are relative to the directory you are in, and `-F` if they are
relative to the list. You can give several lists, and add files, `-I` and `-D` on the command
line.

A list can have:

| | |
| - | - |
| `rtl/top.sv` | A source file |
| `+incdir+<dir>`, `-I <dir>` | A directory to search for `` `include `` files |
| `+define+<name>=<value>`, `-D <name>=<value>` | A macro. The value is optional. |
| `-y <dir>` | A directory to search for missing modules, in files with the module's name |
| `-v <file>` | A file to search for missing modules |
| `+libext+<.ext>` | Another file extension for `-y`, besides `.v` and `.sv` |
| `-f <list>`, `-F <list>` | Another list |
| `$NAME`, `${NAME}`, `$(NAME)` | An environment variable |
| `// ...`, `# ...`, `/* ... */` | A comment |

`abut` stops at any other option, such as `-timescale=1ns/1ps`, because it cannot know whether it
matters. Keep the options of one tool in a list of their own. Directories that do not exist are
skipped.

`abut route` writes every file that it read, changed or not, into one directory. That includes
library files, so your next tool should not read those from the library as well. Two files
cannot have the same name.

## Modules without source

A design often has modules that you have no RTL for: memories, pads, PLLs or licensed blocks.
`abut` stops at them, in case a file was forgotten:

```text
b.sv:8:5: error: unknown module 'vendor_sram_256x32'
```

If the source is meant to be missing, add `--allow-missing-modules`. `abut` then goes on without
it, and prints the names every time. Check that you expect all of them:

```text
warning: no source for 1 module(s): vendor_sram_256x32
```

What this changes depends on where the module is used:

- **Inside a block,** such as a memory in a CPU, it makes no difference. Routes can go to,
  from and through the block as usual.
- **Next to the blocks,** in the top module or in a wrapper that you open, `abut` does not know
  which of its ports are inputs and outputs. It does not list its connections, and routes
  cannot go to, from or through it. If a net goes there and also to other blocks, list the others
  in `to`. The missing module's connection stays on the original net.

To route a net to or from such a module, write an empty module with its ports, and add it to
the sources:

```systemverilog
module vendor_pll (input logic ref_clk, output logic clk, output logic locked);
endmodule
```

`abut route` writes this file too. Leave it out when you pass the output to a tool that has the
real module.

`abut` also needs the empty module if the top module connects the instance with `.*`, or uses a
name inside it, such as `u_pll.locked`.
