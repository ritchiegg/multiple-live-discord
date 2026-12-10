"""Post a Discord message when any of your Twitch streamers goes live.

Runs once per call (GitHub Actions calls it on a schedule). Remembers which
streams were already announced in state.json so each is announced only once.

The streamer list comes from the STREAMERS secret, so it stays hidden even in a
public repository. state.json only holds Twitch stream ID numbers, and the
logs only print counts, so neither reveals who is on the list.

Needs these environment variables (set as GitHub repository secrets):
  TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET, DISCORD_WEBHOOK_URL,
  STREAMERS  usernames separated by commas, spaces or new lines
Optional:
  PING  text put above the alert, e.g. "@here" or "<@&ROLE_ID>" (default: none)
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
STATE_FILE = HERE / "state.json"
TWITCH_PURPLE = 0x9146FF


def http(method, url, headers=None, body=None):
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    headers.setdefault("User-Agent", "twitch-live-notifier")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        sys.exit(f"{method} {url.split('?')[0]} failed: HTTP {e.code} {detail}")


def read_streamers():
    names = []
    for item in re.split(r"[,\s]+", os.environ.get("STREAMERS", "")):
        item = item.strip().strip("@").rstrip("/").lower()
        if item:
            # Accept full links like https://twitch.tv/name too.
            names.append(item.rsplit("/", 1)[-1])
    return list(dict.fromkeys(names))[:100]  # Twitch allows 100 per request


def twitch_token(client_id, secret):
    query = urllib.parse.urlencode(
        {"client_id": client_id, "client_secret": secret, "grant_type": "client_credentials"}
    )
    return http("POST", f"https://id.twitch.tv/oauth2/token?{query}")["access_token"]


def twitch_get(path, params, client_id, token):
    url = f"https://api.twitch.tv/helix/{path}?{urllib.parse.urlencode(params)}"
    headers = {"Client-Id": client_id, "Authorization": f"Bearer {token}"}
    return http("GET", url, headers)["data"]


def announce(webhook, stream, avatar, ping):
    login = stream["user_login"]
    thumb = stream["thumbnail_url"].replace("{width}", "1280").replace("{height}", "720")
    embed = {
        "title": stream["title"] or f"{stream['user_name']} is live",
        "url": f"https://twitch.tv/{login}",
        "color": TWITCH_PURPLE,
        "author": {"name": f"{stream['user_name']} is live on Twitch", "url": f"https://twitch.tv/{login}"},
        "fields": [{"name": "Playing", "value": stream["game_name"] or "Unknown", "inline": True}],
        "image": {"url": f"{thumb}?t={int(time.time())}"},  # stops Discord showing an old cached preview
        "timestamp": stream["started_at"],
    }
    if avatar:
        embed["author"]["icon_url"] = avatar
        embed["thumbnail"] = {"url": avatar}
    body = {
        "content": f"{ping} **{stream['user_name']}** is live! https://twitch.tv/{login}".strip(),
        "embeds": [embed],
        "allowed_mentions": {"parse": ["everyone", "roles", "users"]},
    }
    http("POST", webhook, body=body)


def main():
    client_id = os.environ["TWITCH_CLIENT_ID"].strip()
    secret = os.environ["TWITCH_CLIENT_SECRET"].strip()
    webhook = os.environ["DISCORD_WEBHOOK_URL"].strip()
    ping = os.environ.get("PING", "").strip()

    streamers = read_streamers()
    if not streamers:
        sys.exit("The STREAMERS secret is empty or missing")

    token = twitch_token(client_id, secret)
    live = twitch_get(
        "streams", [("user_login", s) for s in streamers] + [("type", "live"), ("first", "100")], client_id, token
    )

    # state.json is a list of stream IDs already announced (no usernames).
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else []
    if not isinstance(state, list):
        state = []
    new = [s for s in live if s["id"] not in state]

    avatars = {}
    if new:
        users = twitch_get("users", [("id", s["user_id"]) for s in new], client_id, token)
        avatars = {u["id"]: u["profile_image_url"] for u in users}
    for stream in new:
        announce(webhook, stream, avatars.get(stream["user_id"]), ping)
        time.sleep(1)  # stay well under Discord's webhook rate limit

    new_state = sorted(s["id"] for s in live)
    if new_state != state:
        STATE_FILE.write_text(json.dumps(new_state) + "\n")
    print(f"Checked {len(streamers)} streamers, {len(live)} live, {len(new)} announced")


if __name__ == "__main__":
    main()
