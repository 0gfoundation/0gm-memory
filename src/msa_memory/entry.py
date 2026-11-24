"""Console entry point. `hook` takes a fast path that imports only what it needs; everything else goes to the CLI."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["hook"] and not ({"-h", "--help"} & set(args)):
        from msa_memory.hook import run

        return run(wait="--wait" in args)
    from msa_memory.cli import main as cli_main

    return cli_main(argv)
