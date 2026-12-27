from __future__ import annotations

import re
from dataclasses import dataclass

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class SqlStatement:
    text: str
    code_only: str
    start_line: int


def _strip_comments_and_strings(sql: str) -> str:
    """Replace comments and quoted string/identifier contents with spaces while keeping length and newlines."""
    out: list[str] = []
    idx = 0
    length = len(sql)

    while idx < length:
        ch = sql[idx]
        nxt = sql[idx + 1] if idx + 1 < length else ""

        if ch == "-" and nxt == "-":
            out.append("  ")
            idx += 2
            while idx < length and sql[idx] != "\n":
                out.append(" ")
                idx += 1
            continue

        if ch == "/" and nxt == "*":
            out.append("  ")
            idx += 2
            while idx < length:
                if sql[idx] == "*" and idx + 1 < length and sql[idx + 1] == "/":
                    out.append("  ")
                    idx += 2
                    break
                out.append("\n" if sql[idx] == "\n" else " ")
                idx += 1
            continue

        if ch == "'":
            out.append("'")
            idx += 1
            while idx < length:
                if sql[idx] == "'" and idx + 1 < length and sql[idx + 1] == "'":
                    out.append("  ")
                    idx += 2
                    continue
                if sql[idx] == "'":
                    out.append("'")
                    idx += 1
                    break
                out.append("\n" if sql[idx] == "\n" else " ")
                idx += 1
            continue

        out.append(ch)
        idx += 1

    return "".join(out)


def _update_trigger_depth(
    word: str,
    in_trigger: bool,
    begin_depth: int,
    recent_words: list[str],
) -> tuple[bool, int]:
    upper = word.upper()
    if not in_trigger and upper == "TRIGGER":
        if "CREATE" in recent_words[-3:]:
            return True, begin_depth
    if in_trigger:
        if upper == "BEGIN":
            return True, begin_depth + 1
        if upper == "END" and begin_depth > 0:
            begin_depth -= 1
            if begin_depth == 0:
                return False, 0
    return in_trigger, begin_depth


def split_sql(sql: str) -> list[SqlStatement]:
    statements: list[SqlStatement] = []
    masked = _strip_comments_and_strings(sql)
    length = len(sql)

    buf_start = 0
    line = 1
    stmt_start_line: int | None = None
    in_trigger = False
    begin_depth = 0
    recent_words: list[str] = []
    idx = 0

    def flush(end_pos: int) -> None:
        nonlocal stmt_start_line, in_trigger, begin_depth, recent_words
        raw = sql[buf_start:end_pos].strip()
        code = masked[buf_start:end_pos].strip()
        if code:
            statements.append(
                SqlStatement(
                    text=raw,
                    code_only=code,
                    start_line=stmt_start_line or line,
                )
            )
        stmt_start_line = None
        in_trigger = False
        begin_depth = 0
        recent_words = []

    while idx < length:
        ch = masked[idx]
        if ch == "\n":
            line += 1
            idx += 1
            continue

        if stmt_start_line is None and not ch.isspace():
            stmt_start_line = line

        if ch == "'":
            idx += 1
            while idx < length:
                if sql[idx] == "\n":
                    line += 1
                if sql[idx] == "'" and idx + 1 < length and sql[idx + 1] == "'":
                    idx += 2
                    continue
                if sql[idx] == "'":
                    idx += 1
                    break
                idx += 1
            continue

        if ch == '"':
            idx += 1
            while idx < length:
                if sql[idx] == "\n":
                    line += 1
                if sql[idx] == '"' and idx + 1 < length and sql[idx + 1] == '"':
                    idx += 2
                    continue
                if sql[idx] == '"':
                    idx += 1
                    break
                idx += 1
            continue

        if ch.isalpha() or ch == "_":
            match = _WORD_RE.match(masked, idx)
            if match is not None:
                word = match.group(0)
                recent_words.append(word.upper())
                if len(recent_words) > 6:
                    recent_words.pop(0)
                in_trigger, begin_depth = _update_trigger_depth(
                    word, in_trigger, begin_depth, recent_words
                )
                idx = match.end()
                continue

        if ch == ";" and not (in_trigger and begin_depth > 0):
            # A trigger header can contain ';' only after BEGIN, so if TRIGGER was declared
            # and BEGIN has already opened, keep buffering until END;.
            flush(idx)
            buf_start = idx + 1
            idx += 1
            continue

        idx += 1

    if buf_start < length:
        flush(length)

    return statements
