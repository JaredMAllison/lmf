"""CLI: python -m household <command> --vault <path>. Later tasks add more subcommands."""
import argparse
import shutil
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "template"


def cmd_init(args) -> int:
    target = Path(args.vault)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        print(f"error: {target} exists and is not an empty directory", file=sys.stderr)
        return 1
    shutil.copytree(TEMPLATE, target, dirs_exist_ok=True)
    print(f"created household vault at {target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="household")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create a new household vault from the template")
    p.add_argument("--vault", default=".", help="vault directory (default: current)")
    p.set_defaults(func=cmd_init)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
