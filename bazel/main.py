"""Run abut from Bazel, by `bazel run` or in an action of `abut_route`."""

import contextlib
import os
import sys
from pathlib import Path

from abut.cli import main


def run(argv: list[str]) -> int:
    if len(argv) == 1 and argv[0].startswith("@"):  # Bazel puts long command lines in a file
        argv = Path(argv[0][1:]).read_text().splitlines()
    if argv[:1] == ["--report"]:
        with open(argv[1], "w") as report, contextlib.redirect_stdout(report):
            return main(argv[2:])
    # `bazel run` starts in a directory of its own, not in the user's.
    os.chdir(os.environ.get("BUILD_WORKING_DIRECTORY", "."))
    return main(argv)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
