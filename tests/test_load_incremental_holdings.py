import tempfile
import unittest
from pathlib import Path

from scripts.load_incremental_holdings import prepare_holdings


class IncrementalHoldingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "source.txt"
        self.stage = Path(self.temporary.name) / "stage.txt"

    def test_prepares_repeated_current_trades_and_negative_holdings(self):
        self.source.write_text("I|1|1|3|10|-5\nI|2|2|3|0|4\n", encoding="utf-8")
        self.assertEqual(prepare_holdings(self.source, self.stage), 2)
        self.assertEqual(self.stage.read_text(encoding="utf-8"), "1|3|10|-5\n2|3|0|4\n")

    def test_rejects_updates_bad_quantities_and_unordered_dsn(self):
        for content in (
            "U|1|1|3|0|4\n",
            "I|1|1|3|0|1000000\n",
            "I|2|1|3|0|4\nI|1|1|3|0|4\n",
        ):
            with self.subTest(content=content):
                self.source.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    prepare_holdings(self.source, self.stage)


if __name__ == "__main__":
    unittest.main()
