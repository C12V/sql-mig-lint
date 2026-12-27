from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .splitter import split_sql


@dataclass(frozen=True)
class SchemaChange:
    file: str
    tables_created: list[str]
    tables_dropped: list[str]
    columns_added: dict[str, list[str]]
    columns_removed: dict[str, list[str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "tables_created": self.tables_created,
            "tables_dropped": self.tables_dropped,
            "columns_added": self.columns_added,
            "columns_removed": self.columns_removed,
        }


@dataclass
class DryRunResult:
    ok: bool
    applied_files: list[str] = field(default_factory=list)
    changes: list[SchemaChange] = field(default_factory=list)
    failed_file: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "applied_files": self.applied_files,
            "changes": [c.to_dict() for c in self.changes],
            "failed_file": self.failed_file,
            "error": self.error,
        }


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _snapshot_schema(conn: sqlite3.Connection) -> dict[str, list[str]]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE ? ORDER BY name",
        ("table", "sqlite_%"),
    ).fetchall()
    schema: dict[str, list[str]] = {}
    for (table_name,) in rows:
        cols = conn.execute(f"PRAGMA table_info({_quote_ident(table_name)})").fetchall()
        schema[table_name] = [row[1] for row in cols]
    return schema


def _diff_schema(
    file_name: str,
    before: dict[str, list[str]],
    after: dict[str, list[str]],
) -> SchemaChange:
    before_tables = set(before.keys())
    after_tables = set(after.keys())

    created = sorted(after_tables - before_tables)
    dropped = sorted(before_tables - after_tables)
    added_cols: dict[str, list[str]] = {}
    removed_cols: dict[str, list[str]] = {}

    for table in sorted(before_tables & after_tables):
        b_cols = set(before[table])
        a_cols = set(after[table])
        if a_cols - b_cols:
            added_cols[table] = sorted(a_cols - b_cols)
        if b_cols - a_cols:
            removed_cols[table] = sorted(b_cols - a_cols)

    return SchemaChange(
        file=file_name,
        tables_created=created,
        tables_dropped=dropped,
        columns_added=added_cols,
        columns_removed=removed_cols,
    )


def run_dry_run(files: list[Path]) -> DryRunResult:
    result = DryRunResult(ok=True)
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        for path in files:
            resolved = path.resolve()
            sql = resolved.read_text(encoding="utf-8")
            before = _snapshot_schema(conn)
            try:
                for stmt in split_sql(sql):
                    conn.execute(stmt.text)
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                result.ok = False
                result.failed_file = path.name
                result.error = str(exc)
                return result
            after = _snapshot_schema(conn)
            result.applied_files.append(path.name)
            result.changes.append(_diff_schema(path.name, before, after))
    finally:
        conn.close()
    return result
