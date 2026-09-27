"""vault-schema command line. The single interface for people and skills."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

from features.vault_schema.census import read_note, run_census, scan_vault, walk_vault
from features.vault_schema.frontmatter import parse_frontmatter
from features.vault_schema.registry import RegistryError, load_registry
from features.vault_schema.render import render_docs, render_map
from features.vault_schema.resolve import resolve_type
from features.vault_schema.seed import draft_registry
from features.vault_schema.validate import validate_note


class UsageError(Exception):
    pass


def _parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=".", help="vault root (default: current directory)")
    common.add_argument("--registry", help="registry file (default: <vault>/vault-schema.yaml)")
    common.add_argument("--text", action="store_true", help="human-readable output instead of JSON")
    parser = argparse.ArgumentParser(prog="vault-schema")
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", parents=[common], help="validate one note or a draft on stdin")
    v.add_argument("file", help="path to a note, or - for stdin")
    v.add_argument("--as", dest="as_path", help="vault-relative path to validate the note as")
    sub.add_parser("drift", parents=[common], help="validate the whole vault")
    r = sub.add_parser("render", parents=[common], help="generate docs or a Mermaid map")
    r.add_argument("what", choices=["docs", "map"])
    r.add_argument("--out", help="write docs to this file instead of stdout")
    s = sub.add_parser("seed", parents=[common], help="draft a registry from the vault's notes")
    s.add_argument("--exclude", action="append", default=[], help="directory name or glob to skip")
    return parser, sub, common


def _exit_code(findings):
    return 1 if any(not f.informational for f in findings) else 0


def _print_findings(findings, as_text):
    if as_text:
        for f in findings:
            fix = f"  (fix: {f.suggested_fix})" if f.suggested_fix else ""
            print(f"{f.path}: {f.kind} {f.field or ''}: {f.detail}{fix}")
    else:
        print(json.dumps([f.to_dict() for f in findings], indent=1, ensure_ascii=False))


def _cmd_validate(args, registry, vault):
    if args.file == "-":
        if not args.as_path:
            raise UsageError("validate - requires --as REL_PATH")
        text, rel = sys.stdin.read(), args.as_path
    else:
        path = Path(args.file).resolve()
        if args.as_path:
            rel = args.as_path
        else:
            try:
                rel = path.relative_to(vault).as_posix()
            except ValueError:
                raise UsageError(f"{path} is outside the vault; pass --as REL_PATH") from None
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise UsageError(f"cannot read {path}: {exc.strerror or exc}") from None
    _, _, _, index = scan_vault(vault, registry)
    fm, err = parse_frontmatter(text)
    findings = validate_note(registry, rel, fm, err, resolve_type(registry, rel, fm), index)
    _print_findings(findings, args.text)
    return _exit_code(findings)


def _cmd_drift(args, registry, vault):
    census = run_census(vault, registry)
    summary = Counter(f.kind for f in census.findings)
    raw = sorted(census.raw_type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if args.text:
        invalid = sum(1 for f in census.findings if not f.informational)
        print(f"notes: {len(census.notes)}   other files: {len(census.others)}   "
              f"distinct raw types: {len(raw)}")
        print(f"findings: {invalid} invalid, {len(census.findings) - invalid} informational")
        for kind, count in sorted(summary.items()):
            print(f"  {kind}: {count}")
    else:
        print(json.dumps({
            "notes": len(census.notes),
            "other_files": len(census.others),
            "raw_types": dict(raw),
            "summary": dict(sorted(summary.items())),
            "findings": [f.to_dict() for f in census.findings],
        }, indent=1, ensure_ascii=False))
    return _exit_code(census.findings)


def _cmd_render(args, registry, vault):
    census = run_census(vault, registry)
    if args.what == "map":
        sys.stdout.write(render_map(registry, census))
        return 0
    docs = render_docs(registry, census)
    if args.out:
        Path(args.out).write_text(docs, encoding="utf-8")
    else:
        sys.stdout.write(docs)
    return 0


COMMANDS = {"validate": _cmd_validate, "drift": _cmd_drift, "render": _cmd_render}


def main(argv=None):
    parser, _, _ = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    vault = Path(args.vault).resolve()
    try:
        if args.cmd in EXTRA_COMMANDS:
            return EXTRA_COMMANDS[args.cmd](args, vault)
        registry = load_registry(args.registry or vault / "vault-schema.yaml")
        return COMMANDS[args.cmd](args, registry, vault)
    except RegistryError as exc:
        print(f"vault-schema: registry error: {exc}", file=sys.stderr)
        return 2
    except UsageError as exc:
        print(f"vault-schema: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # never exit 1 on a crash: 1 means "findings" (FR-013, FR-019)
        print(f"vault-schema: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


# Commands that do not need a registry (seed, Task 9) register here.
def _cmd_seed(args, vault):
    exclude = tuple(args.exclude)
    files = list(walk_vault(vault, exclude))
    notes = [read_note(vault, p) for p, is_md in files if is_md]
    others = [p for p, is_md in files if not is_md]
    sys.stdout.write(yaml.safe_dump(draft_registry(notes, others, exclude),
                                    sort_keys=False, allow_unicode=True))
    return 0


EXTRA_COMMANDS = {"seed": _cmd_seed}


if __name__ == "__main__":
    sys.exit(main())
