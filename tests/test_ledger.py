import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from monhooks.ledger import check
from monhooks.schedulers import Inventory, scheduler_inventory
from monhooks.settings import load_settings
from monhooks.storage import write_json


class LedgerCases(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "modules").mkdir()

    def manifest(self, name, enabled=True):
        write_json(self.root / "modules" / name / "manifest.json", {
            "name": name, "enabled": enabled, "cadence": {"type": "cycle"},
            "execution": {"type": "script", "argv": ["example"]}, "timeout_seconds": 3,
        })

    def row(self, name, **overrides):
        return {"name": name, "owner": "operator", "purpose": "Exercise this case.",
                "kind": "module", "expected_seconds": 10, "evidence": {"type": "module_success"},
                **overrides}

    def stamp(self, name, at):
        path = self.root / name
        path.touch()
        os.utime(path, (at, at))

    def check(self, rows, config=None, inventory=None):
        write_json(self.root / "ledger.json", {"routines": rows})
        if config is not None:
            write_json(self.root / "monhooks.json", config)
        options = {} if inventory is None else {"query": Mock(return_value=inventory)}
        result = check(load_settings(self.root), clock=lambda: 100,
                       boot_age=lambda: 3600, login_age=lambda: 3600, **options)
        return {row["name"]: row for row in result["routines"]}, result["inventory_errors"]

    def test_distinguishes_healthy_overdue_unregistered_and_disabled(self):
        for name in ("fresh", "old", "extra"):
            self.manifest(name)
        write_json(self.root / "state" / "runs.json", {"modules": {
            "fresh": {"last_success": 90}, "old": {"last_success": 89, "last_start": 100},
        }})
        rows, errors = self.check([self.row("fresh"), self.row("old"),
                                   self.row("off", enabled=False, reason="Owner paused it.")])
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {"fresh": "healthy", "old": "overdue", "off": "disabled", "extra": "unregistered"})
        self.assertEqual(rows["off"]["detail"], "Owner paused it.")
        self.assertEqual(errors, {})

    def test_empty_inventory_and_failed_inventory_are_different(self):
        scheduled = self.row("backup", kind="schedule", evidence={"type": "file", "path": "success"})
        config = {"scheduler": {"type": "cron"}}
        known, _ = self.check([scheduled], config, Inventory())
        unknown, errors = self.check([scheduled], config, Inventory(error="access denied"))
        self.assertEqual(known["backup"]["status"], "missing")
        self.assertEqual(unknown["backup"]["status"], "unknown")
        self.assertEqual(errors, {"schedule": "access denied"})

    def test_malformed_manifest_prevents_absence_claim(self):
        broken = self.root / "modules" / "sample"
        broken.mkdir()
        (broken / "manifest.json").write_text("{", encoding="utf-8")
        rows, errors = self.check([self.row("sample")])
        self.assertEqual(rows["sample"]["status"], "unknown")
        self.assertIn("module", errors)

    def test_missing_module_and_disabled_module_are_reported(self):
        self.manifest("off", enabled=False)
        rows, _ = self.check([self.row("absent"), self.row("off")])
        self.assertEqual([rows[name]["status"] for name in ("absent", "off")], ["missing", "inactive"])

    def test_activation_grace_and_future_evidence(self):
        self.manifest("starting")
        self.manifest("future")
        write_json(self.root / "state" / "runs.json", {"modules": {
            "starting": {"last_success": 80}, "future": {"last_success": 101},
        }})
        rows, _ = self.check([self.row("starting", active_since=90, grace_seconds=2), self.row("future")])
        self.assertEqual(rows["starting"]["status"], "pending")
        self.assertEqual(rows["future"]["status"], "unknown")

    def test_service_evidence_and_unregistered_service_marker(self):
        (self.root / "markers").mkdir()
        self.stamp("markers/worker.alive", 92)
        self.stamp("markers/extra.alive", 92)
        row = self.row("worker", kind="service", evidence={"type": "file", "path": "markers/worker.alive"})
        rows, _ = self.check([row], {"service_inventory": "markers"})
        self.assertEqual(rows["worker"]["status"], "healthy")
        self.assertEqual(rows["extra"]["status"], "unregistered")

    def test_windows_reference_outside_folder_is_unknown(self):
        row = self.row("other", kind="schedule", ref="\\Other\\Task",
                       evidence={"type": "file", "path": "success"})
        rows, _ = self.check([row], {"scheduler": {"type": "windows", "folder": "\\Automation"}}, Inventory())
        self.assertEqual(rows["other"]["status"], "unknown")

    def test_corrupt_evidence_is_unknown(self):
        self.manifest("sample")
        write_json(self.root / "state" / "runs.json", {"modules": []})
        rows, _ = self.check([self.row("sample")])
        self.assertEqual(rows["sample"]["status"], "unknown")

    def test_disabled_reason_is_required(self):
        with self.assertRaisesRegex(ValueError, "disabled reason"):
            self.check([self.row("paused", enabled=False)])


class SchedulerCases(unittest.TestCase):
    def result(self, code=0, out=b"", err=b""):
        return Mock(return_value=subprocess.CompletedProcess([], code, out, err))

    def test_windows_scope_and_csv_quoting(self):
        runner = self.result(out=b'"\\Automation\\Job, phase one","N/A","Ready"\r\n'
                                 b'"\\Other\\Job","N/A","Ready"\r\n')
        source = scheduler_inventory({"type": "windows", "folder": "/AUTOMATION"}, runner)
        self.assertEqual(source.items, {"\\automation\\job, phase one": "\\Automation\\Job, phase one"})
        self.assertEqual(runner.call_args.args[0], ["schtasks", "/Query", "/FO", "CSV", "/NH"])

    def test_windows_unreadable_output_remains_unknown(self):
        source = scheduler_inventory({"type": "windows", "folder": "\\Automation"},
                                     self.result(out=b"unexpected output"))
        self.assertTrue(source.error)

    def test_windows_bulk_failure_uses_scoped_query(self):
        runner = Mock(side_effect=[
            subprocess.CompletedProcess([], 1, b"", b""),
            subprocess.CompletedProcess([], 0, '["\\\\Automation\\\\Hourly"]'.encode(), b""),
        ])
        found = scheduler_inventory({"type": "windows", "folder": "\\Automation"}, runner)
        self.assertEqual(found, Inventory({"\\automation\\hourly": "\\Automation\\Hourly"}))
        self.assertEqual(runner.call_args.args[0][0], "powershell.exe")
        self.assertEqual(runner.call_args.kwargs["env"]["MONHOOKS_TASK_FOLDER"], "\\Automation")

    def test_cron_only_reads_marked_current_user_jobs(self):
        runner = self.result(out=b"# monhooks: nightly\n0 20 * * * run_job\n"
                                 b"* * * * * ignored\n# monhooks: upon-start\n@reboot run_job\n")
        self.assertEqual(set(scheduler_inventory({"type": "cron"}, runner).items), {"nightly", "upon-start"})
        self.assertEqual(runner.call_args.args[0], ["crontab", "-l"])

    def test_cron_empty_is_distinct_from_access_failure(self):
        config = {"type": "cron"}
        empty = scheduler_inventory(config, self.result(1, err=b"no crontab for operator\n"))
        error = scheduler_inventory(config, self.result(1, err=b"access denied\n"))
        self.assertEqual(empty, Inventory())
        self.assertTrue(error.error)

    def test_cron_rejects_dangling_and_duplicate_tags(self):
        for out in (b"# monhooks: sample\n", b"# monhooks: sample\n@reboot x\n# monhooks: sample\n@reboot y"):
            with self.subTest(out=out):
                self.assertTrue(scheduler_inventory({"type": "cron"}, self.result(out=out)).error)

    def test_query_timeout_is_unknown(self):
        runner = Mock(side_effect=subprocess.TimeoutExpired("crontab", 10))
        self.assertTrue(scheduler_inventory({"type": "cron"}, runner).error)
