"""Exercise the ntfy conversation with a temporary pairing and a fake build queue."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import phone_menu
import phone_status


BUILD = "תבנה"
SYSTEMS = [
    ("לומה", "LumaNotes"),
    ("פיקסל", "PixelDesk"),
    ("אורביט", "OrbitRadio"),
    ("ריליי", "RelayChat"),
    ("סטאר", "Starboard"),
]


class PhoneConfiguration(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "phone-aliases.json"
        self.names = ("PixelDesk", "LumaNotes", "OrbitRadio")

    def test_defaults_keep_names_out_of_messages(self):
        systems = phone_menu.configured_systems(self.names, self.path)
        self.assertEqual(list(systems), list(self.names))
        self.assertEqual(list(systems.values()), ["מערכת 1", "מערכת 2", "מערכת 3"])
        self.assertEqual(phone_menu.configured_systems((), self.path), {})

    def test_aliases_preserve_order_and_cannot_add_repositories(self):
        self.path.write_text(json.dumps({"LumaNotes": "לומה", "Starboard": "סטאר", "PixelDesk": "פיקסל"}))
        systems = phone_menu.configured_systems(self.names, self.path)
        self.assertEqual(list(systems.items()), [
            ("PixelDesk", "פיקסל"), ("LumaNotes", "לומה"), ("OrbitRadio", "מערכת 3"),
        ])

    def test_invalid_aliases_are_rejected(self):
        for aliases in (["label"], {"PixelDesk": "first\nsecond"}, {"OrbitRadio": "bad\0alias"},
                        {"LumaNotes": "לומה", "PixelDesk": "לומה"}):
            with self.subTest(aliases=aliases):
                self.path.write_text(json.dumps(aliases))
                with self.assertRaises(ValueError):
                    phone_menu.configured_systems(self.names, self.path)


class PhoneMenu(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("phone_menu.SYSTEMS", {repo: alias for alias, repo in SYSTEMS}))
        self.topic = "rp-" + "a" * 32
        self.other = "rp-" + "b" * 32
        self.pair(self.topic)
        self.clock = self.enterContext(patch("time.time", return_value=1800000000))
        self.publish = self.enterContext(patch("phone_alerts.publish"))
        self.queue = self.enterContext(patch("phone_status.queue_build", return_value="הבנייה נוספה לתור"))
        self.check = self.enterContext(patch("phone_status.check_now", return_value="כל המערכות תואמות"))
        self.logs = self.enterContext(patch("builtins.print"))
        self.enterContext(patch("time.sleep"))
        self.sequence = 0

    def pair(self, topic, enabled=True):
        (self.out / "phone.json").write_text(json.dumps(dict(topic=topic, enabled=enabled)))

    def send(self, message, **fields):
        self.sequence += 1
        event = dict(event="message", topic=self.topic, id=f"Message{self.sequence:04d}",
                     time=self.clock.return_value, message=message)
        event.update(fields)
        phone_status.handle(self.out, self.topic, event)
        return event

    def replies(self):
        return "\n".join(call.args[1] for call in self.publish.call_args_list)

    def test_menu_choices_target_only_the_selected_system_and_archive(self):
        for i, (_, repo) in enumerate(SYSTEMS, 1):
            with self.subTest(system=i):
                self.clock.return_value += 360
                self.queue.reset_mock()
                self.publish.reset_mock()
                self.send(BUILD)
                for label, _ in SYSTEMS:
                    self.assertIn(label, self.replies())
                self.send(str(i))
                for label in ("נוד מודולס", "קוד", "גם וגם"):
                    self.assertIn(label, self.replies())
                self.queue.assert_not_called()
                choice = (i - 1) % 3
                self.send(str(choice + 1))
                self.queue.assert_called_once_with(self.out, self.topic, repo, ("modules", "code", "both")[choice])
                for private in [self.topic, str(self.out), *(name for _, name in SYSTEMS)]:
                    self.assertNotIn(private, self.replies())
                self.assertNotIn(self.topic, str(self.logs.mock_calls))

    def test_direct_system_name_skips_the_system_question(self):
        self.send(BUILD + " סטאר")
        self.assertIn("גם וגם", self.replies())
        self.queue.assert_not_called()
        self.send("3")
        self.queue.assert_called_once_with(self.out, self.topic, "Starboard", "both")

    def test_multi_digit_system_selection(self):
        names = [f"ExampleApp{index}" for index in range(1, 12)]
        systems = phone_menu.configured_systems(names, self.out / "phone-aliases.json")
        with patch("phone_menu.SYSTEMS", systems):
            self.send(BUILD)
            self.assertIn("מערכת 10", self.replies())
            self.send("10")
            self.queue.assert_not_called()
            self.send("2")
            self.queue.assert_called_once_with(self.out, self.topic, "ExampleApp10", "code")

    def test_reordered_systems_invalidate_pending_menu_at_either_step(self):
        reordered = dict(reversed(list(phone_menu.SYSTEMS.items())))
        for start in ([BUILD], [BUILD, "2"]):
            with self.subTest(start=start):
                for text in start:
                    self.send(text)
                with patch("phone_menu.SYSTEMS", reordered):
                    self.send("1")
                    self.send("3")
                self.queue.assert_not_called()

    def test_distinct_same_second_digits_and_complete_replay_queue_only_once(self):
        events = [self.send(BUILD), self.send("1"), self.send("1")]
        self.clock.return_value += 15
        for event in events:
            phone_status.handle(self.out, self.topic, event)
        self.send("2")
        self.queue.assert_called_once_with(self.out, self.topic, "LumaNotes", "modules")

    def test_replayed_system_choice_cannot_double_as_an_archive_choice(self):
        self.send(BUILD)
        selection = self.send("2")
        self.clock.return_value += 15
        phone_status.handle(self.out, self.topic, selection)
        self.queue.assert_not_called()
        self.send("3")
        self.queue.assert_called_once_with(self.out, self.topic, "PixelDesk", "both")

    def test_digits_without_a_menu_and_invalid_choices_never_queue(self):
        for message in ("1", "2", "3", BUILD + " פרטי", "1 2", "1\n3"):
            self.send(message)
        self.queue.assert_not_called()
        self.send(BUILD)
        self.send("4")
        for message in ("4", "5", "0", "23", "3 extra", "1\n2"):
            self.send(message)
        self.queue.assert_not_called()
        self.assertNotIn("פרטי", self.replies())

    def test_cancel_and_expiry_discard_pending_selections(self):
        self.send(BUILD)
        self.send("2")
        self.send("ביטול")
        self.send("3")
        self.send("1")
        self.queue.assert_not_called()
        self.send(BUILD)
        self.send("5")
        self.clock.return_value += 301
        self.send("2")
        self.queue.assert_not_called()

    def test_status_is_independent_of_the_build_conversation(self):
        self.send(BUILD)
        self.send("4")
        self.send("סטטוס")
        self.check.assert_called_once_with()
        self.queue.assert_not_called()
        self.send("2")
        self.queue.assert_called_once_with(self.out, self.topic, "RelayChat", "code")

    def test_wrong_topic_stale_and_disabled_replies_cannot_queue(self):
        self.send(BUILD)
        self.send("3")
        self.send("1", topic=self.other)
        self.send("1", time=self.clock.return_value - 91)
        self.pair(self.topic, enabled=False)
        self.send("1")
        self.queue.assert_not_called()

    def test_rotated_pairing_cannot_inherit_or_finish_the_old_menu(self):
        self.send(BUILD)
        self.send("3")
        self.pair(self.other)
        self.send("2")
        self.topic = self.other
        self.send("2")
        self.send("1")
        self.queue.assert_not_called()

    def test_failed_prompt_cannot_leave_a_hidden_menu(self):
        self.send(BUILD)
        self.publish.side_effect = OSError(self.topic)
        self.send("4")
        self.publish.side_effect = None
        self.send("3")
        self.queue.assert_not_called()
        self.assertNotIn(self.topic, str(self.logs.mock_calls))

    def test_status_order_matches_the_phone_menu(self):
        self.assertEqual(list(phone_menu.SYSTEMS), [repo for _, repo in SYSTEMS])
        for i, (alias, repo) in enumerate(SYSTEMS, 1):
            self.assertEqual(phone_menu.parse(f"{BUILD} {alias}"), ("start", repo))
            self.assertEqual(phone_menu.parse(f"{BUILD} {i}"), ("start", repo))
        self.assertEqual(phone_menu.parse("תבנה"), ("start", None))
        self.assertIsNone(phone_menu.parse("תבנה לי את מערכת"))


class PhoneQueue(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("phone_menu.SYSTEMS", {repo: alias for alias, repo in SYSTEMS}))
        self.topic = "rp-" + "b" * 32
        self.key = phone_menu.pairing_id(self.topic)
        (self.out / "phone.json").write_text(json.dumps(dict(topic=self.topic, enabled=True)))
        self.publish = self.enterContext(patch("phone_alerts.publish"))
        self.request = self.enterContext(patch("phone_status.dashboard_request"))
        self.state = (200, {"token": "sample", "phoneProjects": [[repo, alias] for alias, repo in SYSTEMS]})

    def test_only_latest_and_no_raw_topic_in_dashboard_request(self):
        self.request.side_effect = [self.state, (202, {"id": "sample-id"})]
        result = phone_status.queue_build(self.out, self.topic, "RelayChat", "both")
        self.assertIn("ריליי", result)
        self.request.assert_called_with("POST", "/api/jobs", token="sample", payload={
            "repo": "RelayChat", "source": "latest", "mode": "both", "phoneKey": self.key})
        self.assertNotIn(self.topic, str(self.request.mock_calls))
        self.assertNotIn("sample-id", result)

    def test_duplicate_and_full_queue_or_timeout_never_resubmit(self):
        for response, expected in [((409, {}), "כבר"), ((429, {}), "מלא"),
                                   (TimeoutError("private"), "לא התקבל")]:
            with self.subTest(response=response):
                self.request.reset_mock()
                self.request.side_effect = [self.state, response]
                reply = phone_status.queue_build(self.out, self.topic, "RelayChat", "code")
                self.assertIn(expected, reply)
                self.assertNotIn("private", reply)
                self.assertEqual(self.request.call_count, 2)

    def test_pairing_rechecked_before_post_and_result(self):
        def disable(*args):
            (self.out / "phone.json").unlink()
            return self.state
        self.request.side_effect = disable
        phone_status.queue_build(self.out, self.topic, "PixelDesk", "code")
        self.request.assert_called_once_with("GET", "/api/state")
        phone_menu.completed(self.out, self.key, {})
        self.publish.assert_not_called()

    def test_different_dashboard_order_blocks_build(self):
        self.state[1]["phoneProjects"].reverse()
        self.request.return_value = self.state
        phone_status.queue_build(self.out, self.topic, "PixelDesk", "code")
        self.request.assert_called_once_with("GET", "/api/state")

    def test_completion_includes_only_alias_and_result(self):
        job = dict(repo="PixelDesk", mode="both", status="ready", log=["private error"],
                   files=[{"kind": "code", "name": "private.rar"}, {"kind": "modules"}])
        for status, expected in [("ready", "✅"), ("failed", "❌")]:
            phone_menu.completed(self.out, self.key, dict(job, status=status))
            topic, message = self.publish.call_args.args
            self.assertEqual(topic, self.topic)
            self.assertIn(expected, message)
            self.assertIn("פיקסל", message)
            self.assertNotIn("PixelDesk", message)
            self.assertNotIn("private", message)
        phone_menu.completed(self.out, self.key, dict(job, files=job["files"][:1]))
        self.assertIn("רק קובץ הקוד", self.publish.call_args.args[1])
