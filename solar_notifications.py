"""Shared ntfy configuration and delivery helpers for Solar jobs."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import quote

import requests

DEFAULT_TOPIC_FILE = Path.home() / ".config" / "solar-db-backup" / "ntfy.env"


def topic_from_file(path: Path | None = None) -> str:
    """Read NTFY_TOPIC from the private environment file, if present."""
    env_path = path or DEFAULT_TOPIC_FILE
    try:
        lines = env_path.read_text().splitlines()
    except OSError:
        return ""
    for raw_line in lines:
        line = raw_line.strip().removeprefix("export ")
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key.strip() == "NTFY_TOPIC":
            return value.strip().strip("\"'")
    return ""


def configured_topic(path: Path | None = None, *, prefer_file: bool = False) -> str:
    """Resolve the configured topic while preserving each job's precedence."""
    environment_topic = os.environ.get("SOLAR_NTFY_TOPIC", "").strip()
    file_topic = topic_from_file(path)
    candidates = (file_topic, environment_topic) if prefer_file else (environment_topic, file_topic)
    return next((topic for topic in candidates if topic), "")


def post_ntfy(
    title: str,
    body: str,
    *,
    topic: str,
    priority: str = "4",
    tags: str | None = None,
    timeout: float = 10,
):
    """Send one ntfy message and raise if delivery fails."""
    if not topic:
        raise RuntimeError("NTFY_TOPIC is not configured.")
    url = topic if topic.startswith(("https://", "http://")) else f"https://ntfy.sh/{quote(topic, safe='')}"
    headers = {"Title": title, "Priority": str(priority)}
    if tags:
        headers["Tags"] = tags
    response = requests.post(
        url,
        data=body.encode("utf-8"),
        headers=headers,
        timeout=timeout,
    )
    response.raise_for_status()
    return response


def notify_failure(message: str, detail: str = "", *, topic_file: Path | None = None) -> bool:
    """Best-effort failure notification for daily chart jobs."""
    topic = configured_topic(topic_file)
    if not topic:
        print("ntfy failure alert not sent: NTFY_TOPIC is not configured.", file=sys.stderr)
        return False
    body = f"{message}\n\n{detail}" if detail else message
    try:
        post_ntfy("Solar job failed", body, topic=topic, tags="warning")
        return True
    except requests.RequestException as exc:
        print(f"ntfy failure alert could not be sent: {exc}", file=sys.stderr)
        return False
