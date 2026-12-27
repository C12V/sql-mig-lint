from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from sql_mig_lint import RULES, lint_sql, run_dry_run, split_sql
from sql_mig_lint.cli import main


class TestSqlMigLint(unittest.TestCase):
    def test_split_sql_respects_semicolon_in_strings(self) -> None:
        sql = "INSERT INTO notes (body) VALUES ('a;b;c'); INSERT INTO notes (body) VALUES ('it''s; ok');"
        stmts = split_sql(sql)
        self.assertEqual(len(stmts), 2)
        self.assertIn("'a;b;c'", stmts[0].text)
        self.assertIn("'it''s; ok'", stmts[1].text)

    def test_split_sql_ignores_comments_and_preserves_lines(self) -> None:
        sql = (
            "-- DROP TABLE users;\n"
            "/* TRUNCATE TABLE orders; */\n"
            "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n"
        )
        stmts = split_sql(sql)
        self.assertEqual(len(stmts), 1)
        self.assertEqual(stmts[0].start_line, 3)

    def test_split_sql_trigger_begin_end_block(self) -> None:
        sql = (
            "CREATE TABLE IF NOT EXISTS log (msg TEXT);\n"
            "CREATE TRIGGER trg_after_user AFTER INSERT ON users\n"
            "BEGIN\n"
            "  INSERT INTO log (msg) VALUES ('created');\n"
            "  INSERT INTO log (msg) VALUES ('audit');\n"
            "END;\n"
            "SELECT 1;\n"
        )
        stmts = split_sql(sql)
        self.assertEqual(len(stmts), 3)
        self.assertTrue(stmts[1].text.startswith("CREATE TRIGGER"))
        self.assertTrue(stmts[1].text.endswith("END"))

    def test_no_false_positives_for_keywords_in_comments_or_strings(self) -> None:
        sql = (
            "-- DROP TABLE users; DELETE FROM users;\n"
            "/* UPDATE users SET a = 1; TRUNCATE TABLE users; */\n"
            "INSERT INTO logs (msg) VALUES ('DROP TABLE users; TRUNCATE TABLE orders;');\n"
        )
        findings = lint_sql(sql)
        self.assertEqual(findings, [])

    def test_rule_count_is_ten(self) -> None:
        self.assertEqual(len(RULES), 10)

    def test_rule_drop_table_and_drop_without_if_exists(self) -> None:
        findings = lint_sql("DROP TABLE users;")
        ids = {f.rule_id for f in findings}
        self.assertIn("DROP_TABLE", ids)
        self.assertIn("DROP_WITHOUT_IF_EXISTS", ids)

    def test_rule_drop_column(self) -> None:
        findings = lint_sql("ALTER TABLE users DROP COLUMN legacy;")
        self.assertIn("DROP_COLUMN", {f.rule_id for f in findings})

    def test_rule_truncate_table(self) -> None:
        findings = lint_sql("TRUNCATE TABLE sessions;")
        self.assertIn("TRUNCATE_TABLE", {f.rule_id for f in findings})

    def test_rule_delete_without_where(self) -> None:
        bad = lint_sql("DELETE FROM sessions;")
        self.assertIn("DELETE_WITHOUT_WHERE", {f.rule_id for f in bad})
        good = lint_sql("DELETE FROM sessions WHERE expired = 1;")
        self.assertEqual(good, [])

    def test_rule_update_without_where(self) -> None:
        bad = lint_sql("UPDATE users SET active = 0;")
        self.assertIn("UPDATE_WITHOUT_WHERE", {f.rule_id for f in bad})
        good = lint_sql("UPDATE users SET active = 0 WHERE id = 1;")
        self.assertEqual(good, [])

    def test_rule_add_column_not_null_no_default(self) -> None:
        bad = lint_sql("ALTER TABLE users ADD COLUMN role TEXT NOT NULL;")
        self.assertIn("ADD_COLUMN_NOT_NULL_NO_DEFAULT", {f.rule_id for f in bad})
        good = lint_sql("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user';")
        self.assertEqual(good, [])

    def test_rule_create_table_and_index_without_if_not_exists(self) -> None:
        sql = "CREATE TABLE items (id INTEGER); CREATE INDEX idx_items_id ON items(id);"
        ids = {f.rule_id for f in lint_sql(sql)}
        self.assertIn("CREATE_TABLE_WITHOUT_IF_NOT_EXISTS", ids)
        self.assertIn("CREATE_INDEX_WITHOUT_IF_NOT_EXISTS", ids)

    def test_rule_select_star_in_insert(self) -> None:
        bad = lint_sql("INSERT INTO archive SELECT * FROM items;")
        self.assertIn("SELECT_STAR_IN_INSERT", {f.rule_id for f in bad})
        good = lint_sql("INSERT INTO archive (id) SELECT id FROM items;")
        self.assertEqual(good, [])

    def test_configurable_rule_overrides(self) -> None:
        sql = "DROP TABLE IF EXISTS temp_data;"
        findings = lint_sql(sql, config={"DROP_TABLE": "off"})
        self.assertEqual(findings, [])

        findings_warn = lint_sql(sql, config={"DROP_TABLE": "warning"})
        self.assertEqual(findings_warn[0].severity, "warning")

    def test_dry_run_three_migrations_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            m1 = root / "001_users.sql"
            m2 = root / "002_orders.sql"
            m3 = root / "003_add_email.sql"
            m1.write_text("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n", encoding="utf-8")
            m2.write_text(
                "CREATE TABLE IF NOT EXISTS orders ("
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id));\n",
                encoding="utf-8",
            )
            m3.write_text(
                "ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT '';\n",
                encoding="utf-8",
            )
            result = run_dry_run([m1, m2, m3])
            self.assertTrue(result.ok)
            self.assertEqual(len(result.applied_files), 3)
            self.assertEqual(result.changes[0].tables_created, ["users"])
            self.assertEqual(result.changes[1].tables_created, ["orders"])
            self.assertEqual(result.changes[2].columns_added, {"users": ["email"]})

    def test_dry_run_captures_fk_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            m1 = root / "001_schema.sql"
            m2 = root / "002_bad_fk.sql"
            m1.write_text(
                "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n"
                "CREATE TABLE IF NOT EXISTS orders ("
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id));\n",
                encoding="utf-8",
            )
            m2.write_text(
                "INSERT INTO orders (id, user_id) VALUES (1, 999);\n",
                encoding="utf-8",
            )
            result = run_dry_run([m1, m2])
            self.assertFalse(result.ok)
            self.assertEqual(result.failed_file, "002_bad_fk.sql")
            self.assertIn("FOREIGN KEY", result.error.upper())

    def test_cli_json_report_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mig = root / "001_init.sql"
            mig.write_text("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main([str(root), "--dry-run", "--format", "json"])
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["dry_run"]["changes"][0]["tables_created"], ["users"])

            bad = root / "002_drop.sql"
            bad.write_text("DROP TABLE users;\n", encoding="utf-8")
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                code2 = main([str(root), "--format", "json"])
            self.assertEqual(code2, 1)
            payload2 = json.loads(buf2.getvalue())
            self.assertFalse(payload2["ok"])
            self.assertTrue(any(f["rule_id"] == "DROP_TABLE" for f in payload2["findings"]))


if __name__ == "__main__":
    unittest.main()
