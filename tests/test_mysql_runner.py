import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import mysql_runner


class MysqlRunnerTests(unittest.TestCase):
    def test_initialization_creates_distinct_database_and_loads_schema(self):
        with patch.object(mysql_runner, "execute_sql") as execute:
            first = mysql_runner.initialize_run_database(3)
            second = mysql_runner.initialize_run_database(3)
        self.assertNotEqual(first, second)
        self.assertRegex(first, mysql_runner.DATABASE_NAME)
        self.assertEqual(execute.call_count, 4)
        self.assertEqual(
            execute.call_args_list[0].args[0],
            f"CREATE DATABASE `{first}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
        )
        self.assertIn("CREATE TABLE DimAccount", execute.call_args_list[1].args[0])
        self.assertEqual(execute.call_args_list[1].args[1], first)

    def test_failure_reports_the_database_without_cleanup(self):
        with patch.object(mysql_runner, "execute_sql", side_effect=[None, RuntimeError("DDL failed")]) as execute:
            with self.assertRaisesRegex(RuntimeError, r"initialization failed for tpcdi_sf12_[0-9a-f]{32}: DDL failed"):
                mysql_runner.initialize_run_database(12)
        self.assertEqual(execute.call_count, 2)

    def test_invalid_database_name_is_rejected_before_execution(self):
        with patch.object(mysql_runner.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "invalid run database"):
                mysql_runner.execute_sql("SELECT 1", "tpcdi; DROP DATABASE tpcdi")
            run.assert_not_called()

    def test_database_name_and_sql_are_passed_separately(self):
        database = "tpcdi_sf3_" + "a" * 32
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="1\n", stderr="")
        with patch.object(mysql_runner.subprocess, "run", return_value=result) as run:
            self.assertEqual(mysql_runner.execute_sql("SELECT 1;", database), "1\n")
        command = run.call_args.args[0]
        self.assertEqual(command[-1], database)
        self.assertNotIn("SELECT 1;", command)
        self.assertEqual(run.call_args.kwargs["input"], "SELECT 1;")
        self.assertNotIn("local_tpcdi_root", " ".join(command))

    def test_mysql_error_is_not_treated_as_success(self):
        result = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="schema error")
        with patch.object(mysql_runner.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "schema error"):
                mysql_runner.execute_sql("SELECT 1;")

    def test_file_streaming_enables_local_input_and_surfaces_errors(self):
        database = "tpcdi_sf3_" + "a" * 32
        result = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="load failed")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.txt"
            path.write_text("row\n", encoding="utf-8")
            with patch.object(mysql_runner.subprocess, "run", return_value=result) as run:
                with self.assertRaisesRegex(RuntimeError, "load failed"):
                    mysql_runner.execute_sql_with_file("LOAD DATA LOCAL INFILE '/dev/stdin';", path, database)
            self.assertIn("--local-infile=1", run.call_args.args[0])
            self.assertEqual(run.call_args.args[0][-1], database)
            self.assertEqual(run.call_args.kwargs["stdin"].name, str(path))

    def test_unsupported_scale_factor_does_not_issue_sql(self):
        with patch.object(mysql_runner, "execute_sql") as execute:
            with self.assertRaisesRegex(ValueError, "unsupported scale factor"):
                mysql_runner.initialize_run_database(2)
            execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
