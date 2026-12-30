#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JDOOOK 只读收益面板：读取 JDOOOK cache + 青龙任务库/日志，生成静态数据和加密页面。"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import glob
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent
BJ = timezone(timedelta(hours=8))
METRICS = ("beans", "red", "water", "harvest", "points")
KDF_ITERATIONS = 120000
MAX_PAYLOAD_DAYS = 90
HISTORY_DAYS = 180
MAX_LOGS = 80
LOG_TAIL = 3000
META_TASK_KEYWORDS = ("一键完成", "统计", "收益面板", "修复", "安装")


def _bj_now():
    return datetime.now(BJ)


def _env_path(name, default):
    value = os.environ.get(name, "").strip()
    return Path(value) if value else Path(default)


QL_DATA_DIR = _env_path("QL_DATA_DIR", "/ql/data")
STATIC_DIR = _env_path("JDOOK_DASHBOARD_STATIC", "/ql/static/dist/jdook")
STATE_DIR = _env_path("JDOOK_DASHBOARD_STATE", str(BASE_DIR / "state"))
HISTORY_FILE = STATE_DIR / "history.json"
LATEST_FILE = STATE_DIR / "latest.json"


def detect_jdook_dir():
    """定位 JDOOK 脚本目录。按可靠性依次尝试：

    1. 环境变量 JDOOK_DIR（显式指定，最优先）
    2. 青龙数据库里 cron 命令中的目录名（`task <dir>/jd_xxx.py`，最权威）
    3. 扫描 scripts/ 下的候选目录，排除 bak/backup/old/copy/tmp/test 等备份命名
    4. 兜底 suman666_JDOOOK_main

    为什么不在 scripts/ 里"取第一个匹配"：同步/备份常常会复制出同构目录
    （同样含 jd_aizb.py 与 cache/earnings），旧写法会误认成正式目录，
    导致面板读不到任务、签名恒定为空而永不刷新（2026-12-30 真实踩坑）。
    """
    env_dir = os.environ.get("JDOOK_DIR", "").strip()
    if env_dir:
        return Path(env_dir)

    scripts = QL_DATA_DIR / "scripts"
    candidates = []
    for name in _db_script_dirs():
        path = scripts / name
        if path.is_dir() and _looks_like_jdook(path):
            candidates.append(path)
    if candidates:
        return candidates[0]

    try:
        scan = [c for c in scripts.iterdir() if c.is_dir() and _looks_like_jdook(c)]
    except OSError:
        scan = []
    if scan:
        scan.sort(key=lambda p: (len(p.name), p.name))
        return scan[0]
    return scripts / "suman666_JDOOOK_main"


def _db_script_dirs():
    """从青龙数据库的 cron 命令里取出脚本目录名，按出现次数从多到少。"""
    counter = {}
    env_db = os.environ.get("JDOOK_DASHBOARD_QLDB", "").strip()
    dbs = [Path(env_db)] if env_db else []
    dbs += [QL_DATA_DIR / "db" / "database.sqlite", QL_DATA_DIR / "database.sqlite", QL_DATA_DIR / "db.db"]
    for db in dbs:
        if not db.is_file():
            continue
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            rows = con.execute("select command from Crontabs").fetchall()
        except sqlite3.Error:
            continue
        for (cmd,) in rows:
            matched = re.search(r"task\s+([^/\s]+)/jd_[A-Za-z0-9_]+\.py", str(cmd or ""))
            if matched:
                name = matched.group(1)
                counter[name] = counter.get(name, 0) + 1
        break
    return [name for name, _ in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))]


_BACKUP_HINTS = ("bak", "backup", "old", "copy", "tmp", "test", "sync-20")


def _looks_like_jdook(path):
    name = Path(path).name.lower()
    if any(hint in name for hint in _BACKUP_HINTS):
        return False
    path = Path(path)
    return (path / "jd_aizb.py").is_file() and (path / "_payload" / "jd_aizb.py.bin").is_file()



JDOOK_DIR = detect_jdook_dir()
LOG_DIR = _env_path("JDOOK_DASHBOARD_LOG_DIR", str(QL_DATA_DIR / "log"))


def _db_candidates():
    env_db = os.environ.get("JDOOK_DASHBOARD_QLDB", "").strip()
    if env_db:
        yield Path(env_db)
    yield QL_DATA_DIR / "db" / "database.sqlite"
    yield QL_DATA_DIR / "database.sqlite"
    yield QL_DATA_DIR / "db.db"


def _atomic_write_bytes(path, data, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _atomic_write_json(path, obj, mode=0o644, indent=None):
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":") if not indent else None, indent=indent)
    _atomic_write_bytes(path, raw.encode("utf-8"), mode)


def _num(value, as_float=False):
    try:
        n = float(value)
        if as_float:
            return round(n, 4)
        return int(round(n))
    except (TypeError, ValueError):
        return 0.0 if as_float else 0


def _metric_map(item):
    if not isinstance(item, dict):
        return {}
    out = {
        "beans": _num(item.get("beans", 0)),
        "red": _num(item.get("red", 0), True),
        "water": _num(item.get("water", 0)),
        "harvest": _num(item.get("harvest", 0)),
        "points": _num(item.get("points", 0)),
    }
    return out


def normalize_date(value):
    text = str(value or "").strip()
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return ""


def _load_earnings():
    """返回 {pin: {YYYY-MM-DD: {活动名: metrics}}}."""
    result = {}
    root = JDOOK_DIR / "cache" / "earnings"
    try:
        files = sorted(root.glob("*.json"))
    except OSError:
        files = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        pin = str(data.get("pin") or path.stem)
        days = {}
        raw_days = data.get("days") or {}
        if isinstance(raw_days, dict):
            for date_key, activities in raw_days.items():
                date = normalize_date(date_key)
                if not date or not isinstance(activities, dict):
                    continue
                parsed = {}
                for name, item in activities.items():
                    metrics = _metric_map(item)
                    if metrics:
                        parsed[str(name)] = metrics
                if parsed:
                    days[date] = parsed
        result[pin] = days
    return result


def _load_account_meta():
    """只取面板展示需要的非敏感字段，绝不读取/返回 pt_key、UA、token。"""
    result = {}
    root = JDOOK_DIR / "cache" / "accounts"
    try:
        files = sorted(root.glob("*.json"))
    except OSError:
        files = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        pin = str(data.get("pt_pin") or data.get("pin") or path.stem)
        nickname = data.get("nickname") or ""
        if isinstance(nickname, dict):
            nickname = nickname.get("nickname") or nickname.get("name") or ""
        result[pin] = {
            "pin": pin,
            "nickname": str(nickname)[:80],
            "verified": str(data.get("verified") or "")[:80],
            "verified_at": str(data.get("verified_at") or "")[:80],
        }
    return result


def _load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("days"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "days": {}}


def refresh_history(earnings):
    hist = _load_history()
    days = hist.setdefault("days", {})
    for pin, daymap in earnings.items():
        for date, activities in daymap.items():
            days.setdefault(date, {})[pin] = activities
    cutoff = (_bj_now().date() - timedelta(days=HISTORY_DAYS)).isoformat()
    for date in list(days.keys()):
        if date < cutoff:
            del days[date]
    _atomic_write_json(HISTORY_FILE, hist, mode=0o600)
    return days


def _sum_metrics(target, metrics):
    target["beans"] += int(metrics.get("beans", 0))
    target["red"] = round(target["red"] + float(metrics.get("red", 0)), 4)
    target["water"] += int(metrics.get("water", 0))
    target["harvest"] += int(metrics.get("harvest", 0))
    target["points"] += int(metrics.get("points", 0))


def _read_sqlite(db_path):
    uri = "file:" + quote(str(db_path)) + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=2.0)
    con.row_factory = sqlite3.Row
    return con


def _table_columns(con, name):
    safe = '"' + str(name).replace('"', '""') + '"'
    return {str(row[1]).lower(): str(row[1]) for row in con.execute(f"PRAGMA table_info({safe})")}


def _find_table(con, required):
    try:
        names = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    except sqlite3.Error:
        return None, {}
    for name in names:
        try:
            cols = _table_columns(con, name)
        except sqlite3.Error:
            continue
        if set(required) <= set(cols.keys()):
            return name, cols
    return None, {}


def get_config_value(name, default=""):
    """优先读进程环境；兼容部分青龙任务没有继承环境变量的情况，改读 QL Env 表。"""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    for db_path in _db_candidates():
        if not db_path.is_file():
            continue
        con = None
        try:
            con = _read_sqlite(db_path)
            table, _cols = _find_table(con, ("name", "value", "status"))
            if not table:
                continue
            safe = '"' + table.replace('"', '""') + '"'
            rows = con.execute(
                f"SELECT value, status FROM {safe} WHERE name = ?", (name,)
            ).fetchall()
            active = []
            for row in rows:
                try:
                    status = int(row["status"]) if row["status"] is not None else 0
                except (TypeError, ValueError):
                    status = 0
                if status == 0:
                    active.append(str(row["value"] or ""))
            if active:
                return "&".join(active).strip()
        except sqlite3.Error:
            continue
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass
    return default


def _fmt_epoch(value):
    try:
        ts = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if not ts:
        return ""
    if ts > 100000000000:
        ts /= 1000.0
    try:
        return datetime.fromtimestamp(ts, BJ).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return ""


def _jdook_script_total():
    try:
        return len(list(JDOOK_DIR.glob("jd_*.py")))
    except OSError:
        return 0


def _task_matches(command):
    low = str(command or "").lower()
    markers = ["jdook", JDOOK_DIR.name.lower()]
    extra = os.environ.get("JDOOK_TASK_MATCH", "")
    markers.extend(x.strip().lower() for x in re.split(r"[,&]+", extra) if x.strip())
    return any(marker and marker in low for marker in markers)


def is_meta_task(name, command=""):
    """一键完成 / 统计类核查任务和面板维护任务，不计入完成率。"""
    text = str(name or "")
    if any(k in text for k in META_TASK_KEYWORDS):
        return True
    low = str(command or "").lower()
    return "jdook_dashboard" in low or "install_jdook_dashboard" in low


def read_ql_tasks():
    """读取青龙 Crontabs/CrontabStats；失败时返回可降级结构。"""
    today = _bj_now().date().isoformat()
    base = {
        "available": False,
        "source": "",
        "total_tasks": _jdook_script_total(),
        "success_tasks": 0,
        "failed_tasks": 0,
        "partial_failed_tasks": 0,
        "not_run_tasks": 0,
        "timeout_tasks": 0,
        "runs_total": 0,
        "runs_success": 0,
        "runs_fail": 0,
        "tasks": [],
        "error": "",
    }
    db_path = next((p for p in _db_candidates() if p.is_file()), None)
    if db_path is None:
        base["error"] = "未找到青龙数据库"
        return base
    try:
        con = _read_sqlite(db_path)
    except sqlite3.Error as exc:
        base["error"] = "青龙数据库无法读取: %s" % exc
        return base
    try:
        task_table, task_cols = _find_table(con, ("command", "schedule", "name"))
        if not task_table:
            base["error"] = "未找到任务表"
            return base
        safe_task_table = '"' + task_table.replace('"', '""') + '"'
        rows = [dict(row) for row in con.execute(f"SELECT * FROM {safe_task_table}")]

        def val(row, *names):
            for name in names:
                if name in row:
                    return row[name]
            return None

        matched = []
        for row in rows:
            command = str(val(row, "command") or "")
            if _task_matches(command):
                matched.append(row)

        stats_table, stats_cols = _find_table(con, ("ref_id", "date", "success_count", "fail_count"))
        stats = {}
        if stats_table:
            safe_stats = '"' + stats_table.replace('"', '""') + '"'
            date_candidates = sorted({
                today,
                today.replace("-", ""),
                (datetime.strptime(today, "%Y-%m-%d").date() - timedelta(days=1)).isoformat(),
                (datetime.strptime(today, "%Y-%m-%d").date() - timedelta(days=1)).strftime("%Y%m%d"),
            })
            marks = ",".join("?" for _ in date_candidates)
            try:
                srows = [dict(row) for row in con.execute(
                    f"SELECT * FROM {safe_stats} WHERE date IN ({marks})", date_candidates)]
            except sqlite3.Error:
                srows = []
            for row in srows:
                d = normalize_date(val(row, "date"))
                if d != today:
                    continue
                ref = val(row, "ref_id")
                if ref is None:
                    continue
                try:
                    ref = int(ref)
                except (TypeError, ValueError):
                    continue
                item = stats.setdefault(ref, {"run": 0, "success": 0, "fail": 0})
                item["run"] += _num(val(row, "run_count"))
                item["success"] += _num(val(row, "success_count"))
                item["fail"] += _num(val(row, "fail_count"))

        tasks = []
        for row in matched:
            try:
                tid = int(val(row, "id"))
            except (TypeError, ValueError):
                tid = 0
            st = stats.get(tid, {"run": 0, "success": 0, "fail": 0})
            status_code = val(row, "status")
            try:
                status_code = int(status_code)
            except (TypeError, ValueError):
                status_code = 1
            disabled = bool(val(row, "isDisabled", "is_disabled") or 0)
            status_text = "已禁用" if disabled else {0: "运行中", 1: "空闲", 2: "已禁用", 3: "排队中"}.get(status_code, "空闲")
            last = val(row, "last_execution_time", "last_running_time")
            tasks.append({
                "id": tid,
                "name": str(val(row, "name") or ""),
                "command": str(val(row, "command") or ""),
                "schedule": str(val(row, "schedule") or ""),
                "disabled": disabled,
                "status": status_text,
                "last_exec": _fmt_epoch(last),
                "today_runs": st["run"],
                "today_success": st["success"],
                "today_fail": st["fail"],
            })
        tasks.sort(key=lambda x: (x["name"], x["id"]))
        excluded = [
            {"id": t["id"], "name": t["name"]}
            for t in tasks
            if is_meta_task(t["name"], t["command"])
        ]
        all_count = len(tasks)
        tasks = [t for t in tasks if not is_meta_task(t["name"], t["command"])]
        base.update({
            "available": True,
            "source": db_path.name,
            "total_tasks": len(tasks) if tasks else _jdook_script_total(),
            "tasks": tasks,
            "all_tasks": all_count,
            "excluded_tasks": excluded,
        })
        if tasks:
            base["fully_success_tasks"] = sum(
                1 for t in tasks if t["today_success"] > 0 and t["today_fail"] == 0
            )
            base["partial_failed_tasks"] = sum(1 for t in tasks if t["today_fail"] > 0 and t["today_success"] > 0)
            base["failed_tasks"] = sum(1 for t in tasks if t["today_fail"] > 0 and t["today_success"] == 0)
            base["not_run_tasks"] = sum(1 for t in tasks if t["today_runs"] == 0)
            base["success_tasks"] = base["fully_success_tasks"]
            base["runs_total"] = sum(t["today_runs"] for t in tasks)
            base["runs_success"] = sum(t["today_success"] for t in tasks)
            base["runs_fail"] = sum(t["today_fail"] for t in tasks)
            base["timeout_tasks"] = 0
            base["success_once_tasks"] = base["fully_success_tasks"] + base["partial_failed_tasks"]
            base["success_rate"] = round(
                base["success_once_tasks"] * 100.0 / len(tasks), 1
            ) if tasks else 0.0
        return base
    except Exception as exc:  # noqa: BLE001 - 面板必须能降级
        base["error"] = "读取青龙任务失败: %s" % exc
        return base
    finally:
        try:
            con.close()
        except Exception:
            pass


def _read_tail(path, limit=LOG_TAIL):
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            start = max(0, size - limit * 2)
            fh.seek(start)
            data = fh.read()
        text = data.decode("utf-8", errors="replace")
        return text[-limit:]
    except OSError:
        return ""


def _log_outcome(text):
    """从青龙任务日志尾部提取最终结果、耗时、退出码。"""
    raw = str(text or "")
    out = {"result": "", "duration_sec": 0, "exit_code": 0}
    if "## 完成" in raw:
        out["result"] = "成功"
    elif "## 失败" in raw:
        out["result"] = "失败"
    if not out["result"]:
        m = re.search(r"全部账号处理完毕，失败\s*(\d+)\s*/\s*(\d+)", raw)
        if m:
            out["result"] = "成功" if int(m.group(1)) == 0 else "失败"
    m = re.search(r"耗时\s*(\d+)\s*秒", raw[-1200:])
    if m:
        out["duration_sec"] = int(m.group(1))
    m = re.search(r"退出码\s*(-?\d+)", raw[-1200:])
    if m:
        out["exit_code"] = int(m.group(1))
    return out


def collect_logs(tasks):
    """只收 JDOOOK 脚本目录下的最新日志，最多 MAX_LOGS 个。"""
    entries = []
    if not LOG_DIR.is_dir():
        return entries
    stems = set()
    try:
        for path in JDOOK_DIR.glob("jd_*.py"):
            stems.add(path.stem.lower())
    except OSError:
        pass
    for stem in [str(t.get("command", "")) for t in tasks]:
        m = re.search(r"(jd_[A-Za-z0-9_]+)\.py", stem)
        if m:
            stems.add(m.group(1).lower())
    try:
        dirs = [p for p in LOG_DIR.iterdir() if p.is_dir()]
    except OSError:
        return entries
    for folder in dirs:
        low = folder.name.lower()
        if not any(stem in low for stem in stems):
            continue
        try:
            files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".log"]
        except OSError:
            continue
        for path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, folder.name, path))
    entries.sort(key=lambda item: item[0], reverse=True)
    # 保证每个任务目录至少取到最新一条（否则全局 top-N 会挤掉冷门任务）
    picked, seen = [], set()
    for entry in entries:
        if entry[1] not in seen:
            seen.add(entry[1])
            picked.append(entry)
    picked_keys = {(e[0], e[1]) for e in picked}
    for entry in entries:
        if len(picked) >= MAX_LOGS:
            break
        if (entry[0], entry[1]) not in picked_keys:
            picked.append(entry)
    picked.sort(key=lambda item: item[0], reverse=True)
    result = []
    for mtime, folder, path in picked[:MAX_LOGS]:
        tail = _read_tail(path)
        outcome = _log_outcome(tail)
        result.append({
            "source": folder,
            "file": path.name,
            "mtime": datetime.fromtimestamp(mtime, BJ).strftime("%Y-%m-%d %H:%M:%S"),
            "ts": int(mtime),
            "tail": tail,
            "result": outcome["result"],
            "duration_sec": outcome["duration_sec"],
            "exit_code": outcome["exit_code"],
        })
    return result


def _aggregate_lifetime(days, pins):
    out = {pin: {"beans": 0, "red": 0.0, "water": 0, "harvest": 0, "points": 0} for pin in pins}
    for date, pin_map in days.items():
        for pin, activities in pin_map.items():
            target = out.setdefault(pin, {"beans": 0, "red": 0.0, "water": 0, "harvest": 0, "points": 0})
            for metrics in activities.values():
                _sum_metrics(target, metrics)
    return out


def build_payload():
    earnings = _load_earnings()
    history_days = refresh_history(earnings)
    meta = _load_account_meta()
    pins = sorted(set(meta.keys()) | set(earnings.keys()))
    for pin in _earnings_pins(earnings):
        meta.setdefault(pin, {"pin": pin, "nickname": "", "verified": "", "verified_at": ""})
    accounts = [meta.get(pin, {"pin": pin, "nickname": "", "verified": "", "verified_at": ""}) for pin in pins]
    def _acc_order(a):
        m = re.match(r"^(\d+)", str(a.get("nickname") or ""))
        return (0, int(m.group(1)), str(a.get("pin") or "")) if m else (1, 0, str(a.get("pin") or ""))
    accounts.sort(key=_acc_order)
    today = _bj_now().date().isoformat()
    cutoff = (_bj_now().date() - timedelta(days=MAX_PAYLOAD_DAYS - 1)).isoformat()
    days_out = {d: history_days[d] for d in sorted(history_days) if d >= cutoff and d <= today}
    # 合并单独存放的活动积分（家居馆等），避免被收益清洗覆盖
    try:
        _pf = JDOOK_DIR / "cache" / "points.json"
        if _pf.is_file():
            _pdata = json.loads(_pf.read_text(encoding="utf-8"))
            for _date, _pinmap in ((_pdata.get("days") or {}) if isinstance(_pdata, dict) else {}).items():
                _dd = days_out.get(_date)
                if not _dd:
                    continue
                for _pin, _namemap in (_pinmap or {}).items():
                    _bucket = _dd.setdefault(_pin, {})
                    for _nm, _n in (_namemap or {}).items():
                        try:
                            _item = _bucket.setdefault(_nm, {})
                            _item["points"] = max(int(_item.get("points", 0) or 0), int(_n or 0))
                        except (TypeError, ValueError):
                            pass
    except Exception:
        pass

    tasks_summary = read_ql_tasks()
    tasks = tasks_summary.get("tasks") or []
    logs = collect_logs(tasks)

    # 把今日收益挂到每个任务上（任务名 = JDOOOK 收益缓存里的活动名）
    today_map = days_out.get(today) or {}
    earn_by_name = {}
    for _pin, activities in today_map.items():
        for _name, _m in (activities or {}).items():
            agg = earn_by_name.setdefault(
                _name, {"beans": 0, "red": 0.0, "water": 0, "harvest": 0, "points": 0}
            )
            agg["beans"] += int(_m.get("beans", 0))
            agg["red"] = round(agg["red"] + float(_m.get("red", 0)), 4)
            agg["water"] += int(_m.get("water", 0))
            agg["harvest"] += int(_m.get("harvest", 0))
            agg["points"] += int(_m.get("points", 0))

    # 每个任务最新一条日志的结果（成功/失败、耗时、退出码）
    logs_by_source = {}
    for lg in logs:  # collect_logs 已按时间倒序
        logs_by_source.setdefault(lg.get("source", ""), []).append(lg)

    # JD 官方京豆流水（来自 jd_beans_7days_new 任务日志里的表格）
    # 日志按账号分段：****** [账号N] pin:<pin> ******，每段一张 7 天表。
    # 按 pin 解析今天那一行的 收入/支出/剩余；前端按选中账号取用、显示与自报的差额。
    bean_actual = {"date": today, "source": "豆子7天统计", "by_pin": {}}
    try:
        for lg in logs:
            src = str(lg.get("source", ""))
            if "beans_7days" not in src.lower():
                continue
            tail = str(lg.get("tail", ""))
            parts = re.split(r"\*{6}\s*\[账号[^\]]*\]\s*pin:([^\s*]+)\s*\*{6}", tail)
            for i in range(1, len(parts) - 1, 2):
                pin = parts[i].strip()
                body = parts[i + 1]
                if not pin or pin in bean_actual["by_pin"]:
                    continue
                mm = re.search(
                    r"\|\s*" + re.escape(today) + r"\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|",
                    body,
                )
                if mm:
                    bean_actual["by_pin"][pin] = {
                        "income": int(mm.group(1)),
                        "out": int(mm.group(2)),
                        "total": int(mm.group(3)),
                    }
            if bean_actual["by_pin"]:
                bean_actual["log_time"] = str(lg.get("mtime", ""))
                break
    except Exception:
        bean_actual = {"date": today, "source": "豆子7天统计", "by_pin": {}}
    bean_actual["income"] = sum(v.get("income", 0) for v in bean_actual["by_pin"].values())
    for t in tasks:
        m = earn_by_name.get(t.get("name", ""), {})
        t["today_beans"] = int(m.get("beans", 0))
        t["today_red"] = round(float(m.get("red", 0)), 4)
        t["today_water"] = int(m.get("water", 0))
        t["today_harvest"] = int(m.get("harvest", 0))
        t["today_points"] = int(m.get("points", 0))
        mm = re.search(r"([A-Za-z0-9_]+)\.py", str(t.get("command", "")))
        stem = (mm.group(1) if mm else "").lower()
        hit = None
        first = None
        if stem:
            for src, arr in logs_by_source.items():
                low = src.lower()
                if low == stem or low.endswith("_" + stem):
                    first = arr[0] if arr else None
                    hit = next((x for x in arr if x.get("result")), first)
                    break
        if hit:
            t["last_result"] = hit.get("result", "")
            t["last_duration_sec"] = hit.get("duration_sec", 0)
            t["last_exit_code"] = hit.get("exit_code", 0)
            t["last_log_file"] = hit.get("file", "")
            t["last_log_time"] = hit.get("mtime", "")

    log_overview = {"total": len(logs), "success": 0, "fail": 0, "unknown": 0}
    for lg in logs:
        if lg.get("result") == "成功":
            log_overview["success"] += 1
        elif lg.get("result") == "失败":
            log_overview["fail"] += 1
        else:
            log_overview["unknown"] += 1

    # 按每个任务最新一条日志的最终结果统计“任务完成情况”（比 CrontabStats 更准：
    # 一键完成跑的子任务不计入 CrontabStats 的今日执行次数）。
    completion = {"total": len(tasks), "success": 0, "fail": 0, "not_run": 0, "unknown": 0}
    for t in tasks:
        if t.get("last_result") == "成功":
            completion["success"] += 1
        elif t.get("last_result") == "失败":
            completion["fail"] += 1
        elif not t.get("today_runs"):
            completion["not_run"] += 1
        else:
            completion["unknown"] += 1
    completion["success_rate"] = round(
        completion["success"] * 100.0 / completion["total"], 1
    ) if completion["total"] else 0.0

    payload = {
        "format": "jdook-dashboard-v1",
        "generated_at": _bj_now().strftime("%Y-%m-%d %H:%M:%S"),
        "today": today,
        "title": os.environ.get("JDOOK_DASHBOARD_TITLE", "JDOOOK 收益面板"),
        "accounts": accounts,
        "days": days_out,
        "lifetime": _aggregate_lifetime(history_days, pins),
        "history_range": [min(history_days) if history_days else "", max(history_days) if history_days else ""],
        "tasks_summary": tasks_summary,
        "tasks": tasks,
        "logs": logs,
        "log_overview": log_overview,
        "task_completion": completion,
        "bean_actual": bean_actual,
    }
    return payload


def _earnings_pins(earnings):
    return sorted(earnings.keys())


def build_summary(payload):
    pins = [a["pin"] for a in payload.get("accounts", [])]
    today = payload.get("today", "")
    today_data = payload.get("days", {}).get(today, {})
    totals = {"beans": 0, "red": 0.0, "water": 0, "harvest": 0, "points": 0}
    by_activity = {}
    for pin in pins:
        for name, metrics in (today_data.get(pin) or {}).items():
            _sum_metrics(totals, metrics)
            item = by_activity.setdefault(name, {"beans": 0, "red": 0.0, "water": 0, "harvest": 0, "points": 0})
            _sum_metrics(item, metrics)
    top = sorted(by_activity.items(), key=lambda kv: (kv[1]["beans"], kv[1]["water"]), reverse=True)
    top = [name for name, m in top if m["beans"] > 0 or m["red"] > 0 or m["water"] > 0][:5]
    ts = payload.get("tasks_summary") or {}
    if ts.get("available"):
        success = ts.get("fully_success_tasks", ts.get("success_tasks", 0))
        partial = ts.get("partial_failed_tasks", 0)
        failed = ts.get("failed_tasks", 0)
        not_run = ts.get("not_run_tasks", 0)
        total = ts.get("total_tasks", 0)
        excluded = len(ts.get("excluded_tasks") or [])
        script_line = f"成功 {success} / 部分失败 {partial} / 失败 {failed} / 未运行 {not_run}（共 {total} 个有效任务，已排除 {excluded} 个核查/服务任务）"
    else:
        script_line = "任务状态未读取"
    summary = f"JDOOOK {today} 京豆{int(totals['beans'])} 水滴{int(totals['water'])} 成功{ts.get('fully_success_tasks', ts.get('success_tasks', 0))}/{ts.get('total_tasks', _jdook_script_total())}"
    content = (
        f"**JDOOOK 每日汇总 {today}**\n\n"
        f"- 账号：{'、'.join(pins) if pins else '无'}\n"
        f"- 京豆：{int(totals['beans'])}（≈¥{totals['beans'] / 100.0:.2f}）\n"
        f"- 水滴：{int(totals['water'])}，收获：{int(totals['harvest'])}\n"
        f"- 红包：¥{totals['red']:.2f}\n"
        f"- 脚本：{script_line}\n\n"
        f"**收益 Top：** {'、'.join(top) if top else '暂无'}"
    )
    return summary[:100], content


def _find_static_source(name):
    candidates = [BASE_DIR / name, BASE_DIR / "vendor" / name]
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError("缺少静态资源: " + name)


def publish_payload(payload, password=None):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
    except OSError:
        pass
    _atomic_write_json(LATEST_FILE, payload, mode=0o600)
    STATIC_DIR.mkdir(parents=True, exist_ok=True)

    html_src = _find_static_source("index.html")
    crypto_src = _find_static_source("jdook-crypto.min.js")
    _atomic_write_bytes(STATIC_DIR / "index.html", html_src.read_bytes(), 0o644)
    _atomic_write_bytes(STATIC_DIR / "jdook-crypto.min.js", crypto_src.read_bytes(), 0o644)

    if password:
        node_bin = os.environ.get("NODE_BIN") or shutil.which("node")
        if not node_bin:
            raise RuntimeError("设置了 JDOOK_DASHBOARD_PASSWORD，但找不到 node，无法加密数据")
        fd, plain_tmp = tempfile.mkstemp(prefix="payload.", suffix=".json", dir=str(STATE_DIR))
        enc_tmp = plain_tmp + ".enc"
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.chmod(plain_tmp, 0o600)
            env = dict(os.environ)
            env["JDOOK_DASH_PASSWORD"] = password
            proc = subprocess.run(
                [node_bin, str(BASE_DIR / "encrypt_payload.js"), plain_tmp, enc_tmp],
                env=env, capture_output=True, text=True, timeout=60,
            )
            if proc.returncode != 0:
                raise RuntimeError("加密失败: " + (proc.stderr or proc.stdout or "")[:500])
            _atomic_write_bytes(STATIC_DIR / "data.json", Path(enc_tmp).read_bytes(), 0o644)
        finally:
            for p in (plain_tmp, enc_tmp):
                try:
                    os.unlink(p)
                except OSError:
                    pass
        return {"encrypted": True, "static_dir": str(STATIC_DIR)}

    wrapper = {"format": "jdook-dashboard-v1", "encrypted": False, "data": payload}
    _atomic_write_json(STATIC_DIR / "data.json", wrapper, mode=0o644)
    return {"encrypted": False, "static_dir": str(STATIC_DIR)}


def build_and_publish():
    payload = build_payload()
    password = get_config_value("JDOOK_DASHBOARD_PASSWORD").strip()
    result = publish_payload(payload, password or None)
    return payload, result
