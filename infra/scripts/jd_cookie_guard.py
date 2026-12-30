#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""京东 Cookie 守护（青龙侧）：主 Cookie + 网页 Cookie 双巡检 + 推送。

每 15 分钟：
  1. JD_COOKIE 用 islogin 探活；失败做 2/6 分钟退避重探，过滤风控瞬态
  2. WEBJD_COOKIE 用订单页探活；失效/跳登录页判定失效
  3. 真失效写 /ql/data/jd_cookie_alert.json（保留旧字段并加 web）
  4. 状态变化时通过 WxPusher 推送；恢复也推送
  5. 每次检查写入历史；失效/恢复事件写入 /ql/data/jd_cookie_events.jsonl
"""
import fcntl
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

QL = "http://127.0.0.1:5700"
ALERT = os.environ.get("JD_GUARD_ALERT") or "/ql/data/jd_cookie_alert.json"
HISTORY = "/ql/data/jd_cookie_history.json"
STATE = "/ql/data/jd_cookie_notify_state.json"
EVENTS = "/ql/data/jd_cookie_events.jsonl"
WXPUSHER_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"
UA = ("jdapp;android;13.2.6;;;M/5.0;appBuild/103160;ef/1;"
      "ep/%7B%22hdid%22%3A%22JM9F1ywUPwflvMIpYPowVerfc12A%22%2C%22version%22%3A%2213.2.6%22"
      "%2C%22build%22%3A%22103160%22%7D;Mozilla/5.0")
WEB_UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")
WEB_ORDER_URL = "https://order.jd.com/center/list.action"
# 京东物流小程序判活接口：与手机侧「京东App凭据保活」同一个标准（jd_appkey_check.py）
JDL_API = ("https://jingxiaoge-api-out.jdl.com/jingxiaoge/syyy/"
           "pinLogin/pinLoginVerify?ptKey=")
JDL_TENANT = "wwb68b4ed8517964e4"
RETRY_DELAYS = (120, 360)
HISTORY_MAX = 500


# ---------------------------------------------------------------- 青龙 API
_TOKEN_CACHE = {"value": "", "exp": 0.0}


def api_token():
    if _TOKEN_CACHE["value"] and time.time() < _TOKEN_CACHE["exp"]:
        return _TOKEN_CACHE["value"]
    cid = (os.environ.get("QL_CLIENT_ID") or "").strip()
    sec = (os.environ.get("QL_CLIENT_SECRET") or "").strip()
    if cid and sec:
        url = "%s/open/auth/token?client_id=%s&client_secret=%s" % (QL, cid, sec)
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                token = (json.load(resp).get("data") or {}).get("token") or ""
            if token:
                _TOKEN_CACHE.update(value=token, exp=time.time() + 1800)
                return token
        except Exception as exc:
            print("取面板 token 失败：%s" % exc)
    for path in ("/ql/data/config/token.json", "/ql/config/token.json"):
        try:
            with open(path, encoding="utf-8") as fh:
                value = json.load(fh).get("value") or ""
            if value:
                _TOKEN_CACHE.update(value=value, exp=time.time() + 600)
                return value
        except Exception:
            continue
    return ""


def api(method, path, body=None):
    token = api_token()
    if not token:
        return None
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(QL + path, data=data, method=method, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")
    except Exception as exc:
        print("面板接口失败 %s %s：%s" % (method, path, exc))
        return None


def cookie_envs():
    data = api("GET", "/open/envs?searchValue=JD_COOKIE")
    return [x for x in ((data or {}).get("data") or []) if x.get("name") == "JD_COOKIE"]


def web_envs():
    data = api("GET", "/open/envs?searchValue=WEBJD_COOKIE")
    return [x for x in ((data or {}).get("data") or []) if x.get("name") == "WEBJD_COOKIE"]


# ---------------------------------------------------------------- 探活
def parse(raw):
    out = []
    for chunk in re.split(r"[&\r\n]+|(?<=;)(?=pt_key=)", raw or "", flags=re.I):
        chunk = chunk.strip()
        if not chunk or "pt_key" not in chunk:
            continue
        fields = {}
        for part in chunk.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                fields[k.strip()] = v.strip()
        if fields.get("pt_key") and fields.get("pt_pin"):
            out.append(("pt_key=%s;pt_pin=%s;" % (fields["pt_key"], fields["pt_pin"]),
                        urllib.parse.unquote(fields["pt_pin"])))
    return out


def classify_islogin(body):
    """把 islogin 响应分成三态：True=有效 / False=失效 / None=探活被频控（不下结论）。

    频控响应的样子：{"code":"0","success":false,"busiCode":"2002",
    "message":"活动太火爆了，请稍后再试~","data":null}
    把它当“失效”会写假告警、推假消息；当“有效”又掩盖真过期。所以单独一态。
    """
    text = body or ""
    try:
        data = json.loads(text)
    except ValueError:
        return False, text[:120]
    if str(data.get("islogin")) == "1":
        return True, ""
    compact = text.replace(" ", "")
    if ('"busiCode":"2002"' in compact or '"busiCode":2002' in compact
            or "太火爆" in text or "系统繁忙" in text or "请稍后再试" in text):
        return None, text[:120]
    return False, text[:120]


def check(cookie):
    req = urllib.request.Request(
        "https://plogin.m.jd.com/cgi-bin/ml/islogin",
        headers={"Cookie": cookie, "User-Agent": UA, "Referer": "https://plogin.m.jd.com/"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = resp.read().decode("utf-8", "replace")
    return classify_islogin(body)


def jdl_check(cookie, pin):
    """京东物流接口判活（和手机保活同一标准）。返回 True/False/None(探测异常)。"""
    import re as _re
    matched = _re.search(r"pt_key=([^;]+)", cookie or "")
    if not matched:
        return None, "cookie 里没有 pt_key"
    key = matched.group(1)
    try:
        request = urllib.request.Request(JDL_API + key, headers={"ptkey": key, "tenantid": JDL_TENANT})
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8", "ignore")
    except Exception as exc:
        return None, "jingxiaoge 请求异常 %s" % type(exc).__name__
    if '"code":0' in body and pin in body:
        return True, body[:80]
    if '"code"' in body:
        return False, body[:80]
    return None, "jingxiaoge 返回异常: " + body[:60]


def latest_cookie(pin):
    """重新从面板取该 pin 的最新 Cookie。

    守护最坏要跑 8 分钟/账号（120s + 360s 退避），这期间手机侧「京东App凭据保活」
    很可能已经切号刷出新 key。若仍拿运行开始时的旧值反复探，就会把刚修好的账号判死
    —— 2026-12-30 00:46 真实发生过一次（2号被判 confirmed bad，实际已恢复）。
    """
    for item in cookie_envs():
        for cookie, pin_in_env in parse(item.get("value") or ""):
            if pin_in_env == pin:
                return cookie
    return None


def recheck_before_confirm(bad, get_cookie, probe):
    """确认失效前复核：只要面板里的 Cookie 与本轮开始时不同，就用最新值再探一次。

    返回 (仍判失效的条目, 被复核救回的 pin 集合)。
    """
    kept, fixed = [], set()
    for entry in bad or []:
        pin = entry.get("pin")
        fresh = get_cookie(pin) or ""
        old = entry.get("cookie") or ""
        if fresh and fresh != old:
            try:
                result = probe(fresh, pin)
            except Exception:
                result = None
            ok = result[0] if isinstance(result, tuple) else result
            if ok is True:
                fixed.add(pin)
                print("🔁 %s 判定失效，但面板 Cookie 已刷新，用最新值复核通过，撤销本次判定" % pin)
                continue
        kept.append(entry)
    return kept, fixed


def check_main(cookie, pin):
    """双标准判活：jingxiaoge 判定有效即通过；判定失效时再用 islogin 复核，
    两边都明确失效才敢下失效结论，单点故障/风控不会造成假失效。"""
    ok, raw = jdl_check(cookie, pin)
    if ok is True:
        return True, "jingxiaoge 有效"
    if ok is None:
        try:
            ok2, raw2 = check(cookie)
        except Exception as exc:
            return None, "jingxiaoge 异常且 islogin 异常: %s" % type(exc).__name__
        if ok2 is True:
            return True, "jingxiaoge 异常、islogin 有效，按有效处理"
        return None, "jingxiaoge 异常、islogin=%s" % ("有效" if ok2 else raw2[:40])
    try:
        ok2, raw2 = check(cookie)
    except Exception as exc:
        return None, "jingxiaoge 判失效但 islogin 异常: %s" % type(exc).__name__
    if ok2 is True:
        return True, "jingxiaoge 判失效、islogin 有效，按有效处理（接口不覆盖该场景）"
    if ok2 is None:
        return None, "jingxiaoge 判失效、islogin 被频控，不下结论"
    return False, "jingxiaoge 与 islogin 均判失效"


def web_pin(raw):
    match = re.search(r"(?:^|;\s*)pin=([^;]+)", raw or "")
    return urllib.parse.unquote(match.group(1)) if match else "web"


def web_accounts():
    out = []
    for item in web_envs():
        for line in re.split(r"[&\r\n]+", str(item.get("value") or "")):
            line = line.strip()
            if line:
                out.append((line, web_pin(line), item))
    return out


def env_value(name):
    """取环境变量：优先进程环境（青龙注入），其次面板 env 列表。"""
    raw = (os.environ.get(name) or "").strip()
    if raw:
        return raw
    data = api("GET", "/open/envs?searchValue=%s" % name)
    for item in ((data or {}).get("data") or []):
        if item.get("name") == name and item.get("status") == 0:
            return str(item.get("value") or "")
    return ""


def env_consistency(main_pins, web_pins):
    """env 6 / env 9 / env 12 交叉校验。

    漏改 JD_ONLY_PINS 会让新号静默少跑（3号 就是这么挂上去的），
    这里把它变成可见输出，不再靠人记。
    """
    only = {p for p in re.split(r"[&,\s]+", env_value("JD_ONLY_PINS")) if p}
    issues = {
        "missing_in_only_pins": sorted(main_pins - only),
        "only_pins_without_cookie": sorted(only - main_pins),
        "web_pins_without_cookie": sorted(web_pins - main_pins),
    }
    issues = {k: v for k, v in issues.items() if v}
    return issues, sorted(only)


def web_check(cookie):
    req = urllib.request.Request(
        WEB_ORDER_URL,
        headers={"Cookie": cookie, "User-Agent": WEB_UA, "Referer": "https://www.jd.com/"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        final_url = resp.geturl()
        body = resp.read(200000).decode("utf-8", "replace")
    if "passport.jd.com" in final_url or "login.aspx" in final_url:
        return False, True, "跳转登录页"
    if "订单列表" in body or "我的订单" in body:
        return True, False, ""
    return False, False, "未检测到订单页"


# ---------------------------------------------------------------- 状态与推送
def history_add(entry):
    rows = []
    try:
        with open(HISTORY, encoding="utf-8") as fh:
            rows = json.load(fh)
    except Exception:
        rows = []
    rows.append(entry)
    rows = rows[-HISTORY_MAX:]
    tmp = HISTORY + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False)
    os.replace(tmp, HISTORY)


def push_message(summary, content):
    spt = (os.environ.get("WXPUSHER_SPT") or os.environ.get("WXPUSHER_SPT_LIST") or "").strip()
    spt = spt.split(",")[0].strip()
    if not spt:
        print("WxPusher SPT 未配置，跳过 Cookie 推送。")
        return False
    body = {"spt": spt, "summary": str(summary)[:100], "content": str(content), "contentType": 3}
    req = urllib.request.Request(
        WXPUSHER_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "JDOOK-Cookie-Guard/2.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if data.get("code") not in (1000, "1000"):
            print("WxPusher 推送失败: %s %s" % (data.get("code"), data.get("msg") or ""))
            return False
        return True
    except Exception as exc:
        print("WxPusher 推送失败: %s" % type(exc).__name__)
        return False


def load_notify_state():
    try:
        with open(STATE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save_notify_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def append_event(event, main_bad, web_bad):
    row = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "event": event,
        "main_bad": sorted(main_bad),
        "web_bad": sorted(web_bad),
    }
    try:
        with open(EVENTS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print("写 Cookie 事件失败：%s" % type(exc).__name__)


def main():
    # 单实例锁：重探最坏 8 分钟/账号，两个账号可能超过 15 分钟调度间隔，
    # 并发跑会重复推送、并发写历史文件。
    lock_handle = open("/tmp/jd_cookie_guard.lock", "a+")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("上一轮守护还在跑，本轮跳过。")
        return 0

    envs = cookie_envs()
    accounts = []
    for item in envs:
        accounts.extend([(c, p, item) for c, p in parse(item.get("value"))])
    if not accounts:
        env_raw = os.environ.get("JD_COOKIE") or ""
        accounts = [(c, p, None) for c, p in parse(env_raw)]
    if not accounts:
        print("没有可用的 JD_COOKIE")
        return 1

    bad = []
    unknown_main = []
    for cookie, pin, item in accounts:
        status = None
        reason = ""
        for attempt, delay in enumerate((0,) + RETRY_DELAYS):
            if delay:
                print("… %s 第 %d 次重探（等 %ds，过滤风控瞬态）" % (pin, attempt + 1, delay))
                time.sleep(delay)
                fresh = latest_cookie(pin)
                if fresh and fresh != cookie:
                    cookie = fresh
                    print("… %s 面板 Cookie 已更新（保活刚刷写），改用最新值重探" % pin)
            try:
                ok, raw = check_main(cookie, pin)
            except Exception as exc:
                ok, raw = False, "%s: %s" % (type(exc).__name__, exc)
            if ok is True:
                status, reason = True, ""
                if attempt:
                    print("✅ %s 已恢复（第 %d 次探活），判定为风控瞬态" % (pin, attempt + 1))
                break
            if ok is None:
                # 探活被频控：继续按退避重探，重探完仍频控就标“未知”，不写告警
                status, reason = None, raw
                print("… %s 探活被频控，稍后重探" % pin)
                continue
            status, reason = False, raw
        if status is None:
            print("⚠️ 主 Cookie %s 探活被频控，本轮不下结论（不算失效）" % pin)
            unknown_main.append({"pin": pin, "raw": reason})
        elif status:
            print("✅ 主 Cookie %s 有效" % pin)
            if item and item.get("status") == 1:
                api("PUT", "/open/envs/enable", [item["id"]])
                print("   环境变量 %s 之前被停用，已自动重新启用" % pin)
        else:
            print("❌ 主 Cookie %s 失效：%s" % (pin, reason))
            bad.append({"pin": pin, "raw": reason, "env_id": (item or {}).get("id"),
                        "cookie": cookie})

    # 确认失效前复核：本轮跑得久，面板里的 key 可能已被保活刷新，用最新值再探一次
    bad, fixed_main = recheck_before_confirm(bad, latest_cookie, check_main)

    web_bad = []
    webs = web_accounts()
    web_env_missing = not webs
    if web_env_missing:
        print("⚠️ WEBJD_COOKIE 未配置或为空：网页签到中心/自动评价会跳过")
    for cookie, pin, item in webs:
        status = None
        reason = ""
        for attempt, delay in enumerate((0, 30)):
            if delay:
                print("… 网页 Cookie %s 重探一次（等 %ds）" % (pin, delay))
                time.sleep(delay)
            try:
                ok, hard_bad, reason = web_check(cookie)
            except Exception as exc:
                ok, hard_bad, reason = False, False, "%s: %s" % (type(exc).__name__, exc)
            status = ok
            if ok or hard_bad:
                break
        if status:
            print("✅ 网页 Cookie %s 有效" % pin)
            if item and item.get("status") == 1:
                api("PUT", "/open/envs/enable", [item["id"]])
                print("   WEBJD_COOKIE 之前被停用，已自动重新启用")
        else:
            print("❌ 网页 Cookie %s 失效：%s" % (pin, reason))
            web_bad.append({"pin": pin, "raw": reason, "env_id": (item or {}).get("id")})

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    main_bad_pins = {b["pin"] for b in bad}
    web_bad_pins = {b["pin"] for b in web_bad}
    main_pins_all = {p for _, p, _ in accounts}
    web_pins_all = {p for _, p, _ in webs}
    consistency, only_pins = env_consistency(main_pins_all, web_pins_all)
    if consistency:
        print("⚠️ 环境变量不一致：" + json.dumps(consistency, ensure_ascii=False))

    history_add({
        "time": now,
        "ok": not bad and not web_bad,
        "bad": [b["pin"] for b in bad],
        "web_ok": not web_bad,
        "web_bad": [b["pin"] for b in web_bad],
        "web_env_missing": web_env_missing,
        "unknown_main": [u["pin"] for u in unknown_main],
        "env_consistency": consistency,
        "only_pins": only_pins,
    })

    prev = load_notify_state()
    prev_main = set(prev.get("main_bad") or [])
    prev_web = set(prev.get("web_bad") or [])
    # 连续两次确认才算失效：单次判失效只累计 streak，避免一次抖动就把补跑锁死、把人叫醒
    streak_main = dict(prev.get("main_bad_streak") or {})
    streak_web = dict(prev.get("web_bad_streak") or {})
    unknown_pins = {u.get("pin") for u in unknown_main}
    for pin in main_pins_all:
        if pin in main_bad_pins:
            streak_main[pin] = int(streak_main.get(pin, 0)) + 1
        elif pin not in unknown_pins:
            streak_main.pop(pin, None)
    for pin in web_pins_all:
        if pin in web_bad_pins:
            streak_web[pin] = int(streak_web.get(pin, 0)) + 1
        else:
            streak_web.pop(pin, None)
    confirmed_main = {pin for pin, num in streak_main.items() if int(num) >= 2}
    confirmed_web = {pin for pin, num in streak_web.items() if int(num) >= 2}
    pending_main = main_bad_pins - confirmed_main
    pending_web = web_bad_pins - confirmed_web
    if pending_main or pending_web:
        print("⏳ 首轮判失效、等下一轮确认：主 %s / 网页 %s" % (
            "、".join(sorted(pending_main)) or "无", "、".join(sorted(pending_web)) or "无"))
        append_event("pending", pending_main, pending_web)
    new_main = confirmed_main - prev_main
    new_web = confirmed_web - prev_web
    rec_main = prev_main - confirmed_main
    rec_web = prev_web - confirmed_web

    if new_main or new_web:
        lines = []
        if new_main:
            lines.append("主 Cookie：" + "、".join(sorted(new_main)))
        if new_web:
            lines.append("网页 Cookie：" + "、".join(sorted(new_web)))
        push_message("JDOOK Cookie 失效", "\n".join(lines) + "\n请到青龙更新对应环境变量。")
        append_event("invalid", new_main, new_web)
    if rec_main or rec_web:
        lines = []
        if rec_main:
            lines.append("主 Cookie 已恢复：" + "、".join(sorted(rec_main)))
        if rec_web:
            lines.append("网页 Cookie 已恢复：" + "、".join(sorted(rec_web)))
        push_message("JDOOK Cookie 已恢复", "\n".join(lines))
        append_event("recovered", rec_main, rec_web)
    prev_issues = json.dumps(prev.get("env_consistency") or {}, sort_keys=True, ensure_ascii=False)
    cur_issues = json.dumps(consistency, sort_keys=True, ensure_ascii=False)
    if consistency and prev_issues != cur_issues:
        push_message(
            "JDOOK 环境变量不一致",
            json.dumps(consistency, ensure_ascii=False, indent=1)
            + "\n\n主 Cookie 账号：" + "、".join(sorted(main_pins_all)),
        )

    save_notify_state({
        "checked_at": now,
        "main_bad": sorted(confirmed_main),
        "web_bad": sorted(confirmed_web),
        "main_valid": not confirmed_main,
        "web_valid": not confirmed_web,
        "main_bad_streak": {k: int(v) for k, v in streak_main.items()},
        "web_bad_streak": {k: int(v) for k, v in streak_web.items()},
        "main_pending": sorted(pending_main),
        "web_pending": sorted(pending_web),
        "main_pins": sorted(main_pins_all),
        "env_consistency": consistency,
    })

    confirmed_bad = [item for item in bad if item.get("pin") in confirmed_main]
    confirmed_web_bad = [item for item in web_bad if item.get("pin") in confirmed_web]
    if not confirmed_bad and not confirmed_web_bad:
        if os.path.exists(ALERT):
            os.remove(ALERT)
            print("已清除告警")
        return 0

    payload = {"time": now, "ts": int(time.time()), "accounts": confirmed_bad,
               "web": confirmed_web_bad, "hits": 0}
    if os.path.exists(ALERT):
        try:
            with open(ALERT, encoding="utf-8") as fh:
                old = json.load(fh)
            payload["hits"] = int(old.get("hits", 0)) + 1
            payload["first_fail"] = old.get("first_fail") or old.get("time")
        except Exception:
            pass
    payload.setdefault("first_fail", now)
    tmp = ALERT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, ALERT)
    print("已写告警 %s（连续第 %d 次）" % (ALERT, payload["hits"]))
    return 2


if __name__ == "__main__":
    sys.exit(main())
