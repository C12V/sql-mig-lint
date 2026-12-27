from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .splitter import SqlStatement, split_sql


@dataclass(frozen=True)
class LintFinding:
    rule_id: str
    severity: str
    message: str
    line: int
    file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "message": self.message,
            "line": self.line,
            "file": self.file,
        }


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    default_severity: str
    description: str
    check: Callable[[str], str | None]


def _check_drop_table(code: str) -> str | None:
    if re.search(r"\bDROP\s+TABLE\b", code, re.IGNORECASE):
        return "DROP TABLE is destructive and permanently removes data."
    return None


def _check_drop_column(code: str) -> str | None:
    if re.search(r"\bALTER\s+TABLE\b.+\bDROP\s+(?:COLUMN\s+)?\S+", code, re.IGNORECASE | re.DOTALL):
        return "ALTER TABLE ... DROP COLUMN permanently removes a column."
    return None


def _check_truncate(code: str) -> str | None:
    if re.search(r"\bTRUNCATE\s+(?:TABLE\s+)?\S+", code, re.IGNORECASE):
        return "TRUNCATE removes all rows from a table."
    return None


def _check_delete_no_where(code: str) -> str | None:
    if re.search(r"^\s*DELETE\s+FROM\b", code, re.IGNORECASE):
        if not re.search(r"\bWHERE\b", code, re.IGNORECASE):
            return "DELETE without WHERE affects every row in the table."
    return None


def _check_update_no_where(code: str) -> str | None:
    if re.search(r"^\s*UPDATE\b.+\bSET\b", code, re.IGNORECASE | re.DOTALL):
        if not re.search(r"\bWHERE\b", code, re.IGNORECASE):
            return "UPDATE without WHERE modifies every row in the table."
    return None


def _check_add_col_not_null_no_default(code: str) -> str | None:
    match = re.search(
        r"\bALTER\s+TABLE\b.+\bADD\s+(?:COLUMN\s+)?(.+)",
        code,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        tail = match.group(1)
        if re.search(r"\bNOT\s+NULL\b", tail, re.IGNORECASE) and not re.search(
            r"\bDEFAULT\b", tail, re.IGNORECASE
        ):
            return "ADD COLUMN NOT NULL without DEFAULT breaks existing rows."
    return None


def _check_create_table_if_not_exists(code: str) -> str | None:
    if re.search(r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", code, re.IGNORECASE):
        if not re.search(
            r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+IF\s+NOT\s+EXISTS\b",
            code,
            re.IGNORECASE,
        ):
            return "CREATE TABLE should use IF NOT EXISTS for idempotency."
    return None


def _check_create_index_if_not_exists(code: str) -> str | None:
    if re.search(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b", code, re.IGNORECASE):
        if not re.search(
            r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\b",
            code,
            re.IGNORECASE,
        ):
            return "CREATE INDEX should use IF NOT EXISTS for idempotency."
    return None


def _check_drop_if_exists(code: str) -> str | None:
    if re.search(r"\bDROP\s+(?:TABLE|INDEX|VIEW|TRIGGER)\b", code, re.IGNORECASE):
        if not re.search(
            r"\bDROP\s+(?:TABLE|INDEX|VIEW|TRIGGER)\s+IF\s+EXISTS\b",
            code,
            re.IGNORECASE,
        ):
            return "DROP statement should include IF EXISTS."
    return None


def _check_insert_select_star(code: str) -> str | None:
    if re.search(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b.+\bSELECT\s+\*", code, re.IGNORECASE | re.DOTALL):
        return "Avoid SELECT * in INSERT INTO statements; list columns explicitly."
    return None


RULES: list[RuleSpec] = [
    RuleSpec("DROP_TABLE", "error", "Disallow DROP TABLE statements.", _check_drop_table),
    RuleSpec("DROP_COLUMN", "error", "Disallow ALTER TABLE DROP COLUMN.", _check_drop_column),
    RuleSpec("TRUNCATE_TABLE", "error", "Disallow TRUNCATE TABLE statements.", _check_truncate),
    RuleSpec("DELETE_WITHOUT_WHERE", "error", "Require WHERE clause on DELETE.", _check_delete_no_where),
    RuleSpec("UPDATE_WITHOUT_WHERE", "error", "Require WHERE clause on UPDATE.", _check_update_no_where),
    RuleSpec(
        "ADD_COLUMN_NOT_NULL_NO_DEFAULT",
        "error",
        "Require DEFAULT when adding a NOT NULL column.",
        _check_add_col_not_null_no_default,
    ),
    RuleSpec(
        "CREATE_TABLE_WITHOUT_IF_NOT_EXISTS",
        "warning",
        "Prefer CREATE TABLE IF NOT EXISTS.",
        _check_create_table_if_not_exists,
    ),
    RuleSpec(
        "CREATE_INDEX_WITHOUT_IF_NOT_EXISTS",
        "warning",
        "Prefer CREATE INDEX IF NOT EXISTS.",
        _check_create_index_if_not_exists,
    ),
    RuleSpec(
        "DROP_WITHOUT_IF_EXISTS",
        "warning",
        "Prefer IF EXISTS on DROP statements.",
        _check_drop_if_exists,
    ),
    RuleSpec(
        "SELECT_STAR_IN_INSERT",
        "warning",
        "Avoid SELECT * inside INSERT INTO.",
        _check_insert_select_star,
    ),
]


def load_rule_config(path: Path) -> dict[str, str]:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")
    raw = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Config file must contain a JSON object.")
    overrides: dict[str, str] = {}
    for rule_id, value in raw.items():
        if value is False or str(value).lower() == "off":
            overrides[rule_id] = "off"
        elif str(value).lower() in ("error", "warning", "info"):
            overrides[rule_id] = str(value).lower()
        else:
            raise ValueError(f"Invalid severity {value!r} for rule {rule_id!r}")
    return overrides


def lint_statements(
    statements: list[SqlStatement],
    config: dict[str, str] | None = None,
    file_name: str | None = None,
) -> list[LintFinding]:
    overrides = config or {}
    findings: list[LintFinding] = []

    for stmt in statements:
        for rule in RULES:
            severity = overrides.get(rule.rule_id, rule.default_severity)
            if severity == "off":
                continue
            message = rule.check(stmt.code_only)
            if message is not None:
                findings.append(
                    LintFinding(
                        rule_id=rule.rule_id,
                        severity=severity,
                        message=message,
                        line=stmt.start_line,
                        file=file_name,
                    )
                )

    return findings


def lint_sql(
    sql: str,
    config: dict[str, str] | None = None,
    file_name: str | None = None,
) -> list[LintFinding]:
    return lint_statements(split_sql(sql), config=config, file_name=file_name)
