#!/usr/bin/env python3
"""Read-only MAX Bot API access checks for explicitly supplied test chat IDs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API_ROOT = "https://platform-api2.max.ru"


def request(token: str, path: str) -> dict:
    req = urllib.request.Request(
        API_ROOT + path,
        headers={"Authorization": token, "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = response.read()
        parsed = json.loads(data)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1200]
        try:
            detail = json.dumps(json.loads(detail), ensure_ascii=False)
        except json.JSONDecodeError:
            pass
        return {"_error": f"HTTP {exc.code}: {detail}"}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {"_error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group-id", help="ID of the closed test group")
    parser.add_argument("--channel-id", help="ID of the closed test channel")
    parser.add_argument("--token-env", default="MAX_TEST_BOT_TOKEN", help="Environment variable holding a dedicated test bot token (default: %(default)s)")
    args = parser.parse_args()
    ids = [("test_group", args.group_id), ("test_channel", args.channel_id)]
    ids = [(name, value) for name, value in ids if value]
    if not ids:
        parser.error("укажите --group-id и/или --channel-id")
    token = os.environ.get(args.token_env)
    if not token:
        parser.error(f"в переменной окружения {args.token_env} нет токена")

    failures = 0
    for label, chat_id in ids:
        encoded_id = urllib.parse.quote(chat_id, safe="")
        print(f"\n[{label}] chat_id={chat_id}")
        for check, path in (
            ("chat", f"/chats/{encoded_id}"),
            ("bot_membership", f"/chats/{encoded_id}/members/me"),
        ):
            result = request(token, path)
            print(f"{check}: {json.dumps(result, ensure_ascii=False, indent=2)}")
            if "_error" in result:
                failures += 1
    print("\nВсе вызовы только GET; скрипт не меняет чаты, не отправляет сообщения и не добавляет пользователей.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
