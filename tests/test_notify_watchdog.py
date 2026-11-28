import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from monhooks.notify import Notifier
from monhooks.process import Outcome
from monhooks.storage import write_json
from watchdog import Watchdog


class NotificationCases(unittest.TestCase):
    def event(self, at=10, key="space", kind="warning"):
        return {"module": "sample", "kind": kind, "key": key, "at": at, "message": "sample"}

    def test_file_adapter_persists_events_and_cooldown_counts_by_key_and_kind(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = {"type": "file", "path": "messages.jsonl", "cooldown_minutes": 1}
            seen = {}
            self.assertTrue(Notifier(config, root, seen).deliver(self.event()))
            notifier = Notifier(config, root, seen)
            self.assertFalse(notifier.deliver(self.event(at=69)))
            self.assertTrue(notifier.deliver(self.event(at=69, key="other")))
            self.assertTrue(notifier.deliver(self.event(at=69, kind="decision")))
            self.assertTrue(notifier.deliver(self.event(at=70)))
            feed = (root / "messages.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(line)["at"] for line in feed], [10, 69, 69, 70])

    def test_command_adapter_supplies_one_json_argument_and_retries_after_failure(self):
        runner = Mock(side_effect=[Outcome(3), Outcome(0)])
        state = {}
        notifier = Notifier({"type": "command", "argv": ["send", "channel"], "timeout_seconds": 2},
                            Path("."), state, runner)
        with self.assertRaises(OSError):
            notifier.deliver(self.event())
        self.assertEqual(state, {})
        self.assertTrue(notifier.deliver(self.event()))
        argv, _, seconds, _ = runner.call_args.args
        self.assertEqual(argv[:2], ["send", "channel"])
        self.assertEqual(json.loads(argv[2]), self.event())
        self.assertEqual(seconds, 2)

    def test_noop_records_cooldown_without_launch(self):
        runner = Mock()
        notifier = Notifier({"type": "noop"}, Path("."), {}, runner)
        self.assertTrue(notifier.deliver(self.event()))
        self.assertFalse(notifier.deliver(self.event(at=11)))
        runner.assert_not_called()


class Child:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def kill(self):
        self.code = -9

    def terminate(self):
        self.code = -15

    def wait(self, timeout):
        return self.code


class WatchdogCases(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.heartbeat = Path(work.name) / "heartbeat.json"
        self.now = 100
        self.children = []
        self.messages = []
        self.watchdog = Watchdog(self.heartbeat, self.spawn, self.messages.append,
                                 stale=10, grace=5, delay=3,
                                 clock=lambda: self.now, wall=lambda: self.now)

    def spawn(self, instance):
        child = Child()
        self.children.append((instance, child))
        return child

    def advance(self, now):
        self.now = now
        self.watchdog.step()

    def heartbeat_from(self, instance, at, busy_until):
        write_json(self.heartbeat, {"instance": instance, "at": at, "busy_until": busy_until})

    def test_fresh_heartbeat_respects_start_grace_and_busy_allowance(self):
        self.advance(100)
        self.advance(104)
        instance, child = self.children[0]
        self.heartbeat_from(instance, 100, 120)
        self.advance(130)
        self.assertIsNone(child.poll())
        self.advance(131)
        self.assertIn(child.poll(), (-9, -15))
        self.advance(134)
        self.assertEqual(len(self.children), 2)

    def test_foreign_heartbeat_cannot_mask_a_dead_or_hung_child(self):
        self.heartbeat_from("old-instance", 103, 103)
        self.advance(100)
        self.advance(105)
        self.assertIsNotNone(self.children[0][1].poll())
        self.advance(108)
        self.assertNotEqual(self.children[0][0], self.children[1][0])

    def test_transient_unreadable_heartbeat_uses_its_existing_deadline(self):
        self.advance(100)
        instance, child = self.children[0]
        self.heartbeat_from(instance, 105, 105)
        self.advance(105)
        self.heartbeat.unlink()
        self.advance(115)
        self.assertIsNone(child.poll())
        self.advance(116)
        self.assertIsNotNone(child.poll())

    def test_exit_is_seen_even_with_recent_heartbeat(self):
        self.advance(100)
        instance, child = self.children[0]
        self.heartbeat_from(instance, 100, 100)
        child.code = 8
        self.advance(101)
        self.advance(103)
        self.assertEqual(len(self.children), 1)
        self.advance(104)
        self.assertEqual(len(self.children), 2)
        self.assertIn("core exited with code 8", self.messages)

    def test_spawn_failure_obeys_restart_delay(self):
        self.watchdog.spawn = Mock(side_effect=[OSError("unavailable"), Child()])
        self.advance(100)
        self.advance(102)
        self.assertEqual(self.watchdog.spawn.call_count, 1)
        self.advance(103)
        self.assertEqual(self.watchdog.spawn.call_count, 2)

    def test_failed_stop_keeps_ownership_and_does_not_spawn_another_core(self):
        self.advance(100)
        _, child = self.children[0]
        if os.name == "nt":
            child.kill = Mock(side_effect=PermissionError("denied"))
        else:
            child.terminate = Mock(side_effect=PermissionError("denied"))
        self.advance(105)
        self.advance(140)
        self.assertIs(self.watchdog.child, child)
        self.assertEqual(len(self.children), 1)
        self.assertTrue(any("could not stop" in message for message in self.messages))

    def test_close_stops_the_child_it_started(self):
        self.advance(100)
        self.assertTrue(self.watchdog.close())
        self.assertIsNotNone(self.children[0][1].poll())
        self.assertTrue(self.watchdog.close())
