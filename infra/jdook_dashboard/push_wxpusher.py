#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json
import os
import sys
import urllib.error
import urllib.request

from jdook_common import build_and_publish, build_summary, get_config_value

WXPUSHER_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"


def main():
    spt = get_config_value("WXPUSHER_SPT").strip()
    if not spt:
        print("WXPUSHER_SPT 未配置，跳过推送。")
        return 0
    payload, _ = build_and_publish()
    summary, content = build_summary(payload)
    body = {
        "spt": spt,
        "summary": summary[:100],
        "content": content,
        "contentType": 3,
    }
    req = urllib.request.Request(
        WXPUSHER_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "JDOOOK-Dashboard/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            print("WxPusher HTTP", resp.status, raw[:500])
            try:
                data = json.loads(raw)
                if data.get("code") not in (1000, "1000"):
                    print("WxPusher 返回失败:", data.get("msg") or data.get("code"))
                    return 1
            except ValueError:
                return 1
    except urllib.error.HTTPError as exc:
        print("WxPusher HTTPError:", exc.code, exc.read().decode("utf-8", errors="replace")[:300])
        return 1
    except Exception as exc:
        print("WxPusher 推送失败:", exc)
        return 1
    print("WxPusher 推送完成:", summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
