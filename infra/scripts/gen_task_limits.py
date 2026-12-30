#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按日志实测耗时分布，重新生成 JDOOK 任务超时阈值表。

规则：limit = clamp(max(P90*2, 中位*3, 15分钟), 15, 90分钟)
  - 排除日志里含「失败 ❌」的运行（业务失败那次的耗时不代表正常节奏）
  - 排除日志里含「已停止 🛑」的运行（那是看门狗强停的耗时，不代表自然节奏）
  - task_profiles 里 profile=long_wait 的任务（如 170 金融集电量）不参与重算，
    阈值与硬顶原样保留，避免把人工放宽的值覆盖回去
  - 样本不足或无耗时记录的任务不出现在表里，看门狗会退回 DEFAULT_LIMITS

用法（容器内）：
  python3 /ql/data/scripts/gen_task_limits.py            # 写 /ql/data/jdook_task_limits.json
  python3 /ql/data/scripts/gen_task_limits.py --dry-run  # 只打印，不写文件

注意：long_wait 之外的任务会被重算覆盖（例如看门狗首日验收手工放宽过的 141），
重算前先看一眼现状。
"""
import argparse
import datetime
import glob
import json
import os
import re
import statistics
import urllib.parse
import urllib.request

BASE_URL = "http://127.0.0.1:5700"
LOG_ROOT = "/ql/data/log"
OUT_FILE = "/ql/data/jdook_task_limits.json"
JDOOK_MARK = "suman666_JDOOOK"
BJ = datetime.timezone(datetime.timedelta(hours=8))
DURATION_RE = re.compile(r"耗时\s*([\d.]+)\s*秒")

MIN_SEC, MAX_SEC = 900, 5400


def api_token():
    cid = (os.environ.get("QL_CLIENT_ID") or "").strip()
    sec = (os.environ.get("QL_CLIENT_SECRET") or "").strip()
    if not cid or not sec:
        raise SystemExit("缺少 QL_CLIENT_ID / QL_CLIENT_SECRET（用完整路径命令在青龙里跑）")
    url = "%s/open/auth/token?%s" % (BASE_URL, urllib.parse.urlencode({"client_id": cid, "client_secret": sec}))
    with urllib.request.urlopen(url, timeout=20) as resp:
        return ((json.load(resp).get("data") or {}).get("token") or "")


def list_crons(token):
    request = urllib.request.Request(BASE_URL + "/open/crons?searchValue=&page=1&size=500",
                                     headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(request, timeout=20) as resp:
        data = (json.load(resp) or {}).get("data") or []
    if isinstance(data, dict):
        data = data.get("data") or []
    return data if isinstance(data, list) else []


def durations(log_name):
    values = []
    for path in glob.glob(os.path.join(LOG_ROOT, log_name, "*.log")):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if "失败 ❌" in text or "已停止 🛑" in text:
            continue
        for raw in DURATION_RE.findall(text):
            try:
                values.append(float(raw))
            except ValueError:
                pass
    values.sort()
    return values


def existing_config():
    try:
        with open(OUT_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def long_wait_ids(config):
    """profile=long_wait 的长期任务：不重算、原值保留。"""
    profiles = (config or {}).get("task_profiles") or {}
    if not isinstance(profiles, dict):
        return set()
    return {str(key) for key, value in profiles.items()
            if isinstance(value, dict) and str(value.get("profile") or "") == "long_wait"}


def build_table(crons, skip_ids=()):
    table, rows = {}, []
    for cron in crons:
        if JDOOK_MARK not in str(cron.get("command") or ""):
            continue
        if str(cron.get("id")) in skip_ids:
            continue
        log_name = str(cron.get("log_name") or "").strip()
        if not log_name:
            continue
        values = durations(log_name)
        if not values:
            continue
        count = len(values)
        median = statistics.median(values)
        p90 = values[min(count - 1, max(0, int(0.9 * (count - 1))))]
        peak = values[-1]
        limit_sec = min(max(p90 * 2, median * 3, MIN_SEC), MAX_SEC)
        limit_min = int(round(limit_sec / 60.0))
        table[str(cron["id"])] = limit_min
        rows.append((int(cron["id"]), str(cron.get("name") or "")[:10], count,
                     round(median), round(p90), round(peak), limit_min,
                     "硬顶" if limit_sec >= MAX_SEC else ""))
    rows.sort(key=lambda row: -row[6])
    return table, rows


def main():
    parser = argparse.ArgumentParser(description="按日志耗时分布重算 JDOOK 任务超时阈值")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args()

    token = api_token()
    crons = list_crons(token)
    config = existing_config()
    pinned = long_wait_ids(config)
    table, rows = build_table(crons, skip_ids=pinned)
    for key, value in ((config.get("limits_min") or {})).items():
        if str(key) in pinned:
            table[str(key)] = value
    if pinned:
        for tid in sorted(pinned, key=lambda x: int(x) if x.isdigit() else 0):
            conf = (config.get("task_profiles") or {}).get(tid) or {}
            print("[long_wait] %s 阈值 %s 硬顶 %s（保留不重算）" % (
                tid, table.get(tid), conf.get("hard_cap_min")))

    print("id   |name      |n  |中位s|P90s|峰值s|阈值分|")
    for row in rows:
        print("%-5s|%-10s|%-3s|%-5s|%-4s|%-5s|%-6s|%s" % row)
    print("\n覆盖任务数: %d / 京东任务数: %d" % (
        len(table), len([c for c in crons if JDOOK_MARK in str(c.get("command") or "")])))

    if args.dry_run:
        print("dry-run，未写文件。")
        return 0

    payload = {
        "generated_at": datetime.datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
        "rule": "clamp(max(P90*2, 中位*3, 15分钟), 15, 90分钟)，排除含「失败 ❌」「已停止 🛑」的运行；task_profiles 里的长期任务不参与重算",
        "task_profiles": config.get("task_profiles") or {},
        "limits_min": table,
    }
    tmp_path = OUT_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.chmod(tmp_path, 0o644)
    os.replace(tmp_path, OUT_FILE)
    print("已写入", OUT_FILE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
