import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import tempfile

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
gate = load("gate", "scripts/lib/kernel_gate.py")
monitor = load("monitor", "monitor/pbs_monitor.py")

class KernelTests(unittest.TestCase):
    def test_patterns(self):
        self.assertIsNone(gate.PATTERN.search("mpt2sas_cm0: CurrentHostPageSize is 0: Setting default host page size to 4k"))
        for message in ("mpt2sas_cm0: fault_state(0x1234)", "mpt3sas: controller faulted",
                        "mpt2sas: timeout", "mpt2sas: failed", "mpt2sas: abort",
                        "Buffer I/O error", "EXT4-fs warning", "scsi: offline",
                        "medium error", "uncorrected error"):
            with self.subTest(message=message):
                self.assertIsNotNone(gate.PATTERN.search(message))
    def test_cross_boot_and_distinct_events(self):
        rows = [{"MESSAGE": "mpt2sas: controller fault", "__CURSOR": c,
                 "_BOOT_ID": c, "__REALTIME_TIMESTAMP": "1000000"} for c in ("a", "b")]
        def run(cmd, **kwargs):
            self.assertNotIn("-k", cmd)
            self.assertIn("_TRANSPORT=kernel", cmd)
            self.assertTrue(kwargs["check"])
            return subprocess.CompletedProcess(cmd, 0, "\n".join(map(json.dumps, rows)), "")
        self.assertEqual(len(gate.scan(1, run)), 2)
    def test_journal_failure(self):
        def run(cmd, **kwargs):
            raise subprocess.CalledProcessError(1, cmd)
        with self.assertRaises(subprocess.CalledProcessError):
            gate.scan(1, run)

    def test_exact_acknowledgement_and_new_event(self):
        first = {"id": "a", "boot": "boot1", "timestamp_us": "10", "message": "I/O error"}
        second = {**first, "id": "b", "boot": "boot2"}
        with tempfile.TemporaryDirectory() as d, patch.object(gate.os, "geteuid", return_value=0), patch.object(gate.time, "time", return_value=200000):
            state = Path(d)
            marker = state / "last-success.json"
            original = '{"completed_epoch":100000}'
            marker.write_text(original)
            def invoke(*args):
                with patch.object(gate.sys, "argv", ["gate", "--state-dir", d, *args]):
                    return gate.main()
            with patch.object(gate, "scan", return_value={"a": first}):
                self.assertEqual(invoke("check"), 1)
                self.assertEqual(invoke("ack", "--id", "a", "--reason", "resolved"), 0)
                self.assertEqual(invoke("check"), 0)
            with patch.object(gate, "scan", return_value={"a": first, "b": second}):
                self.assertEqual(invoke("check"), 1)
            self.assertEqual(marker.read_text(), original)
            audit = json.loads((state / "kernel-acknowledgements.json").read_text())
            self.assertEqual(audit["a"]["reason"], "resolved")
            self.assertNotIn("b", audit)

class MonitorTests(unittest.TestCase):
    def test_transitions(self):
        state = {}
        now = 200000
        self.assertEqual(monitor.evaluate(state, True, now, now, {}), ("up", "fresh"))
        self.assertEqual(monitor.evaluate(state, False, None, now+1, {}), ("pending", "fresh"))
        self.assertEqual(monitor.evaluate(state, False, None, now+301, {}), ("down", "fresh"))
        self.assertEqual(monitor.evaluate(state, False, None, now+26*3600, {}), ("down", "warning"))
        self.assertEqual(monitor.evaluate(state, False, None, now+36*3600, {}), ("down", "critical"))
        self.assertEqual(monitor.evaluate(state, True, now+36*3600, now+36*3600, {}), ("up", "fresh"))
    def test_missing_marker(self):
        self.assertEqual(monitor.evaluate({}, True, None, 200000, {}), ("up", "critical"))
        self.assertEqual(monitor.evaluate({}, False, None, 200000, {}), ("pending", "unknown"))

if __name__ == "__main__":
    unittest.main()
