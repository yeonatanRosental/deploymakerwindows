"""Exercise email decisions through the persisted package reports without sending mail."""
import json
import subprocess
import smtplib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import package_checks
import mail_alerts


class GmailTransport(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.out / "email.json"
        self.config.write_text('{"recipient":"alerts@example.org"}')
        self.command = self.enterContext(patch("mail_alerts.subprocess.run"))
        self.smtp = self.enterContext(patch("mail_alerts.gmail")).return_value.__enter__.return_value
        self.valid_sender = self.enterContext(patch("mail_alerts.valid_sender", return_value=True))
        self.fixture = "mock" * 4

    def test_setup_verifies_then_stores_secret_only_in_keyring(self):
        self.config.unlink()
        form = "alerts@example.org|sender@example.org|" + self.fixture
        self.command.side_effect = [subprocess.CompletedProcess([], 0, form), subprocess.CompletedProcess([], 0)]
        self.assertTrue(mail_alerts.setup(self.out))
        self.valid_sender.assert_called_once_with("sender@example.org")
        self.smtp.login.assert_called_once_with("sender@example.org", self.fixture)
        self.smtp.send_message.assert_not_called()
        store = self.command.call_args
        self.assertEqual(store.args[0][:2], ["secret-tool", "store"])
        self.assertEqual(store.kwargs["input"], self.fixture)
        self.assertNotIn(self.fixture, str(store.args))
        self.assertEqual(json.loads(self.config.read_bytes()),
                         dict(recipient="alerts@example.org", sender="sender@example.org"))
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_existing_address_is_available_as_the_default_sender(self):
        self.command.side_effect = [subprocess.CompletedProcess([], 0, "||" + self.fixture),
                                    subprocess.CompletedProcess([], 0)]
        self.assertTrue(mail_alerts.setup(self.out))
        self.smtp.login.assert_called_once_with("alerts@example.org", self.fixture)

    def test_bad_login_keeps_settings_and_does_not_store_secret(self):
        self.command.return_value = subprocess.CompletedProcess([], 0, "|sender@example.org|" + self.fixture)
        self.smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Rejected")
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            mail_alerts.setup(self.out)
        self.command.assert_called_once()
        self.assertNotIn("sender", mail_alerts.settings(self.out))

    def test_multiple_recipients_are_rejected_before_login(self):
        form = "first@example.org,second@example.org|sender@example.org|" + self.fixture
        self.command.return_value = subprocess.CompletedProcess([], 0, form)
        with self.assertRaises(ValueError):
            mail_alerts.setup(self.out)
        self.command.assert_called_once()
        self.smtp.login.assert_not_called()

    def test_delivery_uses_only_the_configured_recipient_and_filtered_changes(self):
        self.command.return_value = subprocess.CompletedProcess([], 0, "stub credential\n")
        changes = package_checks.differences(
            {"package.json": {"devDependencies": {"tool": "1"}}},
            {"package.json": {"devDependencies": {"tool": "2", "package": "https://example.org/hidden-package"}}})
        report = dict(mainBranch="release", main="a"*40, dev="b"*40, changes=changes)
        mail_alerts.send("sender@example.org", "alerts@example.org", "ExampleApp", report)
        self.smtp.login.assert_called_once_with("sender@example.org", "stub credential")
        sent = self.smtp.send_message.call_args
        self.assertEqual(sent.kwargs["to_addrs"], ["alerts@example.org"])
        message = sent.args[0]
        self.assertEqual(message["To"], "alerts@example.org")
        self.assertIn("release", message.get_content())
        self.assertIn("tool (devDependencies)  1 → 2", message.get_content())
        self.assertNotIn("hidden-package", message.get_content())
        self.assertNotIn("stub credential", message.get_content())


class MailAlerts(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("package_checks.subprocess.run"))  # No desktop notifications.
        self.send = self.enterContext(patch("mail_alerts.send", autospec=True))
        self.enterContext(patch.dict(package_checks.BRANCHES, {"ExampleApp": "release"}, clear=True))
        self.sender = "sender@example.org"
        self.recipient = "alerts@example.org"
        self.configure(self.sender)

    def configure(self, sender):
        (self.out / "email.json").write_text(json.dumps(dict(sender=sender, recipient=self.recipient)))

    def check(self, version="2", *, repo="ExampleApp", commit="a"):
        if version is None:
            report = dict(status="unavailable", reason="Could not fetch comparison branch.")
        else:
            main = {"Backend/package.json": {"dependencies": {"tool": "1"}}}
            dev = {"Backend/package.json": {"dependencies": {"tool": version}}}
            changes = package_checks.differences(main, dev)
            report = dict(status="different" if changes else "match", main="b"*40,
                          dev=commit*40, changes=changes, extra=[])
        saved = package_checks.save(self.out, repo, report)
        self.assertEqual(saved, package_checks.read(self.out, repo))
        return saved

    def test_only_changed_declarations_send_again(self):
        first = self.check()
        self.assertEqual(first["emailStatus"], "sent")
        self.send.assert_called_once_with(self.sender, self.recipient, "ExampleApp", first)
        self.assertEqual(first["mainBranch"], "release")
        self.assertEqual(self.check(commit="c")["emailStatus"], "sent")
        self.send.assert_called_once()
        self.assertEqual(self.check("3", commit="d")["emailStatus"], "sent")
        self.assertEqual(self.send.call_count, 2)

    def test_unavailable_preserves_delivery_and_matching_branches_reset_it(self):
        self.check("1")
        self.check(None)
        self.send.assert_not_called()
        self.check()
        self.check(None)
        self.check()
        self.check("1")
        self.send.assert_called_once()
        self.check()
        self.assertEqual(self.send.call_count, 2)

    def test_failed_delivery_retries_without_copying_errors_into_the_report(self):
        self.send.side_effect = [OSError("private transport details"), None]
        with patch("builtins.print") as log:
            failed = self.check()
        self.assertEqual(failed["status"], "different")
        self.assertEqual(failed["emailStatus"], "retry")
        self.assertNotIn("private transport details", json.dumps(failed))
        self.assertNotIn("private transport details", str(log.call_args_list))
        self.assertEqual(self.check()["emailStatus"], "sent")
        self.check()
        self.assertEqual(self.send.call_count, 2)

    def test_setting_up_sender_delivers_an_existing_difference(self):
        self.configure("")
        self.assertEqual(self.check()["emailStatus"], "unconfigured")
        self.send.assert_not_called()
        self.configure(self.sender)
        self.assertEqual(self.check()["emailStatus"], "sent")
        self.send.assert_called_once()

    def test_identical_changes_are_independent_across_repositories(self):
        for repo in ("FirstApp", "SecondApp", "FirstApp", "SecondApp"):
            self.check(repo=repo)
        self.assertEqual([call.args[2] for call in self.send.call_args_list], ["FirstApp", "SecondApp"])

    def test_delivery_to_previous_recipient_does_not_suppress_new_recipient(self):
        self.check()
        self.recipient = "new-alerts@example.org"
        self.configure(self.sender)
        self.check()
        self.check()
        self.assertEqual([call.args[1] for call in self.send.call_args_list],
                         ["alerts@example.org", "new-alerts@example.org"])


if __name__ == "__main__":
    unittest.main()
