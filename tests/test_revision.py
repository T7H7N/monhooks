import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from monhooks.engine import Engine, status
from monhooks.inventory import InventoryAdapter
from monhooks.ledger import check
from monhooks.modules import MANIFEST_FIELDS, discover
from monhooks.notify import Notifier
from monhooks.process import Outcome
from monhooks.schedulers import Inventory
from monhooks.settings import load_settings
from monhooks.storage import read_json, write_json


class RevisionCases(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        (self.root / "modules").mkdir()
        self.now = 100
        self.configure()

    def configure(self, **changes):
        write_json(self.root / "monhooks.json", {
            "notifier": {"type": "file", "path": "messages.jsonl"},
            **changes,
        })

    def manifest(self, name, **changes):
        path = self.root / "modules" / name / "manifest.json"
        write_json(path, {"name": name, "cadence": {"type": "cycle"},
                          "execution": {"type": "script", "argv": [name]},
                          "timeout_seconds": 1, **changes})
        return path

    def cycle(self, runner):
        return Engine(load_settings(self.root), clock=lambda: self.now, runner=runner).serve()

    def snapshot(self):
        return status(load_settings(self.root), clock=lambda: self.now)

    def feed(self, path="messages.jsonl"):
        target = self.root / path
        return [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()] if target.exists() else []

    def ledger(self, rows, exclusions=()):
        write_json(self.root / "ledger.json", {"routines": rows, "exclusions": list(exclusions)})

    def compare(self, **options):
        return check(load_settings(self.root), clock=lambda: self.now, **options)

    def routine(self, name, kind="module", ref=None):
        return {"name": name, "kind": kind, "ref": name if ref is None else ref,
                "owner": "operator", "purpose": "Verify success evidence.",
                "expected_seconds": 10, "evidence": {"type": "file", "path": "signal"}}

    def test_readme_manifest_schema_matches_parser(self):
        readme = Path(__file__).resolve().parents[1] / "README.md"
        documented = {}
        for line in readme.read_text(encoding="utf-8").splitlines():
            cells = line.split("|")
            if len(cells) == 5 and cells[1].strip().strip("`") in MANIFEST_FIELDS:
                documented[cells[1].strip().strip("`")] = {
                    value.strip().strip("`") for value in cells[2].strip().split(",")
                }
        self.assertEqual(documented, MANIFEST_FIELDS)
        manifest = self.manifest("contract", cadence={"type": "daily", "at": "08:30"},
                                 execution={"type": "function", "file": "job.py", "callable": "check"},
                                 priority=7, enabled=False, notify_failure=False, health_max_age=42)
        manifest.with_name("job.py").touch()
        self.manifest("bad", execution={"type": "script", "argv": ["ignored"], "path": "extra"})
        modules, errors = discover(self.root / "modules")
        module, = modules
        self.assertEqual((module.name, module.cadence, module.mode, module.entry, module.callable_name),
                         ("contract", {"type": "daily", "at": "08:30"}, "function",
                          manifest.with_name("job.py").resolve(), "check"))
        self.assertEqual((module.timeout, module.priority, module.enabled,
                          module.notify_failure, module.health_max_age), (1, 7, False, False, 42))
        self.assertIn("unknown execution.script field", errors["bad"])

    def test_mirror_uses_mtime_and_never_launches(self):
        path = self.manifest("external")
        write_json(path, {"name": "external", "execution": {"type": "file_mirror", "path": "stamp"},
                          "health_max_age": 5})
        marker = path.with_name("stamp")
        marker.touch()
        os.utime(marker, (95, 95))
        runner = Mock()
        self.assertEqual(self.cycle(runner)["runs"][0]["kind"], "complete")
        self.assertEqual(self.snapshot()["modules"]["external"]["last_success"], 95)
        self.now = 101
        self.assertEqual(self.snapshot()["modules"]["external"]["health"], "stale")
        self.assertEqual(self.cycle(runner)["runs"][0]["kind"], "stale")
        self.assertIn("stale", self.feed()[0]["message"])
        marker.unlink()
        self.assertEqual(self.snapshot()["modules"]["external"]["health_detail"], "mirror file is missing")
        marker.touch()
        os.utime(marker, (101, 101))
        self.assertEqual(self.snapshot()["modules"]["external"]["health"], "healthy")
        runner.assert_not_called()

    def test_launched_health_uses_last_success_between_attempts(self):
        self.manifest("daily-work", health_max_age=5, cadence={"type": "interval", "seconds": 60})
        runner = Mock(return_value=Outcome(0))
        self.cycle(runner)
        self.now = 106
        self.assertEqual(self.snapshot()["modules"]["daily-work"]["health"], "stale")
        self.assertEqual(self.cycle(runner)["runs"], [])
        self.assertEqual(self.feed()[0]["key"], "stale")
        self.assertEqual(runner.call_count, 1)

    def test_daemon_rereads_enable_flag(self):
        path = self.manifest("reload")
        runner = Mock(return_value=Outcome(0))

        def next_cycle(_):
            data = read_json(path)
            data["enabled"] = not data.get("enabled", True)
            write_json(path, data)
            if pauses.call_count == 3:
                raise KeyboardInterrupt

        pauses = Mock(side_effect=next_cycle)
        with self.assertRaises(KeyboardInterrupt):
            Engine(load_settings(self.root), clock=lambda: self.now, runner=runner, sleeper=pauses).serve(True)
        self.assertEqual(runner.call_count, 2)

    def test_marker_must_advance_and_output_must_be_from_this_run(self):
        path = self.manifest("marker", execution={
            "type": "script", "argv": ["marker"], "success": {"type": "marker", "path": "success"}})
        self.manifest("output", execution={
            "type": "executable", "argv": ["output"], "success": {"type": "output", "contains": "READY"}})
        marker = path.with_name("success")
        marker.touch()
        os.utime(marker, (1, 1))

        def runner(argv, folder, seconds, output):
            if self.now == 101:
                if argv == ["marker"]:
                    os.utime(marker, (2, 2))
                else:
                    output.write(b"x" * (64 * 1024 - 2) + b"READY")
            return Outcome(0)

        for now, expected in [(100, "failure"), (101, "complete"), (102, "failure")]:
            self.now = now
            result = self.cycle(runner)["runs"]
            self.assertEqual([(event["kind"], event["exit_code"]) for event in result], [(expected, 0)] * 2)
        self.assertEqual(self.snapshot()["modules"]["output"]["last_success"], 101)

    def test_core_and_child_logs_rotate_and_keep_the_requested_copies(self):
        self.configure(logging={"max_bytes": 256, "backups": 2})
        self.manifest("chatty")

        def runner(argv, folder, seconds, output):
            output.write(b"x" * 1024)
            return Outcome(0)

        for _ in range(7):
            self.cycle(runner)
        logs = self.root / "logs"
        for base in ("chatty.log", "events.jsonl"):
            paths = list(logs.glob(base + "*"))
            self.assertEqual({path.name for path in paths}, {base, base + ".1", base + ".2"})
            self.assertTrue(all(0 < path.stat().st_size <= 256 for path in paths))

    def test_exhausted_state_write_is_logged_once_and_the_daemon_keeps_running(self):
        self.manifest("continues")
        replace = os.replace
        allow_write = False

        def contended(source, destination):
            if destination.name == "runs.json" and not allow_write:
                raise PermissionError("file is busy")
            return replace(source, destination)

        def next_cycle(_):
            nonlocal allow_write
            if allow_write:
                raise KeyboardInterrupt
            allow_write = True

        runner = Mock(return_value=Outcome(0))
        with patch("monhooks.storage.os.replace", side_effect=contended), patch("monhooks.storage.time.sleep") as retry:
            with self.assertRaises(KeyboardInterrupt):
                Engine(load_settings(self.root), clock=lambda: self.now, runner=runner,
                       sleeper=next_cycle).serve(True)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual([call.args[0] for call in retry.call_args_list[:3]], [0.01, 0.03, 0.06])
        events = self.feed("logs/events.jsonl")
        self.assertEqual([event["file"] for event in events if event["kind"] == "state_write_error"],
                         ["runs.json"])
        self.assertEqual(self.snapshot()["modules"]["continues"]["kind"], "complete")

    def test_disappearance_alert_after_grace_for_deleted_and_broken_manifests(self):
        deleted = self.manifest("deleted")
        broken = self.manifest("broken")
        runner = Mock(return_value=Outcome(0))
        self.cycle(runner)
        state = self.root / "state" / "runs.json"
        old = read_json(state)
        for row in old["modules"].values():
            del row["was_enabled"]
        write_json(state, old)
        shutil.rmtree(deleted.parent)
        broken.write_text("{", encoding="utf-8")
        self.cycle(runner)
        self.assertEqual(self.feed(), [])
        self.cycle(runner)
        self.assertEqual({(event["module"], event["key"]) for event in self.feed()},
                         {("deleted", "missing"), ("broken", "missing")})
        self.cycle(runner)
        self.assertEqual(len(self.feed()), 2)

    def test_multiple_timeouts_have_one_notice_and_separate_run_records(self):
        for name in ("alpha", "beta", "quiet"):
            self.manifest(name, notify_failure=name != "quiet")
        outcome = Outcome(None, "expired", True)
        self.assertEqual(len(self.cycle(Mock(return_value=outcome))["runs"]), 3)
        notice, = self.feed()
        self.assertIn("host saturated?", notice["message"])
        self.assertEqual(notice["modules"], ["alpha", "beta"])

    def test_isolation_fallback_is_in_status_and_logged_once(self):
        self.manifest("alpha")
        self.manifest("beta")
        self.cycle(Mock(return_value=Outcome(0, isolation="none", isolation_error="denied")))
        self.assertEqual(self.snapshot()["isolation"], {"mode": "none", "detail": "denied"})
        self.assertEqual(sum(event["kind"] == "isolation_error" for event in self.feed("logs/events.jsonl")), 1)

    def test_burst_flushes_in_quiet_later_cycle_and_counts_only_distinct_warnings(self):
        self.configure(notifier={"type": "file", "path": "messages.jsonl",
                                 "burst_limit": 1, "burst_window_seconds": 10})
        modules = [self.manifest(name) for name in ("alpha", "beta", "gamma")]
        runner = Mock(return_value=Outcome(3))
        self.cycle(runner)
        self.now = 101
        self.cycle(runner)
        self.assertEqual(len(self.feed()), 1)
        for path in modules:
            write_json(path, {**read_json(path), "enabled": False})
        self.now = 110
        self.cycle(runner)
        self.assertEqual([(event["key"], event.get("suppressed")) for event in self.feed()],
                         [("execution", None), ("burst-summary", 2)])
        self.now = 120
        self.cycle(runner)
        self.assertEqual(len(self.feed()), 2)

    def test_failed_burst_summary_retains_its_count_for_retry(self):
        runner = Mock(side_effect=[Outcome(0), Outcome(1), Outcome(0)])
        burst = {}
        notifier = Notifier({"type": "command", "argv": ["notice"], "burst_limit": 1,
                             "burst_window_seconds": 10}, self.root, {}, runner, burst)
        for key in ("a", "b"):
            notifier.deliver({"at": 100, "module": "sample", "kind": "warning", "key": key})
        with self.assertRaises(OSError):
            notifier.flush(110)
        self.assertEqual(burst["suppressed"], 1)
        notifier.flush(111)
        self.assertEqual(burst, {})
        self.assertEqual(json.loads(runner.call_args.args[0][-1])["suppressed"], 1)

    def test_json_inventory_compares_all_three_fields_and_reports_invalid_data(self):
        self.configure(inventory_adapters={"commands": {
            "type": "json_hooks", "path": "commands.json", "list_path": ["automation"],
            "fields": {"event": "when", "condition": "filter", "target": "cmd"},
        }})
        path = self.root / "commands.json"
        write_json(path, {"automation": [{"when": "saved", "filter": "images", "cmd": "index"}]})
        marker = self.root / "signal"
        marker.touch()
        os.utime(marker, (95, 95))
        for condition, expected in [("images", ["healthy"]), ("audio", ["missing", "unregistered"])]:
            self.ledger([self.routine("asset indexing", "commands", ["saved", condition, "index"])])
            result = self.compare()
            self.assertEqual([row["status"] for row in result["routines"]], expected)
        write_json(path, {"automation": [{"when": "saved", "cmd": "index"}]})
        result = self.compare()
        self.assertEqual(result["routines"][0]["status"], "unknown")
        self.assertIn("commands", result["inventory_errors"])

    def test_custom_inventory_adapter_and_reasoned_exclusion(self):
        self.configure(inventory_adapters={"agents": {"type": "custom"}})
        self.ledger([], [{"kind": "agents", "pattern": "transient-*", "reason": "Generated names"}])
        adapter = InventoryAdapter(lambda root, config: Inventory({"transient-1": "generated"}), str)
        finding, = self.compare(adapters={"custom": adapter})["routines"]
        self.assertEqual((finding["status"], finding["detail"]), ("excluded", "Generated names"))
        self.ledger([], [{"kind": "agents", "pattern": "*"}])
        with self.assertRaisesRegex(ValueError, "exclusion reason"):
            self.compare(adapters={"custom": adapter})

    def test_boot_and_logon_grace_and_unknown_boot_only_change_overdue(self):
        self.manifest("delayed")
        self.ledger([self.routine("delayed"), self.routine("missing")])
        for boot, login, expected, detail in [
            (899, None, "pending", "boot grace"),
            (900, 899, "pending", "logon grace"),
            (900, 900, "overdue", "no timely"),
            (None, 10, "unknown", "boot time"),
        ]:
            with self.subTest(boot=boot, login=login):
                rows = self.compare(boot_age=lambda: boot, login_age=lambda: login)["routines"]
                self.assertEqual([row["status"] for row in rows], [expected, "missing"])
                self.assertIn(detail, rows[0]["detail"])


if __name__ == "__main__":
    unittest.main()
