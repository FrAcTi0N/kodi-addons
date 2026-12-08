#!/usr/bin/env python3
"""Send a notification to ntfy.

  notify.py FILE            send the payload written by sync.py (JSON), if the file exists
  notify.py --failure TEXT  send a high-priority failure message (used when the workflow itself fails)

Environment: NTFY_SERVER (default https://ntfy.sh), NTFY_TOPIC (default fra-kodi-updates), NTFY_TOKEN (optional),
GITHUB_SERVER_URL / GITHUB_REPOSITORY / GITHUB_RUN_ID (adds a link to the run).
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib import log, ntfy_send  # noqa: E402


def run_url():
    if os.environ.get("GITHUB_RUN_ID"):
        return f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"


def main(argv):
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
    topic = os.environ.get("NTFY_TOPIC", "fra-kodi-updates")
    token = os.environ.get("NTFY_TOKEN")
    if len(argv) >= 2 and argv[0] == "--failure":
        ntfy_send(server, topic, "Kodi repo: workflow selhal", argv[1], priority=4, tags=("x",), click=run_url(), token=token)
        return 0
    if not argv or not Path(argv[0]).exists():
        log("nothing to notify")
        return 0
    p = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    ntfy_send(server, topic, p["title"], p["message"], priority=p.get("priority", 3),
              tags=p.get("tags", ()), click=run_url(), token=token)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
