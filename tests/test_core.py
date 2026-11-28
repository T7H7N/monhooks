import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from monhooks.__main__ import main
from monhooks.engine import Engine
from monhooks.modules import discover, due
from monhooks.process import Outcome, run_child
from monhooks.settings import load_settings
from monhooks.storage import Busy, exclusive, read_json, write_json


class Workspace(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.modules = self.root / "modules"
        self.modules.mkdir()
        self.now = 100

    def manifest(self, name, folder=None, **changes):
        entry = self.modules / (folder or name)
        write_json(entry / "manifest.json", {
            "name": name, "cadence": {"type": "cycle"},
            "execution": {"type": "executable", "argv": [name]}, "timeout_seconds": 2,
            **changes,
        })
        return entry

    def engine(self, runner, **options):
        return Engine(load_settings(self.root), clock=lambda: self.now, runner=runner, **options)

    def test_discover_orders_by_priority_then_name_and_keeps_disabled(self):
        self.manifest("zeta", priority=8)
        self.manifest("beta", priority=2, enabled=False)
        self.manifest("alpha", priority=2)
        modules, errors = discover(self.modules)
        self.assertEqual([m.name for m in modules], ["alpha", "beta", "zeta"])
        self.assertFalse(modules[1].enabled)
        self.assertEqual(errors, {})

    def test_discover_isolates_broken_and_duplicate_manifests(self):
        self.manifest("shared", folder="left")
        self.manifest("shared", folder="right")
        self.manifest("bad", timeout_seconds=True)
        self.manifest("good")
        modules, errors = discover(self.modules)
        self.assertEqual([m.name for m in modules], ["good"])
        self.assertEqual(set(errors), {"left", "right", "bad"})

    def test_missing_inventory_is_a_discovery_error(self):
        self.assertIn(".", discover(self.root / "absent")[1])

    def test_cycle_and_interval_boundaries(self):
        self.assertTrue(due({"type": "cycle"}, 0, 1, 1))
        interval = {"type": "interval", "seconds": 10}
        for previous, now, expected in [(None, 5, True), (10, 19, False),
                                        (10, 20, True), (10, 2, True)]:
            with self.subTest(previous=previous, now=now):
                self.assertEqual(due(interval, 0, previous, now), expected)

    def test_daily_samples_are_deterministic(self):
        def stamp(day, hour, minute):
            return dt.datetime(2025, 1, day, hour, minute, tzinfo=dt.timezone.utc).timestamp()

        def wall(value):
            return dt.datetime.fromtimestamp(value, tz=dt.timezone.utc)

        cadence = {"type": "daily", "at": "08:30"}
        early, slot, late = (stamp(1, 8, 29), stamp(1, 8, 30), stamp(1, 10, 0))
        self.assertFalse(due(cadence, early, None, early, wall))
        self.assertTrue(due(cadence, early, None, slot, wall))
        self.assertTrue(due(cadence, early, None, late, wall))
        self.assertFalse(due(cadence, early, slot, late, wall))
        self.assertFalse(due(cadence, late, None, late, wall))
        self.assertTrue(due(cadence, late, None, stamp(2, 8, 30), wall))

    def test_failure_timeout_and_bad_manifest_do_not_stop_other_modules(self):
        self.manifest("broken", cadence={"type": "invalid"})
        self.manifest("error")
        self.manifest("slow")
        self.manifest("zeta")
        runner = Mock(side_effect=[Outcome(7), Outcome(None, "over limit", True), Outcome(0)])
        report = self.engine(runner).serve()
        self.assertEqual([row["kind"] for row in report["runs"]], ["failure", "timeout", "complete"])
        self.assertEqual(set(report["discovery_errors"]), {"broken"})
        self.assertEqual(runner.call_count, 3)
        rows = read_json(self.root / "state" / "runs.json")["modules"]
        self.assertNotIn("last_success", rows["slow"])
        self.assertEqual(rows["zeta"]["last_success"], 100)

    def test_later_failure_preserves_prior_success(self):
        self.manifest("sample")
        engine = self.engine(Mock(side_effect=[Outcome(0), Outcome(9)]))
        engine.serve()
        self.now = 140
        engine.serve()
        row = read_json(self.root / "state" / "runs.json")["modules"]["sample"]
        self.assertEqual((row["last_success"], row["last_start"], row["last_finish"]), (100, 140, 140))

    def test_interval_persists_across_runs_and_disabled_is_skipped(self):
        self.manifest("off", enabled=False)
        self.manifest("sample", cadence={"type": "interval", "seconds": 4})
        runner = Mock(return_value=Outcome(0))
        self.engine(runner).serve()
        self.now = 103
        self.engine(runner).serve()
        self.now = 104
        self.engine(runner).serve()
        self.assertEqual([call.args[0] for call in runner.call_args_list], [["sample"], ["sample"]])

    def test_function_receives_context_and_publishes_warning(self):
        path = self.manifest("sample", execution={"type": "function", "file": "code.py"})
        (path / "code.py").touch()
        write_json(self.root / "monhooks.json", {"notifier": {"type": "file", "path": "messages.jsonl"}})

        def runner(argv, folder, seconds, output):
            self.assertEqual(Path(folder).resolve(), path.resolve())
            request = read_json(Path(argv[-2]))
            self.assertEqual(request["name"], "sample")
            self.assertEqual(request["started_at"], 100)
            write_json(Path(argv[-1]), {"kind": "warning", "message": "under threshold", "key": "space"})
            return Outcome(0)

        self.assertEqual(self.engine(runner).serve()["runs"][0]["kind"], "warning")
        message = read_json(self.root / "messages.jsonl")
        self.assertEqual((message["kind"], message["key"]), ("warning", "space"))

    def test_bad_function_reply_cannot_stop_later_module(self):
        path = self.manifest("bad-reply", execution={"type": "function", "file": "code.py"})
        (path / "code.py").touch()
        self.manifest("zeta")

        def runner(argv, folder, seconds, output):
            if folder == path:
                write_json(Path(argv[-1]), [])
            return Outcome(0)

        rows = self.engine(runner).serve()["runs"]
        self.assertEqual([row["kind"] for row in rows], ["failure", "complete"])

    def test_daemon_repeats_despite_module_failures(self):
        self.manifest("failing")
        runner = Mock(return_value=Outcome(4))
        sleeper = Mock(side_effect=[None, KeyboardInterrupt])
        with self.assertRaises(KeyboardInterrupt):
            self.engine(runner, sleeper=sleeper).serve(repeat=True)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual([call.args for call in sleeper.call_args_list], [(5,), (5,)])

    def test_runner_lock_excludes_overlap_and_is_reusable(self):
        lock = self.root / "state" / "runner.lock"
        with exclusive(lock):
            with self.assertRaises(Busy):
                self.engine(Mock()).serve()
        self.assertEqual(self.engine(Mock()).serve()["runs"], [])

    def test_windows_atomic_replace_retries_a_transient_reader(self):
        target = self.root / "record.json"
        replace = os.replace

        with patch("monhooks.storage.os.name", "nt"), patch("monhooks.storage.time.sleep") as pause:
            def replace_after_denial(source, destination):
                if not pause.called:
                    raise PermissionError("reader still holds the record")
                replace(source, destination)

            with patch("monhooks.storage.os.replace", side_effect=replace_after_denial) as attempt:
                write_json(target, {"record": 1})
                self.assertEqual(attempt.call_count, 2)
                pause.assert_called_once_with(0.01)
        self.assertEqual(read_json(target), {"record": 1})
        self.assertEqual(set(self.root.iterdir()), {self.modules, target})

    def test_cli_output_for_list_and_status(self):
        self.manifest("sample")
        for command, field in [(["modules", "list"], "modules"), (["status"], "heartbeat")]:
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                self.assertEqual(main(["--root", str(self.root)] + command), 0)
            self.assertIn(field, json.loads(stream.getvalue()))

    def test_cli_rejects_missing_and_unknown_arguments(self):
        for argv in ([], ["unknown"], ["ledger"], ["modules", "other"], ["run-once", "--extra"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as found:
                    main(argv)
                self.assertEqual(found.exception.code, 2)


class ProcessCases(unittest.TestCase):
    def test_launcher_timeout_uses_cleanup_and_preserves_timeout_outcome(self):
        child = Mock()
        child.wait.side_effect = [subprocess.TimeoutExpired("sample", 1), 0]
        child.poll.return_value = None
        start = Mock(return_value=child)
        with patch("monhooks.process._stop", return_value="cleanup detail") as stop:
            result = run_child(["sample"], Path("."), 1, subprocess.DEVNULL, popen=start)
        stop.assert_called_once_with(child)
        self.assertTrue(result.expired)
        self.assertIn("cleanup detail", result.detail)
        self.assertEqual(start.call_args.kwargs["start_new_session"], os.name != "nt")

    def test_launch_error_returns_failure(self):
        start = Mock(side_effect=FileNotFoundError("program vanished"))
        result = run_child(["sample"], Path("."), 1, subprocess.DEVNULL, popen=start)
        self.assertIsNone(result.code)
        self.assertIn("program vanished", result.detail)

    def test_interrupt_reclaims_child(self):
        child = Mock()
        child.wait.side_effect = KeyboardInterrupt
        with patch("monhooks.process._cleanup") as cleanup:
            with self.assertRaises(KeyboardInterrupt):
                run_child(["sample"], Path("."), 1, subprocess.DEVNULL, popen=Mock(return_value=child))
        cleanup.assert_called_once_with(child)
