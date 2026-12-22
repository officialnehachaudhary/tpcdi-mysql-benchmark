import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import clear_results, load_data, run_benchmark, run_main
from scripts.mysql_runner import execute_sql, initialize_run_database


PCR = (
    "0\t2024-01-01 00:00:00.000\n"
    "1\t2024-01-01 00:01:40.000\n"
    "2\t2024-01-01 00:31:40.000\n"
    "3\t2024-01-01 01:31:40.001\n"
)


class BenchmarkMetricsTests(unittest.TestCase):
    def test_metric_uses_pcrs_and_incremental_minimum(self):
        result = run_benchmark.metrics(PCR, {1: 10000, 2: 1800, 3: 3600})
        self.assertEqual(result["elapsed_seconds"], [100, 1800, 3600.001])
        self.assertEqual(result["derived_rps"], 9)
        self.assertTrue(result["incremental_over_3600_seconds"])

    def test_rejects_missing_duplicate_and_nonincreasing_pcrs(self):
        for value in (PCR[:-24], PCR + PCR.splitlines()[1] + "\n",
                      PCR.replace("00:01:40.000", "00:00:00.000")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                run_benchmark.metrics(value, {1: 1, 2: 1, 3: 1})

    def test_requires_exact_positive_digen_counts(self):
        valid = "\n".join(f"writer - TotalRecords for Batch{x}: {x}" for x in (1, 2, 3))
        self.assertEqual(run_benchmark.source_counts(valid), {1: 1, 2: 2, 3: 3})
        for invalid in (valid + "\n" + valid, valid.replace("Batch3: 3", "Batch3: 0")):
            with self.assertRaises(ValueError):
                run_benchmark.source_counts(invalid)

    def test_summary_keeps_failed_rows_without_fake_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            records = [{"sf": 3, "status": "failed", "error": "failed", "audit": "unavailable"}]
            run_benchmark.write_summary(directory, records)
            with (directory / "summary.csv").open(newline="", encoding="utf-8") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["derived_rps"], "")
            self.assertEqual(row["error"], "failed")
            self.assertFalse((directory / "derived_rps.png").exists())

    def test_run_preserves_success_and_failure_and_calls_each_load_once(self):
        try:
            import matplotlib
        except ImportError:
            self.skipTest("install requirements.txt to test chart output")
        self.assertTrue(matplotlib.__version__)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sf in (3, 12):
                data = root / "data" / "tpcdi" / f"sf{sf}"
                data.mkdir(parents=True)
                (data / "digen_report.txt").write_text(
                    "\n".join(f"writer - TotalRecords for Batch{x}: {x}" for x in (1, 2, 3)),
                    encoding="utf-8",
                )

            def load(sf, progress):
                if sf == 12:
                    raise ValueError("fixture failure")
                progress(database="fixture", pcr=PCR, visibility_max_gap_seconds=20)

            with patch.object(run_benchmark, "ROOT", root), \
                 patch.object(run_benchmark, "RESULTS", root / "results"), \
                 patch.object(run_benchmark, "validate_dataset"), \
                 patch.object(run_benchmark, "implementation_inventory", return_value={"fixture": "hash"}), \
                 patch.object(run_benchmark, "version", return_value="fixture"), \
                 patch.object(run_benchmark, "execute_sql", return_value="fixture"), \
                 patch.object(run_benchmark, "load_scale", side_effect=load) as loader:
                directory, records = run_benchmark.run([3, 12])
            self.assertEqual(loader.call_count, 2)
            self.assertEqual([record["status"] for record in records], ["completed", "failed"])
            self.assertEqual(json.loads((directory / "sf12.json").read_text())["error"], "fixture failure")
            self.assertEqual((directory / "derived_rps.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual((directory / "phase_elapsed.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            with (directory / "summary.csv").open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(rows[0]["derived_rps"])
            self.assertEqual(rows[0]["historical_rows"], "1")
            self.assertEqual(rows[0]["incremental_1_seconds"], "1800.0")
            self.assertEqual(rows[0]["incremental_2_rows"], "3")
            self.assertEqual(rows[1]["derived_rps"], "")

    def test_changed_source_fails_after_loading(self):
        try:
            import matplotlib
        except ImportError:
            self.skipTest("install requirements.txt to test chart output")
        self.assertTrue(matplotlib.__version__)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data" / "tpcdi" / "sf3"
            data.mkdir(parents=True)
            report = data / "digen_report.txt"
            report.write_text(
                "\n".join(f"writer - TotalRecords for Batch{x}: {x}" for x in (1, 2, 3)),
                encoding="utf-8",
            )

            def mutate(sf, progress):
                progress(pcr=PCR, visibility_max_gap_seconds=20)
                report.write_text("changed", encoding="utf-8")

            with patch.object(run_benchmark, "ROOT", root), \
                 patch.object(run_benchmark, "RESULTS", root / "results"), \
                 patch.object(run_benchmark, "validate_dataset"), \
                 patch.object(run_benchmark, "implementation_inventory", return_value={"fixture": "hash"}), \
                 patch.object(run_benchmark, "version", return_value="fixture"), \
                 patch.object(run_benchmark, "execute_sql", return_value="fixture"), \
                 patch.object(run_benchmark, "load_scale", side_effect=mutate):
                _, records = run_benchmark.run([3])
            self.assertEqual(records[0]["status"], "failed")
            self.assertIn("source files changed", records[0]["error"])
            self.assertNotIn("metrics", records[0])


class PipelineTests(unittest.TestCase):
    def test_load_calls_each_loader_once_and_uses_four_validations(self):
        calls = []

        def historical(sf, database):
            calls.append(("historical", sf, database))

        def incremental(sf, database, batch):
            calls.append(("incremental", sf, database, batch))

        class Worker:
            starts = [(1, 10.1), (2, 10.2), (2, 11)]

            def __init__(self, database):
                self.database = database

            def start(self):
                pass

            def check(self):
                pass

            def stop(self):
                pass

        updates = []
        with patch.object(load_data, "validate_dataset"), \
             patch.object(load_data, "initialize_run_database", return_value="db"), \
             patch.object(load_data, "run_sql_file") as sql_file, \
             patch.object(load_data, "start_phase"), \
             patch.object(load_data, "execute_sql", return_value=PCR), \
             patch.object(load_data, "HISTORICAL_LOADERS", (historical,)), \
             patch.object(load_data, "INCREMENTAL_LOADERS", (incremental,)), \
             patch.object(load_data, "VisibilityWorker", Worker), \
             patch.object(load_data.time, "monotonic", side_effect=[10, 12]):
            self.assertEqual(load_data.load_scale(3, lambda **kw: updates.append(kw)), "db")
        self.assertEqual([entry[0] for entry in calls], ["historical", "incremental", "incremental"])
        self.assertEqual([entry[-1] for entry in calls[1:]], [2, 3])
        self.assertEqual(sum(call.args[1] == "tpcdi_validation.sql" for call in sql_file.call_args_list), 4)
        self.assertEqual(updates[-1]["audit"], "unavailable")

    def test_main_generates_each_scale_then_calls_shared_benchmark_once(self):
        with patch.object(run_main, "generate_or_reuse") as generate, \
             patch.object(run_main, "run", return_value=(None, [{"status": "completed"}])) as run:
            self.assertEqual(run_main.main(["--sf", "3", "12"]), 0)
        self.assertEqual([call.args for call in generate.call_args_list], [(3,), (12,)])
        run.assert_called_once_with([3, 12])

    def test_visibility_failure_is_surfaced(self):
        worker = load_data.VisibilityWorker("db", interval=0.01)
        with patch.object(load_data, "run_sql_file", side_effect=RuntimeError("query failed")):
            with self.assertRaisesRegex(RuntimeError, "visibility query failed: query failed"):
                worker.start()
            with self.assertRaisesRegex(RuntimeError, "visibility query failed"):
                worker.stop()

    def test_visibility_cadence_is_measured_between_query_starts(self):
        worker = load_data.VisibilityWorker("db", interval=2)
        with patch.object(load_data, "run_sql_file"), \
             patch.object(load_data.time, "monotonic", side_effect=[0, 1, 1.6]), \
             patch.object(worker.stop_event, "wait", return_value=True) as wait:
            worker._run()
        self.assertAlmostEqual(wait.call_args.args[0], 1.4)


@unittest.skipUnless(os.environ.get("TPCDI_MYSQL_INTEGRATION") == "1",
                     "set TPCDI_MYSQL_INTEGRATION=1 to create a retained MySQL fixture database")
class VisibilityMySQLTests(unittest.TestCase):
    def test_validation_and_visibility_use_independent_sessions(self):
        database = initialize_run_database(3)
        load_data.run_sql_file(database, "tpcdi_validation.sql")
        load_data.start_phase(database, 2)
        worker = load_data.VisibilityWorker(database)
        worker.start()
        worker.stop()
        self.assertEqual([number for number, _ in worker.starts], [1, 2])
        output = execute_sql(
            "SELECT MessageType,COUNT(*) FROM DImessages "
            "WHERE MessageType IN ('PCR','Visibility_1','Visibility_2') "
            "GROUP BY MessageType ORDER BY MessageType;", database,
        )
        self.assertEqual({line.split("\t")[0] for line in output.splitlines()},
                         {"PCR", "Visibility_1", "Visibility_2"})
        first = execute_sql("SELECT CONNECTION_ID();", database).strip()
        second = execute_sql("SELECT CONNECTION_ID();", database).strip()
        self.assertNotEqual(first, second)


class CleanupTests(unittest.TestCase):
    def test_preview_and_selected_deletion_preserve_other_scales_and_unrelated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "results"
            directory = root / ("run_" + "a" * 32)
            directory.mkdir(parents=True)
            (directory / "manifest.json").write_text(
                json.dumps({"kind": "tpcdi-academic-results-v1"}), encoding="utf-8")
            for sf in (3, 12):
                (directory / f"sf{sf}.json").write_text(
                    json.dumps({"sf": sf, "status": "failed"}), encoding="utf-8")
            unrelated = root / "notes.txt"
            unrelated.write_text("keep", encoding="utf-8")
            with patch.object(clear_results, "RESULTS", root):
                self.assertEqual(clear_results.main([]), 0)
                self.assertTrue((directory / "sf3.json").exists())
                self.assertEqual(clear_results.main(["--yes"]), 0)
            self.assertFalse((directory / "sf3.json").exists())
            self.assertTrue((directory / "sf12.json").exists())
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

    def test_unknown_file_prevents_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / ("run_" + "b" * 32)
            directory.mkdir()
            (directory / "manifest.json").write_text(
                json.dumps({"kind": "tpcdi-academic-results-v1"}), encoding="utf-8")
            (directory / "sf3.json").write_text("{}", encoding="utf-8")
            (directory / "my-notes.txt").write_text("keep", encoding="utf-8")
            with patch.object(clear_results, "RESULTS", root):
                self.assertEqual(clear_results.main(["--all", "--yes"]), 1)
            self.assertTrue((directory / "sf3.json").exists())


if __name__ == "__main__":
    unittest.main()
