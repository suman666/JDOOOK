#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JDOOK 运行超时看门狗。

背景：2026-12-27 01:30 发现「金融集电量」(cron 170) 的「累计时长」等待环没有上限，
从 23:59 一直跑到 01:34（85 分钟、509 次 10 秒轮询）仍未结束。危害：
  1. 青龙 status 长期停在 0（运行中），补跑器 rerun_jd_failed.wait_idle() 会一直等，
     自动补跑整轮被跳过，失败任务不再自愈；
  2. 2 核 2G 的机器上常驻一个 chromium（4 个 renderer，约 380MB）；
  3. 次日同一时刻任务再触发时与旧实例叠加。

本看门狗每 10 分钟检查一次，满足任一条件才强制停止（2026-12-29 第二版：
判据从「抹掉数字看重复」改成「看信息是否停滞」）：
  1) 刷屏：跑了 15 分钟以上，日志尾部 40 行里 >=24 行**原样完全相同**（连数字都一样）。
     因为保留数字，`下一档还差 580 秒 / 570 秒 …` 这种数秒等待不算空转——
     那是 170 金融集电量的正常工作方式（12-19 实测跑满 4h22m 并成功）；
  2) 静默：日志 >=45 分钟没有任何新行（真卡死最常见的样子是一条都不打）；
  3) 超阈值：超过该任务阈值（limits_min，数据驱动 P90*2 / 中位*3，可在
     task_profiles 里按任务覆盖）；
  4) 超硬顶：跑满该任务硬顶（默认 90 分钟；task_profiles 里可单独放宽）。
强停后写 /ql/data/jdook_killed_pending.json，补跑器(1389)会把它当当日失败补跑；
但 profile=long_wait 的长期任务（如 170）不登记补跑，避免同一件事重跑几个小时。

用法：
  python3 /ql/data/scripts/jd_runtime_watchdog.py            # 巡检并停超时任务
  python3 /ql/data/scripts/jd_runtime_watchdog.py --dry-run  # 只报告不动手
  python3 /ql/data/scripts/jd_runtime_watchdog.py --max-dry --default-limit 1  # 演练
"""
import argparse
import datetime
import fcntl
import glob
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

BASE_URL = "http://127.0.0.1:5700"
LOG_ROOT = "/ql/data/log"
def _jdook_dir():
    """自动识别订阅脚本目录：青龙按 <owner>_<repo>_<branch> 命名，
    仓库改名（JDOOK → JDOOOK）后写死常量会静默失效。"""
    root = "/ql/data/scripts"
    try:
        for name in sorted(os.listdir(root)):
            if name.startswith("suman666_") and os.path.isdir(os.path.join(root, name)):
                return name
    except OSError:
        pass
    return "suman666_JDOOOK_main"


JDOOK_MARK = _jdook_dir()
BJ = datetime.timezone(datetime.timedelta(hours=8))
LOCK_PATH = "/tmp/jdook_watchdog.lock"
STATE_FILE = "/ql/data/jdook_task_watchdog.json"
HISTORY_FILE = "/ql/data/jdook_task_watchdog.jsonl"
SELF_LOG = "/ql/data/jdook_watchdog.log"
WXPUSHER_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"

# —— 数据驱动阈值 与 停滞判据（2026-12-29 第二版：信息停滞口径）——
LIMITS_FILE = "/ql/data/jdook_task_limits.json"
KILLED_PENDING = "/ql/data/jdook_killed_pending.json"
HARD_LIMIT_MIN = 90          # 默认硬顶，可被 task_profiles.<id>.hard_cap_min 覆盖
STALL_MIN_ELAPSED = 15       # 刷屏判据的最短运行时间
STALL_WINDOW = 40            # 观察窗口行数
STALL_REPEAT = 24            # 数字原样保留后仍重复这么多行，才算刷屏
IDLE_MIN = 45
PROGRESS_IDLE_MIN = 3   # 日志 3 分钟内仍有新行 => 视为仍在推进，超阈值也不杀                # 日志静默多少分钟算卡死（10 秒级轮询的任务不受影响）
LONG_WAIT_PROFILE = "long_wait"

DEFAULT_LIMIT_MIN = 40
# 已知会跑很久、但有明确终点的任务，给宽一点；真正的问题任务给紧一点
DEFAULT_LIMITS = {
    "163": 45,   # 一键完成：实测 21 分钟
    "141": 45,   # 京东特价农场：4 轮/天
    "170": 300,  # 金融集电量：数秒等待是正常形态，实测最长 4h22m（12-19 成功）
    "1321": 20,  # 刷视频：自身 RUN_LIMIT 5 分钟
    "1322": 20,  # 小说赚钱：自身 RUN_LIMIT 5 分钟
    "179": 30,   # 豆子7天统计：签名浏览器较慢
}


def now_text():
    return datetime.datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")


_log_lock_path = "/tmp/jdook_watchdog_selflog.lock"


def log(msg):
    """同时打到 stdout 和固定文件。

    注意：青龙按命令首个 token 生成 log_name，本脚本用 python3 启动，
    log_name 会和其他 python3 任务（补跑器、探针）撞车，/open/crons/{id}/log
    读到的可能是别人的日志。所以关键输出必须自己落一份到 SELF_LOG。
    """
    line = str(msg)
    print(line, flush=True)
    try:
        with open(SELF_LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def ql_token():
    cid = os.environ.get("QL_CLIENT_ID", "").strip()
    sec = os.environ.get("QL_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        raise RuntimeError("缺少 QL_CLIENT_ID / QL_CLIENT_SECRET（必须用完整路径命令在青龙里跑）")
    query = urllib.parse.urlencode({"client_id": cid, "client_secret": sec})
    with urllib.request.urlopen(BASE_URL + "/open/auth/token?" + query, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    token = ((data or {}).get("data") or {}).get("token")
    if not token:
        raise RuntimeError("青龙换 token 失败: " + str((data or {}).get("message") or ""))
    return token


def api(method, path, token, body=None, timeout=30):
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE_URL + path, data=payload, method=method,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("code") not in (None, 200):
        raise RuntimeError("%s %s: %s" % (method, path, data.get("message") or data.get("code")))
    return data.get("data")


def list_crons(token):
    data = api("GET", "/open/crons?searchValue=&page=1&size=500", token)
    if isinstance(data, dict):
        data = data.get("data") or []
    return data if isinstance(data, list) else []


def push_message(summary, content):
    spt = (os.environ.get("WXPUSHER_SPT") or os.environ.get("WXPUSHER_SPT_LIST") or "").strip()
    spt = spt.split(",")[0].strip()
    if not spt:
        print("WxPusher SPT 未配置，跳过推送。", flush=True)
        return False
    body = {"spt": spt, "summary": str(summary)[:100], "content": str(content), "contentType": 3}
    req = urllib.request.Request(
        WXPUSHER_URL, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "JDOOK-Watchdog/1.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return data.get("code") in (1000, "1000")
    except Exception as exc:
        print("WxPusher 推送失败: %s" % type(exc).__name__, flush=True)
        return False


def _limits_payload():
    try:
        with open(LIMITS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def limits():
    table = dict(DEFAULT_LIMITS)
    loaded = _limits_payload().get("limits_min") or {}
    if isinstance(loaded, dict):
        for key, value in loaded.items():
            try:
                table[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
    raw = (os.environ.get("JD_TASK_LIMITS") or "").strip()
    if raw:
        try:
            extra = json.loads(raw)
            if isinstance(extra, dict):
                for key, value in extra.items():
                    table[str(key)] = int(value)
        except Exception as exc:
            print("JD_TASK_LIMITS 解析失败（忽略）: %s" % exc, flush=True)
    return table


def policies():
    """每任务策略：{"170": {"profile": "long_wait", "hard_cap_min": 360}}。

    缺省任务走全局：limit 取 limits_min，硬顶取 HARD_LIMIT_MIN。
    """
    raw = _limits_payload().get("task_profiles") or {}
    out = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                out[str(key)] = value
            elif isinstance(value, str):
                out[str(key)] = {"profile": value}
    return out


def current_run(cron):
    """返回 (开始时间, 日志路径)。青龙日志文件名就是本次运行开始时间。"""
    log_name = str(cron.get("log_name") or "").strip()
    if not log_name:
        return None, None
    files = glob.glob(os.path.join(LOG_ROOT, log_name, "*.log"))
    if not files:
        return None, None
    path = max(files, key=lambda p: os.path.getmtime(p))
    base = os.path.basename(path)
    matched = re.match(r"(\d{4})-(\d\d)-(\d\d)-(\d\d)-(\d\d)-(\d\d)", base)
    if matched:
        try:
            started = datetime.datetime(*[int(x) for x in matched.groups()], tzinfo=BJ)
            return started, path
        except ValueError:
            pass
    return datetime.datetime.fromtimestamp(os.path.getmtime(path), BJ), path


_NOISE_TS = re.compile(r"^\d{4}-\d\d-\d\d[ T][\d:]+")
_NOISE_TAG = re.compile(r"^\[[^\]]{0,40}\]")


def _clean(text):
    """只剥真正的噪音：行首时间戳、[task_local] 之类标签。数字一律保留。"""
    text = _NOISE_TS.sub("", text)
    text = _NOISE_TAG.sub("", text)
    return text.strip()


def _top(seq):
    counter = {}
    for item in seq:
        counter[item] = counter.get(item, 0) + 1
    if not counter:
        return 0, ""
    text, count = max(counter.items(), key=lambda kv: kv[1])
    return count, text


def _trend(numbers):
    """同一句式里首个数字的走向：down / up / flat / mixed / ''（样本不足）。"""
    first = [item[0] for item in numbers if item]
    if len(first) < 2:
        return ""
    diffs = [b - a for a, b in zip(first, first[1:])]
    if all(d < 0 for d in diffs):
        return "down"
    if all(d > 0 for d in diffs):
        return "up"
    if all(d == 0 for d in diffs):
        return "flat"
    return "mixed"


def log_signals(path):
    """尾部日志的三组信号，用来区分「刷屏」和「数秒等待」。

    repeat：数字原样保留后完全相同的最大行数 —— 真刷屏（同一句原样反复打）。
    shape_repeat / trend：抹掉数字后的重复度与数字走向。170 的
        「累计时长 X：下一档还差 N 秒」每行数字都在变，shape 相同但真刷屏不成立，
        trend=down 说明它在按秒推进，属于正常等待，不该判空转。
    idle_min：距最后一次写入的分钟数，抓「一条都不打」的真卡死。
    """
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read().splitlines()
    except OSError:
        return {}
    tail = [line for line in raw if line.strip()][-STALL_WINDOW:]
    keep, shape, numbers = [], [], []
    for line in tail:
        text = _clean(line)
        if not text:
            continue
        keep.append(text)
        shape.append(re.sub(r"\d+", "#", text))
        numbers.append([float(x) for x in re.findall(r"\d+", text)])
    if not shape:
        return {}
    repeat, sample = _top(keep)
    shape_repeat, shape_sample = _top(shape)
    seq = [numbers[i] for i, item in enumerate(shape) if item == shape_sample]
    signals = {
        "repeat": repeat, "window": len(keep), "sample": sample[:60],
        "shape_repeat": shape_repeat, "shape_sample": shape_sample[:60],
        "trend": _trend(seq),
    }
    try:
        signals["idle_min"] = round((time.time() - os.path.getmtime(path)) / 60.0, 1)
    except OSError:
        signals["idle_min"] = None
    return signals


def evaluate(elapsed, limit, hard_cap, signals):
    """四条判据 + 一条区分：推进中的超阈值只算"软超限"，不杀。

    优先级：刷屏 stall > 日志静默 idle > 超硬顶 hard_cap > 超阈值 overtime。
    其中 overtime 若日志仍在更新（静默 <= PROGRESS_IDLE_MIN 且不是刷屏），
    只标记 over_soft，由调用方决定是否仅告警——这类任务通常只是跑得久，
    一刀切会白白杀掉正在干活的进程（2026-12-30 真实踩坑：5 次强停全是这种）。
    """
    repeat = int(signals.get("repeat") or 0)
    window = int(signals.get("window") or 0)
    shape_repeat = int(signals.get("shape_repeat") or 0)
    idle_min = signals.get("idle_min")
    spin = bool(window) and repeat >= STALL_REPEAT and elapsed >= STALL_MIN_ELAPSED
    idle = idle_min is not None and idle_min >= IDLE_MIN and elapsed >= IDLE_MIN
    hard = elapsed >= hard_cap
    overtime = elapsed >= limit
    progressing = (idle_min is not None) and idle_min <= PROGRESS_IDLE_MIN and not spin
    waiting = (not spin) and shape_repeat >= STALL_REPEAT
    over_soft = overtime and progressing and not (spin or idle or hard)
    if spin:
        reason = "stall"
    elif idle:
        reason = "idle"
    elif hard:
        reason = "hard_cap"
    elif overtime and not progressing:
        reason = "overtime"
    else:
        reason = ""
    return reason, {
        "spin": spin, "idle": idle, "hard": hard, "overtime": overtime,
        "progressing": progressing, "over_soft": over_soft, "waiting": waiting,
    }


def record_killed(items):
    """强停的任务日志里没有「失败 ❌」，不登记就没人补跑。"""
    if not items:
        return
    day = datetime.datetime.now(BJ).strftime("%Y-%m-%d")
    data = {"date": day, "killed": []}
    try:
        with open(KILLED_PENDING, encoding="utf-8") as fh:
            old = json.load(fh)
        if isinstance(old, dict) and old.get("date") == day:
            data["killed"] = old.get("killed") or []
    except (OSError, ValueError):
        pass
    seen = {str(entry.get("id")) for entry in data["killed"]}
    pending = []
    for item in items:
        if str(item.get("id")) in seen:
            continue
        if str(item.get("profile") or "") == LONG_WAIT_PROFILE:
            continue
        pending.append({
            "id": item.get("id"), "name": item.get("name"), "time": now_text(),
            "reason": item.get("reason"), "elapsed_min": item.get("elapsed_min"),
            "log": item.get("log"),
        })
    if not pending:
        return
    data["killed"].extend(pending)
    tmp_path = KILLED_PENDING + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp_path, 0o644)
    except OSError:
        pass
    os.replace(tmp_path, KILLED_PENDING)


def main():
    parser = argparse.ArgumentParser(description="JDOOK 任务运行超时看门狗")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不停止")
    parser.add_argument("--default-limit", type=int, default=DEFAULT_LIMIT_MIN, help="全局阈值（分钟）")
    parser.add_argument("--max-dry", action="store_true", help="配合 --default-limit 做阈值演练")
    args = parser.parse_args()

    lock_handle = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("已有看门狗在运行，退出。", flush=True)
        return 0

    token = ql_token()
    table = limits()
    policy = policies()
    now = datetime.datetime.now(BJ)
    running = []
    for cron in list_crons(token):
        if cron.get("status") != 0:
            continue
        if JDOOK_MARK not in str(cron.get("command") or ""):
            continue
        started, path = current_run(cron)
        if not started:
            # 刚启动、还没写出日志文件时，用 last_execution_time 兜底；
            # 同时这也能抓到「进程已死但青龙 status 卡在 0」的假运行。
            raw_ts = cron.get("last_execution_time") or 0
            try:
                started = datetime.datetime.fromtimestamp(float(raw_ts), BJ)
            except (TypeError, ValueError, OSError):
                continue
            path = None
        elapsed = (now - started).total_seconds() / 60.0
        cid = str(cron.get("id"))
        conf = policy.get(cid) or {}
        profile = str(conf.get("profile") or "")
        try:
            limit = int(conf.get("limit_min") or table.get(cid, args.default_limit))
        except (TypeError, ValueError):
            limit = int(table.get(cid, args.default_limit))
        try:
            hard_cap = int(conf.get("hard_cap_min") or HARD_LIMIT_MIN)
        except (TypeError, ValueError):
            hard_cap = HARD_LIMIT_MIN
        signals = log_signals(path)
        reason, flags = evaluate(elapsed, limit, hard_cap, signals)
        repeat = int(signals.get("repeat") or 0)
        window = int(signals.get("window") or 0)
        shape_repeat = int(signals.get("shape_repeat") or 0)
        idle_min = signals.get("idle_min")
        running.append({
            "id": cron.get("id"), "name": cron.get("name"), "started": started.strftime("%Y-%m-%d %H:%M:%S"),
            "elapsed_min": round(elapsed, 1), "limit_min": limit, "hard_cap_min": hard_cap,
            "profile": profile, "over": bool(reason), "reason": reason,
            "log": os.path.basename(path) if path else "",
            "log_idle_min": idle_min,
            "stall_repeat": repeat, "stall_window": window, "stall_sample": signals.get("sample") or "",
            "shape_repeat": shape_repeat, "shape_sample": signals.get("shape_sample") or "",
            "trend": signals.get("trend") or "", "waiting": flags["waiting"],
            "progressing": flags.get("progressing", False), "over_soft": flags.get("over_soft", False),
        })

    if not running:
        log("[%s] 没有运行中的 JDOOK 任务。" % now_text())
        state = {"checked_at": now_text(), "running": [], "stopped": [], "dry_run": bool(args.dry_run or args.max_dry)}
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_FILE)
        return 0

    log("[%s] 运行中 %d 个：" % (now_text(), len(running)))
    for item in running:
        extra = ""
        if item.get("stall_window"):
            extra = "，尾部 %d 行里原样重复 %d 次" % (item["stall_window"], item["stall_repeat"])
        if item.get("waiting"):
            extra += "，数秒等待中（同句式 %d 行，数值 %s）" % (
                item["shape_repeat"], item["trend"] or "?")
        if item.get("log_idle_min") is not None:
            extra += "，日志静默 %s 分钟" % item["log_idle_min"]
        if item.get("profile"):
            extra += "，策略 %s" % item["profile"]
        if item.get("over_soft"):
            extra += "，超阈值但仍在推进（不杀）"
        flag = {"stall": " ⚠️ 刷屏", "idle": " ⚠️ 日志静默",
                "hard_cap": " ⚠️ 超硬顶", "overtime": " ⚠️ 超阈值"}.get(item["reason"], "")
        log("  %-4s %-14s 已跑 %5.1f 分钟（阈值 %d / 硬顶 %d）%s%s" % (
            item["id"], item["name"], item["elapsed_min"], item["limit_min"],
            item["hard_cap_min"], flag, extra))

    stopped = []
    for item in running:
        if not item["over"]:
            continue
        if args.dry_run or args.max_dry:
            log("  [dry-run] 本该停止 %s（%s，%.1f 分钟）" % (item["name"], item["id"], item["elapsed_min"]))
            continue
        try:
            api("PUT", "/open/crons/stop", token, [int(item["id"])])
            stopped.append(item)
            log("  🛑 已停止 %s（%s），运行 %.1f 分钟，阈值 %d，原因 %s" % (
                item["name"], item["id"], item["elapsed_min"], item["limit_min"], item["reason"]))
        except Exception as exc:
            log("  停止 %s 失败: %s" % (item["id"], exc))

    if stopped:
        manual_only = [s for s in stopped if str(s.get("profile") or "") == LONG_WAIT_PROFILE]
        record_killed([s for s in stopped if str(s.get("profile") or "") != LONG_WAIT_PROFILE])
        body = "\n".join("· %s（%s）跑了 %.1f 分钟，阈值 %d 分钟，原因 %s" % (
            s["name"], s["id"], s["elapsed_min"], s["limit_min"], s["reason"]) for s in stopped)
        body += "\n\n非长期任务已登记到 jdook_killed_pending.json，本轮会自动补跑。"
        if manual_only:
            body += "\n长期任务（long_wait）不自动补跑：%s" % "、".join(
                "%s(%s)" % (s["name"], s["id"]) for s in manual_only)
        push_message("JDOOK 任务已强制停止", body)
        with open(HISTORY_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": now_text(), "stopped": stopped}, ensure_ascii=False) + "\n")

    state = {"checked_at": now_text(), "running": running, "stopped": stopped,
             "dry_run": bool(args.dry_run or args.max_dry)}
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o644)
    except OSError:
        pass
    os.replace(tmp, STATE_FILE)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("看门狗异常: %s" % exc, file=sys.stderr, flush=True)
        sys.exit(1)
