#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse
import json
import os
import sys

from jdook_common import STATE_DIR, build_and_publish, read_ql_tasks

SIGNATURE_FILE = STATE_DIR / "refresh_state.json"
ACTIVE_STATUSES = ("运行中", "排队中")


BEANS_LOG_DIR = "/ql/data/log/suman666_JDOOOK_main_jd_beans_7days_new"


def _beans_stamp():
    """豆子7天统计这类不计入面板清单的核查任务跑完后，也要触发一次重建。"""
    try:
        names = [f for f in os.listdir(BEANS_LOG_DIR) if f.endswith(".log")]
        if not names:
            return ""
        newest = max(names, key=lambda f: os.path.getmtime(os.path.join(BEANS_LOG_DIR, f)))
        path = os.path.join(BEANS_LOG_DIR, newest)
        return "%s:%d" % (newest, int(os.path.getmtime(path)))
    except OSError:
        return ""


def _task_signature(tasks):
    rows = []
    for task in tasks:
        if task.get("disabled"):
            continue
        rows.append([
            task.get("id"),
            task.get("status"),
            task.get("last_exec"),
            task.get("today_runs"),
            task.get("today_success"),
            task.get("today_fail"),
        ])
    rows.sort(key=lambda row: (row[0] is None, row[0]))
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


def _read_signature():
    try:
        data = json.loads(SIGNATURE_FILE.read_text(encoding="utf-8"))
        return data.get("signature", "") if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""


def _write_signature(signature):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SIGNATURE_FILE.with_name(SIGNATURE_FILE.name + ".tmp")
    tmp.write_text(
        json.dumps({"signature": signature}, ensure_ascii=False),
        encoding="utf-8",
    )
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, SIGNATURE_FILE)


def main(argv=None):
    parser = argparse.ArgumentParser(description="JDOOK 收益面板刷新（有运行中任务或任务状态变化时才构建）")
    parser.add_argument("--force", action="store_true", help="无条件刷新一次")
    args = parser.parse_args(argv)

    info = read_ql_tasks()
    available = bool(info.get("available"))
    tasks = [task for task in (info.get("tasks") or []) if not task.get("disabled")]
    active = [task for task in tasks if task.get("status") in ACTIVE_STATUSES]
    signature = _task_signature(tasks) if available else None
    if signature is not None:
        signature = signature + "|" + _beans_stamp()

    if not args.force:
        if not available:
            print("JDOOK dashboard: 读取任务状态失败，跳过刷新:", info.get("error") or "")
            return 0
        if not active and signature == _read_signature():
            return 0
        if active:
            names = "、".join(str(task.get("name") or task.get("id")) for task in active[:5])
            print("JDOOK dashboard: 检测到运行中任务: " + names)
        else:
            print("JDOOK dashboard: 任务状态已变化，补刷一次")

    payload, result = build_and_publish()
    if signature is not None:
        _write_signature(signature)
    ts = payload.get("tasks_summary") or {}
    print("JDOOK dashboard: %s 天收益数据 / %s 个账号 / %s 个任务" % (
        len(payload.get("days") or {}), len(payload.get("accounts") or []),
        ts.get("total_tasks", 0)))
    print("生成时间:", payload.get("generated_at"))
    print("加密:", result.get("encrypted"))
    print("静态目录:", result.get("static_dir"))
    if not result.get("encrypted"):
        print("警告: 未设置 JDOOK_DASHBOARD_PASSWORD，面板数据为明文，仅适合可信内网。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("JDOOK dashboard 构建失败:", exc, file=sys.stderr)
        raise
