#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
青龙日报生成器
数据来源：
  1) 服务器 /opt/qinglong/data/jdook_status.json  —— jd-status 每 5 分钟写一次
  2) 服务器 /opt/qinglong/data/jdook_killed_pending.json —— 看门狗强停记录
  3) 本地 /workspace/qinglong/jd-keepalive.sh report       —— 四个京东号的 key 年龄
用法：
  python3 qinglong_daily.py           # 打印日报
  python3 qinglong_daily.py --push    # 打印并推 WxPusher
"""
import json
import subprocess
import datetime
import sys

SSH = ["ssh", "-i", "/root/.ssh/ql_key",
       "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
       "-o", "ConnectTimeout=10", "ubuntu@82.157.64.117"]
BASE = "/opt/qinglong/data"

PIN_NAME = {
    "jd_6b17c72cd765b": "1号",
    "jd_pqGXmEBiLBHM": "2号",
    "jd_bQpdeeHdsoFf": "3号",
    "jd_kAaRutvvLQZe": "4号",
}


def pull(name):
    """从服务器拉一个 json"""
    try:
        r = subprocess.run(SSH + ["cat", BASE + "/" + name],
                           capture_output=True, text=True, timeout=40)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        return json.loads(r.stdout)
    except Exception:
        return None


def keepalive_block():
    """四个号的 key 年龄（复用 jd-keepalive.sh 的逻辑，避免两套算法）"""
    try:
        r = subprocess.run(["sh", "/workspace/qinglong/jd-keepalive.sh", "age"],
                           capture_output=True, text=True, timeout=120)
        out = r.stdout.strip()
    except Exception:
        return [], None

    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        pin, age = parts[0], parts[1]
        src = parts[2] if len(parts) > 2 else ""
        rows.append((pin, age, src))
    # 按年龄降序（unknown 排最后）
    def key(x):
        try:
            return int(x[1])
        except Exception:
            return -1
    rows.sort(key=key, reverse=True)
    return rows, out


def alive_block():
    """跑一次真判活（服务器 pinLoginVerify），返回 ({pin: (状态, 说明)}, RESULT)。

    状态 ∈ {"有效", "失效"}；脚本不可用/超时时返回 ({}, None)，
    由调用方降级为「只看 key 年龄」。
    """
    try:
        r = subprocess.run(["sh", "/workspace/qinglong/jd-keepalive.sh", "check"],
                           capture_output=True, text=True, timeout=150)
        out = (r.stdout or "") + "\n" + (r.stderr or "")
    except Exception:
        return {}, None

    st = {}
    result = None
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("RESULT="):
            result = line.split("=", 1)[1].strip()
            continue
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[1] in ("有效", "失效"):
            pin, state = parts[0], parts[1]
            detail = ""
            if len(parts) == 3 and parts[2].strip().startswith("{"):
                try:
                    detail = json.loads(parts[2]).get("msg") or ""
                except Exception:
                    detail = parts[2][:60]
            st[pin] = (state, detail)
    return st, result


def main():
    st = pull("jdook_status.json")
    killed = pull("jdook_killed_pending.json")

    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    wd = "一二三四五六日"[now.weekday()]
    L = []
    L.append("青龙日报  %s（周%s）" % (now.strftime("%Y-%m-%d %H:%M"), wd))
    L.append("=" * 34)

    # ---------- 一、保活 ----------
    L.append("【一、京东保活】")
    rows, _ = keepalive_block()
    alive, alive_res = alive_block()
    if not rows:
        L.append("  ⚠ 保活状态读取失败，见 /workspace/qinglong/jd-keepalive.sh")
    else:
        THRESH = 1080
        # 失效号永远排最前；其余按 key 年龄降序（rows 已排序）
        ordered = [r for r in rows if alive.get(r[0], ("", ""))[0] == "失效"]
        ordered += [r for r in rows if alive.get(r[0], ("", ""))[0] != "失效"]
        for pin, age, src in ordered:
            nm = PIN_NAME.get(pin, pin[:8])
            state, detail = alive.get(pin, ("", ""))
            age_s = "年龄未知" if age == "unknown" else "%d 分" % int(age)
            if state == "失效":
                L.append("  %s %-18s %-7s ❌ 失效  %s → 需切号/重登刷新"
                         % (nm, pin, age_s, detail or "判活失败"))
                continue
            mark = "✅" if state == "有效" else "  "
            if age == "unknown":
                L.append("  %s %-18s %-7s %s 年龄未知" % (nm, pin, age_s, mark))
                continue
            a = int(age)
            if a >= THRESH:
                L.append("  %s %-18s %-7s %s ⚠ 已过门槛，下次巡检验切号刷新"
                         % (nm, pin, age_s, mark))
            else:
                left = THRESH - a
                L.append("  %s %-18s %-7s %s 约 %.1f 小时后需刷新"
                         % (nm, pin, age_s, mark, left / 60.0))
        if alive:
            bad = [PIN_NAME.get(p, p[:8]) for p, (s, _) in alive.items() if s == "失效"]
            ok_n = len(alive) - len(bad)
            if bad:
                L.append("  → 判活 %d/%d 有效，%s 失效（RESULT=%s）"
                         % (ok_n, len(alive), "、".join(bad), alive_res or "?"))
            else:
                L.append("  → 判活 %d/%d 全部有效（RESULT=%s）"
                         % (ok_n, len(alive), alive_res or "?"))
        else:
            L.append("  → 判活：⚠ 不可用（ssh 或服务器异常），以上仅为 key 年龄")
    L.append("")

    if not st:
        L.append("【二、青龙健康】⚠ jdook_status.json 读取失败")
        L.append("")
    else:
        # ---------- 二、任务 ----------
        t = st.get("tasks", {})
        L.append("【二、今日任务】")
        L.append("  纳入统计 %s 个 · 成功 %s · 失败 %s · 超时 %s · 未跑 %s"
                 % (t.get("total", "?"), t.get("success", "?"), t.get("failed", "?"),
                    t.get("timeout", "?"), t.get("not_run", "?")))
        rt, rf = t.get("runs_total", 0), t.get("runs_fail", 0)
        if rt:
            L.append("  共运行 %d 次，其中失败 %d 次（%.0f%%）"
                     % (rt, rf, 100.0 * rf / rt))
        L.append("")

        # ---------- 三、健康 ----------
        L.append("【三、健康信号】")
        w = st.get("watchdog", {})
        stop = int(w.get("stopped_today") or 0)
        over = w.get("over_limit") or []
        today_s = str(st.get("date") or "")
        # killed 文件是累积的，只取「今天」的记录，避免把前几天的 overtime 当成今天强停
        names = []
        if killed:
            for k in killed.get("killed", []):
                if today_s and str(k.get("time", ""))[:10] != today_s:
                    continue
                names.append("%s(%s)" % (k.get("name", "?"), k.get("reason", "?")))
        if stop:
            L.append("  · 看门狗今日强停 %d 个%s"
                     % (stop, ("：" + "、".join(names)) if names else ""))
        else:
            L.append("  · 看门狗今日零强停" + (("，但有 %d 个 overtime 标记" % len(names)) if names else ""))
        if over:
            onames = [str(x.get("name") or x.get("id") or "?") for x in over if isinstance(x, dict)]
            L.append("  · ⚠ 当前超限 %d 个：%s" % (len(over), "、".join(onames[:6]) if onames else "-"))

        rr = st.get("rerun", {})
        if rr:
            L.append("  · 补跑：%s/%s 完成，成功 %s / 失败 %s%s"
                     % (rr.get("completed", "?"), rr.get("total", "?"),
                        rr.get("success", "?"), rr.get("failed", "?"),
                        ("；最后：" + rr.get("last_result", "")) if rr.get("last_result") else ""))

        ck = st.get("cookies", {})
        mv, wv = ck.get("main_valid"), ck.get("web_valid")
        bad = (ck.get("main_bad") or []) + (ck.get("web_bad") or [])
        flag = "全部有效" if (mv and wv and not bad) else "⚠ 有失效"
        L.append("  · Cookie：主 %s / 网页 %s → %s"
                 % ("有效" if mv else "失效", "有效" if wv else "失效", flag))
        if bad:
            L.append("    失效号：%s" % "、".join(str(x) for x in bad))

        running = st.get("running") or []
        if running:
            seg = []
            for r in running[:5]:
                seg.append("%s %.0f分" % (r.get("name", "?"), r.get("minutes", 0)))
            L.append("  · 正在跑：%s" % "、".join(seg))
        L.append("")

        # ---------- 四、收益 ----------
        bt = st.get("beans_today") or {}
        total = st.get("beans_total_today", 0)
        if bt:
            L.append("【四、今日收益】共 %d 京豆（≈¥%.2f）" % (total, total / 100.0))
            seg = []
            for pin, v in sorted(bt.items(), key=lambda kv: -kv[1].get("beans", 0)):
                nm = PIN_NAME.get(pin, pin[:8])
                seg.append("%s %d豆/%d项" % (nm, v.get("beans", 0), v.get("tasks", 0)))
            L.append("  " + " · ".join(seg))
            L.append("")

    L.append("=" * 34)
    # 时区自检：环境被重置后这里会亮红
    import time as _t
    _off = _t.strftime("%z")
    _zn = _t.strftime("%Z")
    if _off == "+0800":
        L.append("时区：%s (%s) ✅" % (_zn, _off))
    else:
        L.append("⚠ 时区异常：%s (%s)，应为 +0800 —— Linux 环境可能被重置/重装/换过发行版" % (_zn, _off))
        L.append("   修复：ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && echo Asia/Shanghai > /etc/timezone")
        L.append("   影响：仅裸 date 的时间戳（如隧道日志）偏 8 小时；保活/日报不受影响")
    L.append("数据：jdook_status.json 更新于 %s" % st.get("generated_at", "?") if st else "数据不可用")

    text = "\n".join(L)
    print(text)
    return text


def push(text):
    env = {}
    with open("/workspace/qinglong/.qinglong.env", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("WXPUSHER_SPT="):
                env["WXPUSHER_SPT"] = line.split("=", 1)[1].strip().strip('"').strip("'")
    spt = env.get("WXPUSHER_SPT", "")
    if not spt:
        print("缺少 WXPUSHER_SPT")
        return False
    body = json.dumps({
        "spt": spt,
        "summary": "青龙日报",
        "content": text,
        "contentType": 1,
    }, ensure_ascii=False)
    p = subprocess.run(["curl", "-s", "-m", "20", "-X", "POST",
                        "https://wxpusher.zjiecode.com/api/send/message/simple-push",
                        "-H", "Content-Type: application/json",
                        "-d", "@-"],
                       input=body, capture_output=True, text=True, timeout=40)
    ok = '"code":1000' in (p.stdout or "")
    print("✅ 已推送到 WxPusher" if ok else "❌ 推送失败: " + (p.stdout or "")[:200])
    return ok


if __name__ == "__main__":
    txt = main()
    if "--push" in sys.argv:
        push(txt)
