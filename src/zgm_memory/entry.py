"""Console entry point. `hook` takes a fast path that imports only what it needs; everything else goes to the CLI."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["hook"] and not ({"-h", "--help"} & set(args)):
        from zgm_memory.hook import run

        return run(wait="--wait" in args)
    from zgm_memory.cli import main as cli_main

    return cli_main(argv)


def legacy_main(argv: list[str] | None = None) -> int:
    """`0gm-msa-memory`, the command's name before the rename: deprecated, runs `0gm-memory` unchanged. The note goes
    to a terminal only, so MCP clients and agent hooks that still call the old name see no difference."""
    try:
        if sys.stderr.isatty():
            print(
                "0gm-msa-memory is now 0gm-memory; the old name will be removed in a later release.",
                file=sys.stderr,
            )
    except (AttributeError, ValueError):
        pass
    return main(argv)
