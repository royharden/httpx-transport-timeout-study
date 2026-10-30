"""Contract and negative controls for the MockTransport timeout probe."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path


BUILD = Path(__file__).resolve().parent
LAB = BUILD / "timeout_lab.py"
CONTRACT_NAMES = (
    "client_default",
    "request_fine_tune",
    "request_disabled",
    "extension_kept",
    "bare_request_send",
    "mock_ignores_wall_clock",
    "mounted_mock",
    "phase_connect",
    "phase_read",
    "phase_write",
    "phase_pool",
    "core_read_not_mapped",
    "partial_timeout_rejected",
    "async_client_default",
    "async_phase_read",
)


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LAB), *args],
        cwd=str(BUILD),
        capture_output=True,
        text=True,
        check=False,
    )


class TimeoutLabTests(unittest.TestCase):
    def test_contract_passes(self) -> None:
        completed = _run()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        report = json.loads(completed.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["pin"]["version"], "0.28.1")
        names = [case["name"] for case in report["cases"]]
        self.assertEqual(names, list(CONTRACT_NAMES))
        self.assertTrue(all(case["ok"] for case in report["cases"]))
        self.assertNotIn("next", completed.stdout)
        self.assertNotIn("pagination", completed.stdout.lower())

    def test_swap_read_fails(self) -> None:
        completed = _run("--swap-read")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertFalse(report["ok"])
        by_name = {case["name"]: case for case in report["cases"]}
        self.assertFalse(by_name["phase_read"]["ok"])
        self.assertEqual(by_name["phase_read"]["observed"]["raised"], "ReadTimeout")
        self.assertEqual(by_name["phase_read"]["expected"]["raised"], "ConnectTimeout")
        self.assertTrue(by_name["phase_connect"]["ok"])
        self.assertTrue(by_name["client_default"]["ok"])

    def test_drop_extension_fails(self) -> None:
        completed = _run("--drop-extension")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertFalse(report["ok"])
        by_name = {case["name"]: case for case in report["cases"]}
        self.assertFalse(by_name["client_default"]["ok"])
        self.assertEqual(by_name["client_default"]["expected"]["timeout"], "absent")
        self.assertEqual(
            by_name["client_default"]["observed"]["timeout"],
            {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 5.0},
        )
        self.assertTrue(by_name["phase_read"]["ok"])
        self.assertTrue(by_name["request_disabled"]["ok"])


if __name__ == "__main__":
    unittest.main()
