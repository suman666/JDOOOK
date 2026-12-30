#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JDOOK 状态汇总：把四套监督产物压成一份 status.json + 一段人话。

背景：守护(330)/补跑(1389)/看门狗(1580)/面板(60) 各写各的状态文件，
查一次要翻四处、再看几十条任务日志。这里每分钟汇总一次，外部只需读一个文件。

输出：
  /ql/data/jdook_status.json   机器可读（给 agent / 前端）
  /ql/data/jdook_status.txt    一行一人话（给人看）
"""
import datetime
import glob
import json
import os
import time
import urllib.parse
import urllib.request

BASE_URL = "http://127.0.0.1:5700"
BJ = datetime.timezone(datetime.timedelta(hours=8))
DATA = "/ql/data"
OUT_JSON = os.path.join(DATA, "jdook_status.json")
OUT_TXT = os.path.join(DATA, "jdook_status.txt")
EARN_DIR = os.path.join(DATA, "scripts/suman666_JDOOOK_main/cache/earnings")
DASH_STATE = os.path.join(DATA, "jdook_dashboard/state/latest.json")
GUARD_STATE = os.path.join(DATA, "jd_cookie_notify_state.json")
GUARD_ALERT = os.path.join(DATA, "jd_cookie_alert.json")
WATCH_STATE = os.path.join(DATA, "jdook_task_watchdog.json")
WATCH_LOG = os.path.join(DATA, "jdook_task_watchdog.jsonl")
RERUN_STATE = os.path.join(DATA, "jdook_rerun_progress.json")


def now():
    return datetime.datetime.now(BJ)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def api_token():
    cid = (os.environ.get("QL_CLIENT_ID") or "").strip()
    sec = (os.environ.get("QL_CLIENT_SECRET") or "").strip()
    if not (cid and sec):
        return ""
    try:
        url = BASE_URL + "/open/auth/token?" + urllib.parse.urlencode({"client_id": cid, "client_secret": sec})
        with urllib.request.urlopen(url, timeout=10) as resp:
            return ((json.load(resp).get("data") or {}).get("token") or "")
    except Exception:
        return ""


def api(path, token):
    if not token:
        return None
    try:
        req = urllib.request.Request(BASE_URL + path, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return (json.loads(resp.read() or b"{}") or {}).get("data")
    except Exception:
        return None


def earnings_today(day_key):
    out = {}
    for f in glob.glob(os.path.join(EARN_DIR, "*.json")):
        o = load(f) or {}
        pin = o.get("pin") or os.path.basename(f)[:-5]
        tasks = (o.get("days") or {}).get(day_key) or {}
        beans = sum(v.get("beans", 0) for v in tasks.values())
        out[pin] = {"beans": beans, "tasks": len(tasks)}
    return out


def _pick(summary, completion, skey, ckey):
    """今日口径优先；字段缺失(不把 0 当缺失)时才回退到跨日的 task_completion。"""
    if isinstance(summary, dict) and summary.get(skey) is not None:
        return summary.get(skey)
    if isinstance(completion, dict):
        return completion.get(ckey)
    return None


META_MARKS = ("jd_status.py", "build_dashboard.py", "rerun_jd_failed.py",
              "jd_runtime_watchdog.py", "jd_cookie_guard.py")


def _is_meta(cron):
    """监控/守护类任务自己每分钟都在跑，算进「运行中」会让这个字段恒为真，
    真正的业务任务卡死反而看不见。"""
    command = str(cron.get("command") or "")
    return any(mark in command for mark in META_MARKS)


def _stale(text, hours=24):
    """状态文件是否已经很久没更新——陈旧记录不该被当成当前状态展示。"""
    try:
        when = datetime.datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJ)
    except (TypeError, ValueError):
        return False
    return (datetime.datetime.now(BJ) - when).total_seconds() > hours * 3600


def main():
    t = now()
    day_key = t.strftime("%Y%m%d")
    dash = load(DASH_STATE, {}) or {}
    guard = load(GUARD_STATE, {}) or {}
    watch = load(WATCH_STATE, {}) or {}
    rerun = load(RERUN_STATE, {}) or {}

    token = api_token()
    crons = api("/open/crons?searchValue=&page=1&size=500", token)
    if isinstance(crons, dict):
        crons = crons.get("data") or []
    crons = crons if isinstance(crons, list) else []

    running = []
    monitors = []
    for c in crons:
        if c.get("status") != 0:
            continue
        started = None
        log_name = str(c.get("log_name") or "")
        files = glob.glob(os.path.join(DATA, "log", log_name, "*.log")) if log_name else []
        if files:
            path = max(files, key=os.path.getmtime)
            base = os.path.basename(path)
            try:
                started = datetime.datetime.strptime(base[:19], "%Y-%m-%d-%H-%M-%S").replace(tzinfo=BJ)
            except ValueError:
                started = datetime.datetime.fromtimestamp(os.path.getmtime(path), BJ)
        mins = round((t - started).total_seconds() / 60, 1) if started else None
        item = {"id": c.get("id"), "name": c.get("name"), "minutes": mins}
        if _is_meta(c):
            monitors.append(item)
        else:
            running.append(item)

    summary = dash.get("tasks_summary") or {}
    completion = dash.get("task_completion") or {}
    beans = earnings_today(day_key)

    stopped_today = 0
    if os.path.exists(WATCH_LOG):
        today = t.strftime("%Y-%m-%d")
        for line in open(WATCH_LOG, encoding="utf-8"):
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if str(rec.get("time", "")).startswith(today) and rec.get("stopped"):
                stopped_today += len(rec["stopped"])

    status = {
        "generated_at": t.strftime("%Y-%m-%d %H:%M:%S"),
        "date": t.strftime("%Y-%m-%d"),
        "tasks": {
            "total": _pick(summary, completion, "total_tasks", "total"),
            "success": _pick(summary, completion, "success_tasks", "success"),
            "failed": _pick(summary, completion, "failed_tasks", "fail"),
            "not_run": _pick(summary, completion, "not_run_tasks", "not_run"),
            "timeout": summary.get("timeout_tasks", 0),
            "runs_total": summary.get("runs_total"),
            "runs_fail": summary.get("runs_fail"),
        },
        "cookies": {
            "main_valid": guard.get("main_valid"),
            "web_valid": guard.get("web_valid"),
            "main_bad": guard.get("main_bad") or [],
            "web_bad": guard.get("web_bad") or [],
            "checked_at": guard.get("checked_at"),
            "alert_file": os.path.exists(GUARD_ALERT),
            "env_consistency": guard.get("env_consistency") or {},
        },
        "running": running,
        "monitors": monitors,
        "watchdog": {
            "checked_at": watch.get("checked_at"),
            "stopped_today": stopped_today,
            "over_limit": [r for r in (watch.get("running") or []) if r.get("over")],
        },
        "rerun": {
            "state": rerun.get("state"),
            "started_at": rerun.get("started_at"),
            "total": rerun.get("total"),
            "completed": rerun.get("completed"),
            "success": rerun.get("success"),
            "failed": rerun.get("failed"),
            "last_result": rerun.get("last_result"),
            "updated_at": rerun.get("updated_at"),
        },
        "beans_today": beans,
        "beans_total_today": sum(v["beans"] for v in beans.values()),
    }

    tmp = OUT_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(status, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT_JSON)
    try:
        os.chmod(OUT_JSON, 0o644)
    except OSError:
        pass

    tk = status["tasks"]
    ck = status["cookies"]
    beans_txt = " ".join("%s:%s" % (p[-6:], v["beans"]) for p, v in beans.items()) or "-"
    lines = [
        "[%s] 今日任务 %s/%s 成功 · 失败 %s · 未跑 %s · 运行中 %d"
        % (status["generated_at"], tk["success"], tk["total"], tk["failed"], tk["not_run"], len(running)),
        "跨日口径：最近一次运行失败 %s 个（自动补跑只认今天，昨日不补）" % (completion.get("fail") or 0),
        "Cookie 主%s / 网页%s（守护 %s）告警文件:%s"
        % ("✓" if ck["main_valid"] else "✗", "✓" if ck["web_valid"] else "✗",
           ck["checked_at"] or "-", "有" if ck["alert_file"] else "无"),
        "今日京豆 %s（%s）" % (status["beans_total_today"], beans_txt),
        "看门狗 %s · 今日强停 %d" % (status["watchdog"]["checked_at"] or "-", stopped_today),
        "补跑 %s（记录于 %s%s）· 上次 %s" % (
            status["rerun"]["state"] or "空闲",
            status["rerun"].get("updated_at") or "-",
            "，已陈旧" if _stale(status["rerun"].get("updated_at")) else "",
            (status["rerun"]["last_result"] or "-")[:60]),
    ]
    if running:
        lines.append("运行中: " + "、".join("%s(%s分)" % (r["name"], r["minutes"]) for r in running[:5]))
    slow_monitors = [m for m in monitors if (m.get("minutes") or 0) >= 5]
    if slow_monitors:
        lines.append("⚠️ 监控任务自身跑超 5 分钟（青龙 API 可能变慢）: " + "、".join(
            "%s(%s分)" % (m["name"], m["minutes"]) for m in slow_monitors[:3]))
    if ck["env_consistency"]:
        lines.append("⚠️ 环境变量不一致: " + json.dumps(ck["env_consistency"], ensure_ascii=False))
    txt = "\n".join(lines)
    with open(OUT_TXT + ".tmp", "w", encoding="utf-8") as fh:
        fh.write(txt + "\n")
    os.replace(OUT_TXT + ".tmp", OUT_TXT)
    print(txt)


if __name__ == "__main__":
    main()
