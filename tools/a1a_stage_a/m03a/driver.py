"""Default read-only preparation; future execute path is separately gated."""
import argparse
import json
from pathlib import Path
import sys

from .config import authorize


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("prepare", "check", "execute"), default="prepare")
    parser.add_argument("--approval", type=Path)
    args = parser.parse_args(argv)
    if args.mode != "execute":
        print(json.dumps(dict(status="PREPARATION_ONLY", measurement="NOT_EXECUTED",
                              execution_approval="SEPARATELY_REQUIRED")))
        return 0
    try:
        approval, configuration = authorize(args.approval)
        # Import runtime only after the complete read-only authorization gate.
        from .runtime import execute_approved
        execute_approved(approval, configuration, args.approval)
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        print("M03-A BLOCKED/INCOMPLETE: " + str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
