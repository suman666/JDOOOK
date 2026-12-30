#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙端 DROOK 失败补跑器：自动巡检、Cookie 止损、进度推送与历史。"""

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
JDOOK_MARK = "suman666_JDOOOK_main"
BJ = datetime.timezone(datetime.timedelta(hours=8))
LOCK_PATH = "/tmp/jdook_rerun_failed.lock"
PROGRESS_FILE = "/ql/data/jdook_rerun_progress.json"
HISTORY_FILE = "/ql/data/jdook_rerun_history.jsonl"
ATTEMPTS_FILE = "/ql/data/jdook_rerun_attempts.json"
KILLED_PENDING = "/ql/data/jdook_killed_pending.json"
LIMITS_FILE = "/ql/data/jdook_task_limits.json"
GUARD_STATE = "/ql/data/jd_cookie_notify_state.json"
GUARD_FRESH_MIN = 90
WXPUSHER_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"
# 脚本自身退出码 0，但日志里出现这些文案时，说明某个子任务失败了；
# 挑“临时性”的几条作为补跑候选，永久性的（如“领取次数不足”）不重试，免得白烧配额。
TRANSIENT_PATTERNS = (
    "当前参与人数过多",
    "请稍后重试",
    "打开页面后仍未完成",
    "领取任务失败: code=1",
    "网络异常",
    "请求超时",
)

AUTH_FAIL_PATTERNS = (
    "Cookie 已失效",
    "Cookie失效",
    "Cookie 过期",
    "Cookie过期",
    "登录已失效",
    "登录失效",
    "登录已过期",
    "登录过期",
    "请重新登录",
    "请先登录",
    "请重新获取",
    "账号已禁用",
    "账号已被禁用",
    "thor失效",
    "thor 失效",
    "thor 已失效",
    "网页Cookie失效",
    "网页 Cookie 失效",
)
UA = (
    "jdapp;android;13.2.6;;;M/5.0;appBuild/103160;ef/1;"
    "ep/%7B%22hdid%22%3A%22JM9F1ywUPwflvMIpYPowVerfc12A%22%2C%22version%22%3A%2213.2.6%22"
    "%2C%22build%22%3A%22103160%22%7D;Mozilla/5.0"
)


def now_text():
    return datetime.datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")


def today_text():
    return datetime.datetime.now(BJ).strftime("%Y-%m-%d")


def ql_token():
    cid = os.environ.get("QL_CLIENT_ID", "").strip()
    sec = os.environ.get("QL_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        raise RuntimeError("缺少 QL_CLIENT_ID / QL_CLIENT_SECRET")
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
        BASE_URL + path,
        data=payload,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method=method,
    )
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


def get_cron(token, tid):
    for cron in list_crons(token):
        try:
            if int(cron.get("id")) == int(tid):
                return cron
        except (TypeError, ValueError):
            continue
    return None


def latest_log(cron, day):
    log_name = str(cron.get("log_name") or "").strip()
    if not log_name:
        return None
    files = sorted(glob.glob(os.path.join(LOG_ROOT, log_name, day + "-*.log")))
    return files[-1] if files else None


def is_failed_log(path, include_partial=False):
    """判断这条日志是否值得补跑。

    返回 (bool, reason)。青龙级失败（脚本非 0 退出）标记是「失败 ❌」；
    脚本内子任务失败不会改变退出码，只能靠文案识别，且只挑临时性原因。
    """
    try:
        text = open(path, "r", encoding="utf-8", errors="replace").read()[-4000:]
    except OSError:
        return False, ""
    if "失败 ❌" in text:
        return True, "青龙失败标记"
    if not include_partial:
        return False, ""
    for pattern in TRANSIENT_PATTERNS:
        if pattern in text:
            return True, pattern
    return False, ""


def failed_tasks(token, include_partial=False):
    day = today_text()
    tasks = []
    for cron in list_crons(token):
        if cron.get("isDisabled"):
            continue
        if JDOOK_MARK not in str(cron.get("command") or ""):
            continue
        path = latest_log(cron, day)
        if not path:
            continue
        retry, reason = is_failed_log(path, include_partial)
        if retry:
            item = dict(cron)
            item["_retry_reason"] = reason
            tasks.append(item)
    tasks.sort(key=lambda c: (c.get("last_execution_time") or 0, c.get("id") or 0))
    return tasks


def _match_field(expr, value, lo, hi):
    for part in str(expr).split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            try:
                step = int(st)
            except ValueError:
                step = 1
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            try:
                a, b = part.split("-", 1)
                start, end = int(a), int(b)
            except ValueError:
                continue
        else:
            try:
                start = end = int(part)
            except ValueError:
                continue
        if start <= value <= end and (value - start) % max(1, step) == 0:
            return True
    return False


def cron_slots_today(schedule, today):
    parts = str(schedule or "").split()
    if len(parts) == 6:
        parts = parts[1:]
    if len(parts) != 5:
        return []
    mi, ho, dom, mon, dow = parts
    weekday = (today.weekday() + 1) % 7
    dom_ok = True if dom == "*" else _match_field(dom, today.day, 1, 31)
    mon_ok = True if mon == "*" else _match_field(mon, today.month, 1, 12)
    dow_ok = True if dow == "*" else _match_field(dow, weekday, 0, 7)
    if dom != "*" and dow != "*":
        day_ok = dom_ok or dow_ok
    else:
        day_ok = dom_ok and dow_ok
    if not (day_ok and mon_ok):
        return []
    slots = []
    for hour in range(24):
        if not _match_field(ho, hour, 0, 23):
            continue
        for minute in range(60):
            if _match_field(mi, minute, 0, 59):
                slots.append(datetime.datetime(today.year, today.month, today.day,
                                               hour, minute, tzinfo=BJ))
    return slots


def task_log_times(cron, day):
    log_name = str(cron.get("log_name") or "").strip()
    if not log_name:
        return []
    files = glob.glob(os.path.join(LOG_ROOT, log_name, day + "-*.log"))
    times = []
    for path in files:
        base = os.path.basename(path)
        matched = re.match(re.escape(day) + r"-(\d\d)-(\d\d)-(\d\d)", base)
        if matched:
            try:
                times.append(datetime.datetime(
                    int(day[0:4]), int(day[5:7]), int(day[8:10]),
                    int(matched.group(1)), int(matched.group(2)), int(matched.group(3)),
                    tzinfo=BJ))
                continue
            except ValueError:
                pass
        try:
            times.append(datetime.datetime.fromtimestamp(os.path.getmtime(path), BJ))
        except OSError:
            continue
    return sorted(times)


def killed_tasks(token):
    """看门狗强停的任务。它们的日志里没有「失败 ❌」，不认这份清单就永远补不到。"""
    day = today_text()
    try:
        with open(KILLED_PENDING, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("date") != day:
        return []
    by_id = {}
    for cron in list_crons(token):
        if cron.get("id") is None:
            continue
        try:
            by_id[int(cron.get("id"))] = cron
        except (TypeError, ValueError):
            continue
    out = []
    for entry in data.get("killed") or []:
        try:
            tid = int(entry.get("id"))
        except (TypeError, ValueError):
            continue
        cron = by_id.get(tid)
        if not cron or cron.get("isDisabled"):
            continue
        log_name = str(cron.get("log_name") or "").strip()
        killed_at = str(entry.get("time") or "")
        if log_name and killed_at:
            files = sorted(glob.glob(os.path.join(LOG_ROOT, log_name, day + "-*.log")))
            if files:
                matched = re.match(re.escape(day) + r"-(\d\d)-(\d\d)-(\d\d)", os.path.basename(files[-1]))
                if matched:
                    log_start = "%s %02d:%02d:%02d" % (day, *[int(x) for x in matched.groups()])
                    if log_start >= killed_at:
                        continue
        item = dict(cron)
        item["_retry_reason"] = "watchdog_killed"
        out.append(item)
    return out


def missed_tasks(token, grace_minutes=10):
    now = datetime.datetime.now(BJ)
    day = today_text()
    due_before = now - datetime.timedelta(minutes=grace_minutes)
    tasks = []
    for cron in list_crons(token):
        if cron.get("isDisabled"):
            continue
        if JDOOK_MARK not in str(cron.get("command") or ""):
            continue
        slots = [s for s in cron_slots_today(cron.get("schedule"), now.date())
                 if s <= due_before]
        if not slots:
            continue
        log_times = task_log_times(cron, day)
        unsatisfied = [s for s in slots if not any(t >= s for t in log_times)]
        if unsatisfied:
            tasks.append(cron)
    tasks.sort(key=lambda c: (c.get("last_execution_time") or 0, c.get("id") or 0))
    return tasks


def write_progress(progress):
    progress["updated_at"] = now_text()
    tmp_path = PROGRESS_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(progress, handle, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp_path, 0o644)
    except OSError:
        pass
    os.replace(tmp_path, PROGRESS_FILE)


def append_history(progress, event):
    record = dict(progress)
    record["event"] = event
    record["history_time"] = now_text()
    try:
        with open(HISTORY_FILE, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        print("写进度历史失败: %s" % type(exc).__name__, flush=True)


def push_message(summary, content):
    spt = (os.environ.get("WXPUSHER_SPT") or os.environ.get("WXPUSHER_SPT_LIST") or "").strip()
    spt = spt.split(",")[0].strip()
    if not spt:
        print("WxPusher SPT 未配置，跳过进度推送。", flush=True)
        return False
    body = {
        "spt": spt,
        "summary": str(summary)[:100],
        "content": str(content),
        "contentType": 3,
    }
    request = urllib.request.Request(
        WXPUSHER_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "JDOOK-Rerun/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        code = data.get("code")
        if code not in (1000, "1000"):
            print("WxPusher 推送失败: %s %s" % (code, data.get("msg") or ""), flush=True)
            return False
        return True
    except Exception as exc:
        print("WxPusher 推送失败: %s" % type(exc).__name__, flush=True)
        return False


def guard_state_status():
    """优先用 Cookie 守护(330)的确认结论。
    守护要连续 2 次探测失效才会把它写进 main_bad，所以单次抖动不会把补跑锁死；
    顺带省掉这里每 5 分钟一次的外部探测请求。"""
    try:
        with open(GUARD_STATE, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    raw_time = str(state.get("checked_at") or "")
    try:
        checked = datetime.datetime.strptime(raw_time, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJ)
    except ValueError:
        return None
    age = (datetime.datetime.now(BJ) - checked).total_seconds() / 60.0
    if age > GUARD_FRESH_MIN:
        return None
    bad = state.get("main_bad") or []
    if bad:
        return "invalid", "守护(330)于 %s 确认失效: %s" % (raw_time, "、".join([str(x) for x in bad]))
    pins = state.get("main_pins") or []
    return "valid", "守护(330)于 %s 复验正常（%d 个账号）" % (raw_time, len(pins))


def cookie_status():
    fresh = guard_state_status()
    if fresh:
        return fresh
    raw = os.environ.get("JD_COOKIE", "")
    accounts = []
    for chunk in re.split(r"[&\r\n]+|(?<=;)(?=pt_key=)", raw or "", flags=re.I):
        key = re.search(r"pt_key=([^;\s&]+)", chunk, flags=re.I)
        pin = re.search(r"pt_pin=([^;\s&]+)", chunk, flags=re.I)
        if key and pin:
            accounts.append((key.group(1), urllib.parse.unquote(pin.group(1))))
    if not accounts:
        return "invalid", "未找到 JD_COOKIE pt_key/pt_pin"
    invalid = []
    unknown = []
    valid = []
    for key, pin in accounts:
        req = urllib.request.Request(
            "https://plogin.m.jd.com/cgi-bin/ml/islogin",
            headers={
                "Cookie": "pt_key=%s;pt_pin=%s;" % (key, pin),
                "User-Agent": UA,
                "Referer": "https://plogin.m.jd.com/",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                text = resp.read().decode("utf-8", "replace")
        except Exception as exc:
            unknown.append("%s(%s)" % (pin, type(exc).__name__))
            continue
        if '"islogin":"1"' in text:
            valid.append(pin)
        elif '"islogin":"0"' in text:
            invalid.append(pin)
        else:
            unknown.append("%s(%s)" % (pin, text[:40]))
    if invalid:
        return "invalid", "无效账号: %s；有效: %s；未知: %s" % (
            "、".join(invalid), "、".join(valid) or "无", "、".join(unknown) or "无")
    if unknown:
        return "unknown", "未知: %s；有效: %s" % ("、".join(unknown), "、".join(valid) or "无")
    return "valid", "%d 个账号" % len(valid)


def load_attempts():
    day = today_text()
    try:
        with open(ATTEMPTS_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict) or data.get("date") != day:
        return {"date": day, "counts": {}}
    if not isinstance(data.get("counts"), dict):
        data["counts"] = {}
    return data


def save_attempts(data):
    tmp_path = ATTEMPTS_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp_path, 0o644)
    except OSError:
        pass
    os.replace(tmp_path, ATTEMPTS_FILE)


def task_policies():
    """看门狗阈值表里的每任务策略：{"170": {"profile": "long_wait", "hard_cap_min": 360}}。"""
    try:
        with open(LIMITS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    profiles = (data or {}).get("task_profiles") or {}
    return profiles if isinstance(profiles, dict) else {}


def task_limits():
    """看门狗阈值表里的 limits_min：{"152": 90, ...}（分钟）。"""
    try:
        with open(LIMITS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    limits = (data or {}).get("limits_min") or {}
    return limits if isinstance(limits, dict) else {}


def long_wait_ids():
    """长期任务（profile=long_wait）：长跑是常态。

    它们既不该让「当前有任务在跑」把自动补跑整轮挡住，也不该进自动补跑队列
    —— 跑几小时的任务被强停后重跑一遍，等于把同样的时间再烧一次。
    """
    out = set()
    for key, value in task_policies().items():
        if isinstance(value, dict) and str(value.get("profile") or "") == "long_wait":
            out.add(str(key))
    return out


def running_jd_tasks(token, ignore_long_wait=False):
    skip = long_wait_ids() if ignore_long_wait else set()
    names = []
    for cron in list_crons(token):
        if cron.get("status") != 0 or JDOOK_MARK not in str(cron.get("command") or ""):
            continue
        if str(cron.get("id")) in skip:
            continue
        names.append(str(cron.get("name") or cron.get("id")))
    return names


def wait_idle(token, timeout=3600):
    start = time.time()
    while time.time() - start < timeout:
        names = running_jd_tasks(token, ignore_long_wait=True)
        if not names:
            return True
        print("等待其他 JDOOK 任务结束: %s" % ", ".join(names[:3]), flush=True)
        time.sleep(10)
    return False


def find_auth_failure(text):
    for pattern in AUTH_FAIL_PATTERNS:
        if pattern in text:
            return pattern
    return ""


def run_one(token, cron, run_timeout=1800):
    tid = int(cron["id"])
    name = str(cron.get("name") or tid)
    current = get_cron(token, tid) or {}
    before_exec = current.get("last_execution_time")
    print("[%s] 触发 %s (id=%s)" % (datetime.datetime.now(BJ).strftime("%H:%M:%S"), name, tid), flush=True)
    api("PUT", "/open/crons/run", token, [tid])
    t0 = time.time()
    started = False
    deadline = t0 + max(60, int(run_timeout))
    while time.time() < deadline:
        time.sleep(5)
        current = get_cron(token, tid) or {}
        if current.get("status") == 0:
            started = True
        if current.get("last_execution_time") and current.get("last_execution_time") != before_exec:
            started = True
        if started and current.get("status") != 0:
            break
    else:
        print("%s 等待超时（%s 秒），强制停止并跳过" % (name, int(run_timeout)), flush=True)
        try:
            api("PUT", "/open/crons/stop", token, [tid])
        except Exception as exc:
            print("  停止 %s 失败: %s" % (tid, exc), flush=True)
        return False, {
            "timeout": True,
            "auth_failed": False,
            "auth_reason": "",
            "detail": "超过 %s 秒未结束，已强制停止（防止卡死任务占住补跑锁）" % int(run_timeout),
        }
    log = ""
    try:
        log = api("GET", "/open/crons/%s/log" % tid, token) or ""
    except Exception:
        pass
    if isinstance(log, dict):
        log = json.dumps(log, ensure_ascii=False)
    clean = re.sub(r"\x1b\[[0-9;]*m", "", str(log))
    ok = "完成 ✅" in clean
    auth_reason = "" if ok else find_auth_failure(clean)
    detail = ""
    lines = [line.strip() for line in clean.splitlines() if line.strip()]
    if auth_reason:
        hit = next((line for line in lines if auth_reason in line), auth_reason)
        detail = hit[:240]
    elif not ok and lines:
        detail = lines[-1][:240]
    print("%s → %s" % (name, "完成 ✅" if ok else "失败 ❌"), flush=True)
    return ok, {
        "timeout": False,
        "auth_failed": bool(auth_reason),
        "auth_reason": auth_reason,
        "detail": detail,
    }


def main():
    parser = argparse.ArgumentParser(description="青龙端串行补跑今日最新失败的 JDOOK 任务")
    parser.add_argument("ids", nargs="*", type=int, help="只补跑这些 cron id（不填则自动找今日最新失败任务）")
    parser.add_argument("--dry-run", action="store_true", help="只列出待补跑任务，不执行")
    parser.add_argument("--skip-cookie-check", action="store_true", help="不检查 JD_COOKIE 有效性")
    parser.add_argument("--auto", action="store_true", help="自动巡检模式：只在 Cookie 有效且当前无任务运行时启动")
    parser.add_argument("--push-mode", choices=("auto", "each", "batch"), default="auto",
                        help="成功任务推送方式；失败任务始终即时推送")
    parser.add_argument("--include-partial", action="store_true",
                        help="把脚本内子任务失败（临时性文案）也算作补跑候选；默认关闭，避免白烧配额")
    parser.add_argument("--run-timeout", type=int, default=1800,
                        help="单个任务最多等待秒数，超时强制停止（默认 1800，防止挂死任务占住补跑锁）")
    parser.add_argument("--max-auto-attempts", type=int, default=2,
                        help="自动模式每个任务每天最多尝试次数（仅计算非 Cookie 失败的自动尝试）")
    args = parser.parse_args()
    auto_mode = bool(args.auto and not args.ids)

    lock_handle = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("已有补跑进程正在运行，退出。", flush=True)
        return 0 if auto_mode else 3
    lock_handle.seek(0)
    lock_handle.truncate()
    lock_handle.write(str(os.getpid()))
    lock_handle.flush()

    token = ql_token()
    if args.ids:
        crons = list_crons(token)
        by_id = {int(c.get("id")): c for c in crons}
        tasks = [by_id[i] for i in args.ids if i in by_id]
        missing = [i for i in args.ids if i not in by_id]
        if missing:
            print("找不到 id: %s" % missing, flush=True)
    else:
        tasks = list(failed_tasks(token, args.include_partial))
        if auto_mode:
            missed = missed_tasks(token)
            seen = {int(t.get("id")) for t in tasks}
            added = []
            for task in missed:
                tid = int(task.get("id"))
                if tid in seen:
                    continue
                seen.add(tid)
                added.append(task)
            if added:
                print("今日错过 %s 个: %s" % (
                    len(added), ", ".join(str(t.get("name") or t.get("id")) for t in added)),
                    flush=True)
                tasks.extend(added)
            killed = killed_tasks(token)
            seen_after = set()
            for task in tasks:
                try:
                    seen_after.add(int(task.get("id")))
                except (TypeError, ValueError):
                    continue
            kadded = []
            for task in killed:
                try:
                    if int(task.get("id")) in seen_after:
                        continue
                except (TypeError, ValueError):
                    pass
                kadded.append(task)
            if kadded:
                print("看门狗强停 %s 个: %s" % (
                    len(kadded), ", ".join(str(t.get("name") or t.get("id")) for t in kadded)),
                    flush=True)
                tasks.extend(kadded)

    if auto_mode:
        pinned = long_wait_ids()
        if pinned:
            skipped_long = [t for t in tasks if str(t.get("id")) in pinned]
            if skipped_long:
                print("长期任务（long_wait）不进自动补跑: %s（需要时手动 rerun_jd_failed.py %s）" % (
                    "、".join(str(t.get("name") or t.get("id")) for t in skipped_long),
                    " ".join(str(t.get("id")) for t in skipped_long)), flush=True)
            tasks = [t for t in tasks if str(t.get("id")) not in pinned]

    if not tasks:
        print("没有待补跑的失败或错过任务。", flush=True)
        return 0
    print("待补跑 %s 个: %s" % (
        len(tasks),
        ", ".join(("%s(%s)" % (t.get("name") or t.get("id"), t.get("_retry_reason"))
                  if t.get("_retry_reason") else str(t.get("name") or t.get("id"))) for t in tasks)),
        flush=True)
    if args.dry_run:
        return 0

    attempts = load_attempts()
    skipped = []
    if auto_mode:
        running = running_jd_tasks(token, ignore_long_wait=True)
        if running:
            print("当前有 JDOOK 任务运行，自动补跑本轮跳过: %s" % ", ".join(running[:3]), flush=True)
            return 0
        if not args.skip_cookie_check:
            status, detail = cookie_status()
            if status != "valid":
                print("JD_COOKIE 状态=%s（%s），自动补跑跳过。健康守护会处理告警。" % (status, detail), flush=True)
                return 0
        max_attempts = max(0, int(args.max_auto_attempts))
        kept = []
        for task in tasks:
            count = int((attempts.get("counts") or {}).get(str(task.get("id")), 0))
            if count >= max_attempts:
                skipped.append(str(task.get("name") or task.get("id")))
            else:
                kept.append(task)
        if skipped:
            print("因达到自动重试上限跳过: %s" % "、".join(skipped), flush=True)
        tasks = kept
        if not tasks:
            print("所有失败任务均达到自动重试上限。", flush=True)
            return 0
    else:
        if not args.skip_cookie_check:
            status, detail = cookie_status()
            if status == "invalid":
                print("JD_COOKIE 当前无效，跳过补跑。", flush=True)
                names = [str(t.get("name") or t.get("id")) for t in tasks]
                blocked = {
                    "run_id": int(time.time()),
                    "mode": "manual",
                    "push_mode": args.push_mode,
                    "state": "blocked",
                    "started_at": now_text(),
                    "updated_at": now_text(),
                    "finished_at": None,
                    "total": len(tasks),
                    "completed": 0,
                    "success": 0,
                    "failed": 0,
                    "current": "",
                    "current_id": None,
                    "remaining": names,
                    "last_result": "JD_COOKIE 无效，跳过补跑",
                }
                write_progress(blocked)
                append_history(blocked, "blocked")
                push_message("JDOOK 补跑未执行", "JD_COOKIE 当前无效，需要先刷新 Cookie。")
                return 2
            if status == "unknown":
                print("JD_COOKIE 有效性暂不可确认（%s），继续尝试。" % detail, flush=True)

    names = [str(t.get("name") or t.get("id")) for t in tasks]
    progress = {
        "run_id": int(time.time()),
        "mode": "auto" if auto_mode else "manual",
        "push_mode": args.push_mode,
        "state": "running",
        "started_at": now_text(),
        "updated_at": now_text(),
        "finished_at": None,
        "total": len(tasks),
        "completed": 0,
        "success": 0,
        "failed": 0,
        "current": "",
        "current_id": None,
        "remaining": names,
        "skipped_by_retry_limit": skipped,
        "last_result": "",
    }
    write_progress(progress)
    append_history(progress, "start")
    start_content = "共 %s 个任务：%s" % (len(tasks), "、".join(names))
    if skipped:
        start_content += "\n因自动重试上限跳过：%s" % "、".join(skipped)
    push_message("JDOOK 补跑开始", start_content)

    if args.push_mode == "each":
        per_task_success = True
    elif args.push_mode == "batch":
        per_task_success = False
    else:
        per_task_success = len(tasks) <= 8
    pending_success = []
    last_batch_ts = time.time()
    success = 0
    failed = 0

    for index, task in enumerate(tasks, 1):
        tid = int(task.get("id"))
        name = str(task.get("name") or tid)
        if not wait_idle(token):
            print("一直有其他任务在运行，停止。", flush=True)
            progress.update(state="error", current="", current_id=None,
                            last_result="等待其他任务结束超时")
            write_progress(progress)
            append_history(progress, "error")
            push_message("JDOOK 补跑异常", "等待其他任务结束超时，补跑已停止。")
            return 4
        if not args.skip_cookie_check:
            status, detail = cookie_status()
            if status == "invalid":
                print("JD_COOKIE 已失效，停止补跑。", flush=True)
                progress.update(state="blocked", current=name, current_id=tid,
                                remaining=names[index - 1:],
                                last_result="JD_COOKIE 无效：%s" % detail)
                write_progress(progress)
                append_history(progress, "blocked")
                push_message("JDOOK Cookie 失效，补跑停止",
                             "准备执行 %s 时检测到 JD_COOKIE 已失效，剩余 %s 个任务未触发。请刷新 Cookie。" % (
                                 name, len(tasks) - index + 1))
                return 2
            if status == "unknown":
                print("JD_COOKIE 有效性暂不可确认（%s），继续尝试。" % detail, flush=True)
        token = ql_token()
        progress.update(current=name, current_id=tid, remaining=names[index - 1:])
        write_progress(progress)
        print("[%s/%s]" % (index, len(tasks)), end=" ", flush=True)
        conf = task_policies().get(str(tid))
        conf = conf if isinstance(conf, dict) else {}
        run_timeout = int(args.run_timeout)
        limits = task_limits()
        try:
            task_limit = int(limits.get(str(tid)) or 0)
        except (TypeError, ValueError):
            task_limit = 0
        # 单任务超时跟随看门狗阈值：否则 30 分钟会把 60-90 分钟的正常长跑砍断
        if task_limit:
            run_timeout = max(run_timeout, task_limit * 60 + 120)
        if str(conf.get("profile") or "") == "long_wait":
            run_timeout = max(run_timeout, int(conf.get("hard_cap_min") or 0) * 60)
        ok, info = run_one(token, task, run_timeout)
        if ok:
            success += 1
            counts = attempts.setdefault("counts", {})
            if counts.pop(str(tid), None) is not None:
                save_attempts(attempts)
        else:
            failed += 1
            if info.get("auth_failed"):
                progress.update(
                    completed=index,
                    success=success,
                    failed=failed,
                    state="blocked",
                    current="",
                    current_id=None,
                    remaining=names[index:],
                    last_result="%s → Cookie/登录失效" % name,
                )
                write_progress(progress)
                append_history(progress, "blocked")
                prefix = ""
                if pending_success:
                    prefix = "刚刚完成：%s。\n" % "、".join(pending_success)
                    pending_success = []
                push_message(
                    "JDOOK Cookie 失效，补跑停止",
                    prefix + "任务：%s\n原因：%s\n已停止，剩余 %s 个任务未触发。请刷新 Cookie。" % (
                        name, info.get("detail") or info.get("auth_reason") or "登录失效", len(tasks) - index),
                )
                return 2
            if auto_mode:
                counts = attempts.setdefault("counts", {})
                counts[str(tid)] = int(counts.get(str(tid), 0)) + 1
                save_attempts(attempts)

        progress.update(
            completed=index,
            success=success,
            failed=failed,
            current="",
            current_id=None,
            remaining=names[index:],
            last_result="%s → %s" % (name, "完成 ✅" if ok else "失败 ❌"),
        )
        write_progress(progress)

        if ok:
            if per_task_success:
                remaining = "剩余：%s" % "、".join(names[index:]) if names[index:] else "全部任务已处理。"
                push_message(
                    "[%s/%s] %s 完成" % (index, len(tasks), name),
                    "已完成 %s/%s，成功 %s，失败 %s。%s" % (
                        index, len(tasks), success, failed, remaining),
                )
            else:
                pending_success.append(name)
                due = (len(pending_success) >= 3 or time.time() - last_batch_ts >= 600
                       or index == len(tasks))
                if due:
                    content = "最近完成 %s 个：%s\n进度 %s/%s，成功 %s，失败 %s。" % (
                        len(pending_success), "、".join(pending_success),
                        index, len(tasks), success, failed)
                    if names[index:]:
                        content += "\n剩余：%s" % "、".join(names[index:])
                    else:
                        content += "\n全部任务已处理。"
                    push_message("JDOOK 补跑进度 %s/%s" % (index, len(tasks)), content)
                    pending_success = []
                    last_batch_ts = time.time()
        else:
            prefix = ""
            if pending_success:
                prefix = "刚刚完成：%s。\n" % "、".join(pending_success)
                pending_success = []
            content = prefix + "任务失败 ❌：%s\n原因：%s\n进度 %s/%s，成功 %s，失败 %s。" % (
                name, info.get("detail") or "任务返回失败",
                index, len(tasks), success, failed)
            if names[index:]:
                content += "\n剩余：%s" % "、".join(names[index:])
            push_message("[%s/%s] %s 失败" % (index, len(tasks), name), content)

    progress.update(state="done", finished_at=now_text(), current="",
                    current_id=None, remaining=[])
    write_progress(progress)
    append_history(progress, "finish")
    print("补跑结束。", flush=True)
    push_message("JDOOK 补跑完成", "共 %s 个，成功 %s，失败 %s。" % (len(tasks), success, failed))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("补跑失败: %s" % exc, file=sys.stderr, flush=True)
        sys.exit(1)
