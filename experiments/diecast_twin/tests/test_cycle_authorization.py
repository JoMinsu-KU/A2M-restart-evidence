"""A virtual production shot must use measurements from the reviewed acquisition."""
import json
from pathlib import Path
import tempfile
import unittest

from process.cycle import authorize


EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"


class TestCycleAuthorization(unittest.TestCase):
    def test_recorded_acquisitions_and_operator_confirmation(self):
        for case in ("normal", "missing", "stale", "partial_blockage"):
            with self.subTest(case=case):
                self.assertIsNone(authorize(EVIDENCE / case, False))
                permission = authorize(EVIDENCE / case, True)
                if case == "normal":
                    self.assertTrue(permission["ids"])
                    self.assertAlmostEqual(permission["flow_lpm"], 2.0)
                else:
                    self.assertIsNone(permission)

    def test_different_acquisition_cannot_start_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for filename in ("review.json", "isaac-evidence.json"):
                data = json.loads((EVIDENCE / "normal" / filename).read_text(encoding="utf-8"))
                if filename == "isaac-evidence.json":
                    data["evaluated_at"] = "2026-01-01T11:00:00Z"
                (folder / filename).write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "acquisition differ"):
                authorize(folder, True)
