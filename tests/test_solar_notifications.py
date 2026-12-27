import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import run_daily_non_geyser_plot_email
import solar_notifications


class SolarNotificationTests(unittest.TestCase):
    def test_non_geyser_runner_uses_shared_failure_notifier(self):
        self.assertIs(run_daily_non_geyser_plot_email.notify_failure, solar_notifications.notify_failure)

    def test_reads_exported_topic_and_ignores_comments(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "ntfy.env"
            env_file.write_text("# comment\nexport NTFY_TOPIC='solar/topic'\n")
            self.assertEqual(solar_notifications.topic_from_file(env_file), "solar/topic")

    def test_topic_precedence_can_be_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "ntfy.env"
            env_file.write_text("NTFY_TOPIC=file-topic\n")
            with patch.dict("os.environ", {"SOLAR_NTFY_TOPIC": "environment-topic"}):
                self.assertEqual(solar_notifications.configured_topic(env_file), "environment-topic")
                self.assertEqual(
                    solar_notifications.configured_topic(env_file, prefer_file=True),
                    "file-topic",
                )

    @patch("solar_notifications.requests.post")
    def test_posts_encoded_topic_and_existing_headers(self, post):
        post.return_value = Mock()
        solar_notifications.post_ntfy("Alert title", "Body", topic="solar/topic", tags="warning")
        post.assert_called_once_with(
            "https://ntfy.sh/solar%2Ftopic",
            data=b"Body",
            headers={"Title": "Alert title", "Priority": "4", "Tags": "warning"},
            timeout=10,
        )
        post.return_value.raise_for_status.assert_called_once_with()

    @patch("solar_notifications.requests.post", side_effect=requests.RequestException("offline"))
    def test_failure_notification_is_best_effort(self, _post):
        with (
            patch.dict("os.environ", {"SOLAR_NTFY_TOPIC": "solar-topic"}),
            redirect_stderr(StringIO()),
        ):
            self.assertFalse(solar_notifications.notify_failure("Job failed", "details"))


if __name__ == "__main__":
    unittest.main()
