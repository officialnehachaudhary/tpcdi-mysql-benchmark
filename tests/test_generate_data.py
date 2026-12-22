import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate_data.py"
SPEC = importlib.util.spec_from_file_location("generate_data", SCRIPT)
generate_data = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generate_data)


class ScaleFactorTests(unittest.TestCase):
    def test_default_and_explicit_selection(self):
        self.assertEqual(generate_data.select_scale_factors([]), [3])
        self.assertEqual(generate_data.select_scale_factors(["--sf", "12", "3", "12"]), [12, 3])
        self.assertEqual(generate_data.select_scale_factors(["--all"]), [3, 6, 12, 24])

    def test_invalid_or_conflicting_selection_fails(self):
        for arguments in (["--sf", "2"], ["--sf"], ["--sf", "3", "--all"]):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit):
                generate_data.select_scale_factors(arguments)

    def test_generation_continues_to_next_scale_after_failure(self):
        with patch.object(generate_data, "generate_or_reuse", side_effect=[ValueError("broken"), None]) as generate:
            self.assertEqual(generate_data.main(["--sf", "12", "6"]), 1)
        self.assertEqual([call.args for call in generate.call_args_list], [(12,), (6,)])


class DatasetValidationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.dataset = self.root / "data" / "tpcdi" / "sf3"
        self.dataset.mkdir(parents=True)
        report = "DIGen Version: 1.1.0\nScale Factor: 3\n"
        report += "".join(f"AuditTotalRecordsSummaryWriter - TotalRecords for Batch{i}: 1\n" for i in range(1, 4))
        (self.dataset / "digen_report.txt").write_text(report, encoding="utf-8")
        for name in ("Generator_audit.csv", "Batch1_audit.csv", "Batch2_audit.csv", "Batch3_audit.csv"):
            (self.dataset / name).touch()
        for batch in range(1, 4):
            directory = self.dataset / f"Batch{batch}"
            directory.mkdir()
            (directory / "BatchDate.txt").touch()
            for name in generate_data.HISTORICAL if batch == 1 else generate_data.INCREMENTAL:
                source = directory / name
                source.touch()
                source.with_name(source.stem + "_audit.csv").touch()
        (self.dataset / "Batch1" / "FINWIRE2020Q1").touch()
        (self.dataset / "Batch1" / "FINWIRE2020Q1_audit.csv").touch()

    def test_complete_existing_data_is_reused_without_running_generator(self):
        with patch.object(generate_data, "ROOT", self.root), patch.object(generate_data.subprocess, "Popen") as run:
            generate_data.generate_or_reuse(3)
            run.assert_not_called()

    def test_wrong_report_scale_and_missing_source_are_rejected(self):
        (self.dataset / "Batch2" / "Trade.txt").unlink()
        with self.assertRaisesRegex(ValueError, "scale factor 4"):
            generate_data.validate_dataset(self.dataset, 4)
        with self.assertRaisesRegex(ValueError, "Batch2.*Trade.txt"):
            generate_data.validate_dataset(self.dataset, 3)

    def test_missing_and_orphaned_finwire_audits_are_rejected(self):
        (self.dataset / "Batch1" / "FINWIRE2020Q1_audit.csv").unlink()
        (self.dataset / "Batch1" / "FINWIRE2020Q2_audit.csv").touch()
        with self.assertRaisesRegex(ValueError, "FINWIRE2020Q1_audit.csv"):
            generate_data.validate_dataset(self.dataset, 3)
        with self.assertRaisesRegex(ValueError, "orphaned FINWIRE audit file"):
            generate_data.validate_dataset(self.dataset, 3)

    def test_incomplete_existing_data_never_invokes_generator(self):
        (self.dataset / "digen_report.txt").unlink()
        with patch.object(generate_data, "ROOT", self.root), patch.object(generate_data.subprocess, "Popen") as run:
            with self.assertRaisesRegex(ValueError, "missing digen_report"):
                generate_data.generate_or_reuse(3)
            run.assert_not_called()

    def test_absent_dataset_invokes_compose_with_selected_scale(self):
        with patch.object(generate_data, "ROOT", self.root), \
             patch.object(generate_data.subprocess, "Popen") as run, \
             patch.object(generate_data, "validate_dataset") as validate:
            run.return_value.__enter__.return_value.wait.return_value = 0
            generate_data.generate_or_reuse(4)
            run.assert_called_once_with(
                ["docker", "compose", "--profile", "tools", "run", "--rm",
                 "--name", ANY, "digen", "4"],
                cwd=self.root, stdin=generate_data.subprocess.PIPE,
                stdout=generate_data.subprocess.PIPE, stderr=generate_data.subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
            )
            validate.assert_called_once_with(
                self.root / "data" / "tpcdi" / "sf4", 4, ignore_generation_marker=True)

    def test_failed_generator_is_reported_without_validating_output(self):
        with patch.object(generate_data, "ROOT", self.root), \
             patch.object(generate_data.subprocess, "Popen") as run, \
             patch.object(generate_data, "validate_dataset") as validate:
            run.return_value.__enter__.return_value.wait.return_value = 2
            with self.assertRaises(generate_data.subprocess.CalledProcessError):
                generate_data.generate_or_reuse(4)
            validate.assert_not_called()
            self.assertTrue((self.root / "data" / "tpcdi" / ".sf4_generation_incomplete").exists())

    def test_java_thread_exception_rejects_even_successful_exit(self):
        with patch.object(generate_data, "ROOT", self.root), \
             patch.object(generate_data.subprocess, "Popen") as run, \
             patch.object(generate_data.subprocess, "run") as stop, \
             patch.object(generate_data, "validate_dataset") as validate:
            process = run.return_value.__enter__.return_value
            process.stdout = iter(["Exception in thread \"writer\" java.nio.BufferOverflowException\n"])
            process.wait.return_value = 0
            stop.return_value.returncode = 0
            with self.assertRaisesRegex(RuntimeError, "uncaught thread exception"):
                generate_data.generate_or_reuse(4)
            self.assertEqual(stop.call_args.args[0][:2], ["docker", "stop"])
            validate.assert_not_called()
            self.assertTrue((self.root / "data" / "tpcdi" / ".sf4_generation_incomplete").exists())

    def test_generation_marker_prevents_reuse(self):
        (self.dataset.parent / ".sf3_generation_incomplete").touch()
        with self.assertRaisesRegex(ValueError, "generation failure marker"):
            generate_data.validate_dataset(self.dataset, 3)


if __name__ == "__main__":
    unittest.main()
