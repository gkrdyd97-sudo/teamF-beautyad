import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.c_rehearsal import CASES, run_case, run_suite, save_report


class RehearsalTest(unittest.TestCase):
    def test_all_cases_pass_and_never_claim_real_evidence(self):
        with patch.dict(os.environ, {"LOCAL_TRIGGER_TOKEN": "never-print-this-secret",
                                     "WORKFLOW_BACKEND": "not-used",
                                     "WORKFLOW_DB_PATH": "/do-not-open-this-database"}):
            report = run_suite()
        self.assertEqual(report["total"], 10)
        self.assertEqual(report["passed"], 10, [(r["id"], r.get("error_type")) for r in report["results"]])
        self.assertEqual(report["actual_external_calls"], 0)
        self.assertFalse(report["real_api_verified"])
        self.assertNotIn("never-print-this-secret", json.dumps(report))
        self.assertEqual({r["id"] for r in report["results"]}, {c[0] for c in CASES})
        self.assertTrue(all(not r["real_api_verified"] for r in report["results"]))

    def test_failed_case_stays_failed(self):
        result = run_case(("T2", "wrong expectation", "none", "SUCCEEDED"))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertFalse(result["real_api_verified"])

    def test_new_reports_only_and_mock_marking(self):
        report = dict(results=[dict(id="T1", expected_status="SUCCEEDED", actual_status="SUCCEEDED", verdict="PASS")])
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "run"
            save_report(report, directory)
            before = (directory / "results.json").read_text(encoding="utf-8")
            self.assertIn("미검증", (directory / "summary.md").read_text(encoding="utf-8"))
            with self.assertRaises(FileExistsError):
                save_report(report, directory)
            self.assertEqual((directory / "results.json").read_text(encoding="utf-8"), before)
