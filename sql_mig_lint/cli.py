from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .dry_run import run_dry_run
from .rules import lint_sql, load_rule_config


def _collect_sql_files(target: Path) -> list[Path]:
    resolved = target.resolve()
    if resolved.is_file():
        if resolved.suffix.lower() != ".sql":
            raise ValueError(f"Expected a .sql file: {target}")
        return [resolved]
    if resolved.is_dir():
        files = []
        for path in sorted(resolved.iterdir()):
            if path.is_file() and path.suffix.lower() == ".sql":
                path.resolve().relative_to(resolved)
                files.append(path)
        return files
    raise FileNotFoundError(f"Path not found: {target}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sql-mig-lint",
        description="Lint SQL migrations for unsafe operations and dry-run against in-memory SQLite.",
    )
    parser.add_argument("target", type=Path, help="SQL migration file or directory.")
    parser.add_argument("--config", type=Path, default=None, help="JSON rule severity overrides.")
    parser.add_argument("--dry-run", action="store_true", help="Execute migrations in sqlite3(:memory:).")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--fail-on", choices=("error", "warning"), default="error")
    return parser


def _render_text(findings: list, dry_run_result) -> str:
    lines: list[str] = []
    if not findings:
        lines.append("Lint: OK (no findings).")
    else:
        for f in findings:
            loc = f"{f.file}:{f.line}" if f.file else f"line {f.line}"
            lines.append(f"[{f.severity.upper()}] {f.rule_id} ({loc}): {f.message}")

    if dry_run_result is not None:
        if dry_run_result.ok:
            lines.append(f"\nDry-run: OK ({len(dry_run_result.applied_files)} file(s) applied).")
            for change in dry_run_result.changes:
                parts: list[str] = []
                if change.tables_created:
                    parts.append(f"+tables={','.join(change.tables_created)}")
                if change.tables_dropped:
                    parts.append(f"-tables={','.join(change.tables_dropped)}")
                for tbl, cols in change.columns_added.items():
                    parts.append(f"+cols({tbl})={','.join(cols)}")
                for tbl, cols in change.columns_removed.items():
                    parts.append(f"-cols({tbl})={','.join(cols)}")
                summary = " ".join(parts) if parts else "no schema diff"
                lines.append(f"  {change.file}: {summary}")
        else:
            lines.append(f"\nDry-run: FAILED in {dry_run_result.failed_file}: {dry_run_result.error}")

    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        files = _collect_sql_files(args.target)
        config = load_rule_config(args.config) if args.config is not None else None
        findings = []
        for path in files:
            sql = path.read_text(encoding="utf-8")
            findings.extend(lint_sql(sql, config=config, file_name=path.name))
        dry_run_result = run_dry_run(files) if args.dry_run else None
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.fail_on == "warning":
        lint_failed = any(f.severity in ("error", "warning") for f in findings)
    else:
        lint_failed = any(f.severity == "error" for f in findings)

    dry_failed = dry_run_result is not None and not dry_run_result.ok
    failed = lint_failed or dry_failed

    if args.format == "json":
        payload = {
            "ok": not failed,
            "findings": [f.to_dict() for f in findings],
            "dry_run": dry_run_result.to_dict() if dry_run_result is not None else None,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(_render_text(findings, dry_run_result))

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
