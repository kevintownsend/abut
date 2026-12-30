# Using abut with Bazel

The `abut_route` rule runs `abut route` as part of a build. It gets `abut` and everything it
needs by itself, so there is nothing to install. It needs Bazel 8 or later.

## Set up

Add this to your `MODULE.bazel`, with a commit from `main` or from your fork:

```starlark
bazel_dep(name = "abut")
git_override(
    module_name = "abut",
    commit = "<commit>",
    remote = "https://github.com/kevintownsend/abut",
)
```

To update `abut`, change the commit.

## Add feedthroughs

```starlark
load("@abut//bazel:defs.bzl", "abut_route")

abut_route(
    name = "top_routed",
    routes = "routes.toml",
    deps = [":top"],
)
```

`:top` is a `verilog_library` from [rules_verilog](https://github.com/hw-bzl/rules_verilog).
`abut` reads all of the libraries it depends on too, with their headers and macros.

If your build does not use `verilog_library`, list the files:

```starlark
abut_route(
    name = "top_routed",
    srcs = glob(["rtl/*.sv"]),
    hdrs = ["rtl/reset.svh"],
    defines = {"ACTIVE_LOW_RESET": ""},
    routes = "routes.toml",
)
```

[examples/bazel](../examples/bazel/BUILD.bazel) is a small project that does both.

## Use the result

`:top_routed` has all of the design's source files, whether they changed or not. Use it in
place of the design, not together with it:

- In `deps` of another rule that takes a `verilog_library`. It is one library, with the
  headers and macros of the design.
- In `srcs` of a rule that takes files.

To see what `abut route` printed, build the report:

```sh
bazel build //path/to:top_routed --output_groups=report
cat bazel-bin/path/to/top_routed.txt
```

## Run other commands

`bazel run` runs the command line, in the directory you are in:

```sh
bazel run @abut -- nets --top top rtl/*.sv
```

## Attributes

| Attribute | |
| --------- | - |
| `routes` | The routes file. Required. |
| `deps` | The design, as `verilog_library` targets |
| `srcs` | The design, as `.sv` and `.v` files. Can be used together with `deps`. |
| `hdrs` | Headers that `srcs` include. Their directories are searched. |
| `allow_missing_modules` | Accept [modules without source](sources.md#modules-without-source), such as memories. The build prints their names. |
| `defines` | Preprocessor macros, as `{"NAME": "VALUE"}`. An empty value defines the name alone. |

## Limits

- Two source files cannot have the same name, even in different directories.
- A macro cannot have different values in different libraries, as `abut` reads the design with
  one set of macros.
