"""Bazel rules for abut."""

load("@rules_verilog//verilog:verilog_info.bzl", "VerilogInfo")

def _unique(items):
    return {item: None for item in items}.keys()

def _abut_route_impl(ctx):
    # Every library that `deps` need, each after the ones it needs itself.
    libraries = []
    for dep in ctx.attr.deps:
        libraries += dep[VerilogInfo].deps.to_list() + [dep[VerilogInfo]]

    srcs = _unique([f for lib in libraries for f in lib.srcs.to_list()] + ctx.files.srcs)
    hdrs = _unique([f for lib in libraries for f in lib.hdrs.to_list()] + ctx.files.hdrs)
    data = _unique([f for lib in libraries for f in lib.data.to_list()])
    if not srcs:
        fail("abut_route needs the design, in `srcs` or `deps`")

    defines = {}
    for new in [lib.defines for lib in libraries] + [ctx.attr.defines]:
        for name, value in new.items():
            if defines.setdefault(name, value) != value:
                fail("macro `{}` is defined as both `{}` and `{}`".format(
                    name,
                    defines[name],
                    value,
                ))

    # A library can list directories that have no files in this build. abut rejects those.
    inputs = srcs + hdrs + data
    includes = [
        path
        for path in _unique(
            [path for lib in libraries for path in lib.includes.to_list()] +
            [f.dirname for f in ctx.files.hdrs],
        )
        if any([f.path.startswith(path + "/") for f in inputs])
    ]

    # abut writes every source file, changed or not, under its own name.
    routed = []
    sources = {}
    for f in srcs:
        if f.basename in sources:
            fail("{} and {} have the same name, and abut writes all files to one directory".format(
                sources[f.basename].short_path,
                f.short_path,
            ))
        sources[f.basename] = f
        routed.append(ctx.actions.declare_file("{}/{}".format(ctx.label.name, f.basename)))
    report = ctx.actions.declare_file(ctx.label.name + ".txt")

    args = ctx.actions.args()
    args.use_param_file("@%s")
    args.set_param_file_format("multiline")
    args.add("--report", report)
    args.add("route")
    args.add("--routes", ctx.file.routes)
    args.add("--out", routed[0].dirname)
    if ctx.attr.allow_missing_modules:
        args.add("--allow-missing-modules")
    args.add_all(includes, before_each = "--include-dir")
    args.add_all(
        [name + ("=" + value if value else "") for name, value in defines.items()],
        before_each = "--define",
    )
    args.add_all(srcs)
    ctx.actions.run(
        executable = ctx.executable._abut,
        arguments = [args],
        inputs = inputs + [ctx.file.routes],
        outputs = routed + [report],
        mnemonic = "AbutRoute",
        progress_message = "Adding feedthroughs for %{label}",
    )

    last = libraries[-1] if libraries else None
    return [
        DefaultInfo(files = depset(routed)),
        OutputGroupInfo(report = depset([report])),
        VerilogInfo(
            srcs = depset(routed),
            hdrs = depset(hdrs),
            data = depset(data),
            defines = defines,
            includes = depset(includes),
            library = ctx.label.name,
            standard = last.standard if last else "",
            top_module = last.top_module if last else "",
            vhdl_deps = depset(transitive = [lib.vhdl_deps for lib in libraries]),
        ),
    ]

abut_route = rule(
    doc = """Adds feedthroughs to a design, as `abut route` does.

The result has all of the design's source files, with the feedthroughs added. Use it in
place of the design: as files, or as a `verilog_library`. The output group `report` has what
`abut route` prints.""",
    implementation = _abut_route_impl,
    attrs = {
        "allow_missing_modules": attr.bool(
            doc = "Accept modules without source, such as memories. The build prints their names.",
        ),
        "defines": attr.string_dict(
            doc = "Preprocessor macros, as `NAME: VALUE`. An empty value defines `NAME` alone.",
        ),
        "deps": attr.label_list(
            doc = "The design, as `verilog_library` targets. Everything they depend on is included.",
            providers = [VerilogInfo],
        ),
        "hdrs": attr.label_list(
            doc = "Headers that `srcs` include. Their directories are searched.",
            allow_files = True,
        ),
        "routes": attr.label(
            doc = "The routes file.",
            allow_single_file = [".toml"],
            mandatory = True,
        ),
        "srcs": attr.label_list(
            doc = "The design, as files.",
            allow_files = [".sv", ".v"],
        ),
        "_abut": attr.label(
            default = "//bazel:abut",
            executable = True,
            cfg = "exec",
        ),
    },
    provides = [VerilogInfo],
)
