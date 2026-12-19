"""Isolated command tests. No real subscriptions, Git fetches or notifications."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import packer
import phone_alerts
import phone_status


class StatusCommands(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.topic = "rp-" + "a" * 32
        self.pair(self.topic)
        self.clock = self.enterContext(patch("time.time", return_value=1800000000))
        self.check = self.enterContext(patch("phone_status.check_now", return_value="כל המערכות תואמות"))
        self.publish = self.enterContext(patch("phone_alerts.publish"))
        self.logs = self.enterContext(patch("builtins.print"))
        self.enterContext(patch("time.sleep"))

    def pair(self, topic, enabled=True):
        (self.out / "phone.json").write_text(json.dumps(dict(topic=topic, enabled=enabled)))

    def event(self, **fields):
        event = dict(event="message", message="סטטוס", topic=self.topic,
                     id="Request001", time=self.clock.return_value)
        return {**event, **fields}

    def test_only_exact_command_on_same_topic_and_fresh_timestamp_can_run(self):
        rejected = [
            dict(event="keepalive"), dict(event="open"), dict(event="message_delete"),
            dict(topic="rp-" + "b"*32), dict(message=""), dict(message=None),
            dict(message="סטטוס עכשיו"), dict(message="/סטטוס"), dict(message="סטטוס\nbuild"),
            dict(message=self.check.return_value), dict(message="ignored", title="סטטוס"),
            dict(id=""), dict(id=None), dict(id="x"*129), dict(time=self.clock.return_value - 91),
            dict(time=self.clock.return_value + 3600), dict(time="1800000000"), dict(time=None),
        ]
        for fields in rejected:
            with self.subTest(fields=fields):
                self.assertFalse(phone_status.handle(self.out, self.topic, self.event(**fields)))
        self.check.assert_not_called()
        self.publish.assert_not_called()
        self.assertTrue(phone_status.handle(self.out, self.topic, self.event(message="  סטטוס\n")))
        self.check.assert_called_once_with()
        self.publish.assert_called_once_with(self.topic, self.check.return_value)

    def test_replay_and_burst_do_not_trigger_extra_fetches(self):
        first = self.event()
        self.assertTrue(phone_status.handle(self.out, self.topic, first))
        self.clock.return_value += 4
        self.assertFalse(phone_status.handle(self.out, self.topic, self.event(id="Request002")))
        self.clock.return_value += 12
        self.assertFalse(phone_status.handle(self.out, self.topic, first))
        self.assertTrue(phone_status.handle(self.out, self.topic, self.event(id="Request003")))
        self.assertFalse(phone_status.handle(self.out, self.topic, first))
        self.assertEqual(self.check.call_count, 2)
        self.assertEqual(self.publish.call_count, 2)

    def test_reconnecting_stream_does_not_repeat_or_answer_its_own_reply(self):
        events = [self.event(event="open"), self.event(), self.event(event="keepalive"),
                  self.event(id="reply", message=self.check.return_value)]
        lines = [b"bad json\n", *(json.dumps(item).encode() + b"\n" for item in events), b""]
        with patch("phone_status.http.client.HTTPSConnection") as connect:
            client = connect.return_value
            stream = client.getresponse.return_value
            stream.status = 200
            for _ in range(2):
                stream.readline.side_effect = lines
                with self.assertRaises(OSError):
                    phone_status.listen(self.out, self.topic)
                self.clock.return_value += 15
            self.assertEqual(client.close.call_count, 2)
        self.check.assert_called_once_with()
        self.publish.assert_called_once_with(self.topic, self.check.return_value)

    def test_disabled_or_replaced_topic_never_starts_a_check(self):
        for topic, enabled in [(self.topic, False), ("rp-" + "b"*32, True)]:
            self.pair(topic, enabled)
            self.assertFalse(phone_status.handle(self.out, self.topic, self.event()))
        self.check.assert_not_called()
        self.publish.assert_not_called()

    def test_rotation_during_check_never_forwards_to_either_topic(self):
        self.check.side_effect = lambda: self.pair("rp-" + "b"*32) or "summary"
        self.assertFalse(phone_status.handle(self.out, self.topic, self.event()))
        self.check.assert_called_once()
        self.publish.assert_not_called()

    def test_failed_delivery_does_not_leak_or_repeat_the_check(self):
        first = self.event()
        self.publish.side_effect = OSError(self.topic)
        self.assertFalse(phone_status.handle(self.out, self.topic, first))
        self.assertTrue(self.publish.called)
        self.assertNotIn(self.topic, str(self.logs.mock_calls))
        self.publish.reset_mock(side_effect=True)
        self.assertFalse(phone_status.handle(self.out, self.topic, first))
        self.publish.assert_not_called()
        self.clock.return_value += 15
        self.assertTrue(phone_status.handle(self.out, self.topic, self.event(id="Request002")))
        self.assertEqual(self.check.call_count, 2)

    def test_disabling_during_check_cancels_pending_reply(self):
        def disconnect():
            phone_alerts.configure(self.out, "disable")
            return "summary"
        self.check.side_effect = disconnect
        self.assertFalse(phone_status.handle(self.out, self.topic, self.event()))
        self.check.assert_called_once()
        self.publish.assert_not_called()


class StatusReports(unittest.TestCase):
    def test_read_only_comparison_fetches_both_snapshots_without_side_effects(self):
        fetch = Mock(side_effect=[("dev", "a"*40), ("release", "b"*40)])
        with tempfile.TemporaryDirectory() as tmp, patch("packer.package_checks.save") as save, \
             patch("packer.package_checks.main_branch", return_value="release"), \
             patch("packer.manifests", side_effect=[{}, {"package.json": {"dependencies": {"x": "1"}}}]):
            repo = Path(tmp) / "ExampleApp"
            report = packer.compare_packages(repo, fetcher=fetch)
            self.assertEqual(fetch.call_count, 2)
            fetch.assert_called_with(repo, "release")
            self.assertEqual(report["status"], "different")
            self.assertEqual(report["changes"][0]["name"], "x")
            save.assert_not_called()
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_summary_uses_dashboard_numbers_and_counts_only(self):
        changes = [dict(name="private", main=before, dev=after) for before, after in [
            (None, "1.2.3"), ("1.2.3", None), ("1.2.3", "4.5.6"), ("1.2.3", "6.7.8")]]
        body = phone_status.summary([
            dict(status="match"), dict(status="different", changes=changes, name="private app"),
            dict(status="unavailable", reason="private error"),
        ])
        self.assertIn("תואמות: 1", body)
        self.assertIn("מערכת 2", body)
        self.assertIn("נוספו 1, הוסרו 1, השתנו 2", body)
        self.assertIn("לא ניתן לבדוק: 3", body)
        for private in ("private", "1.2.3", "4.5.6", "6.7.8"):
            self.assertNotIn(private, body)

    def test_missing_and_failed_checkouts_prevent_all_clear(self):
        def compare(repo, **kwargs):
            if repo.name == "broken":
                raise RuntimeError("private error")
            return {"status": "match"}
        with patch("phone_menu.SYSTEMS", ["broken", "healthy", "missing"]), \
             patch("packer.applications", return_value=[Path("healthy"), Path("broken")]), \
             patch("packer.compare_packages", side_effect=compare):
            body = phone_status.check_now()
        self.assertIn("לא ניתן לבדוק: 1, 3", body)
        self.assertNotIn("private", body)
        self.assertNotIn("אין הבדלים", body)
        self.assertNotIn("אין הבדלים", phone_status.summary([]))
        self.assertIn("אין הבדלים", phone_status.summary([{"status": "match"}]))
