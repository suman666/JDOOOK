#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""京东家居馆（新接口 jjg_* 版，移植自 weiyongling/qx 家的 jd_jjg_task 思路）"""
import base64, json, os, random, string, sys, time
import urllib.parse, urllib.request

ACTIVITY_ID = "4"
ACTIVITY_URL = "https://pro.m.jd.com/mall/active/4SitPQagKibGQK1HX7J83sroHj5x/index.html"
PROJ_DOTASK = "8HoEASbP7wrRmmLitaDHK1LJEWf"
PROJ_SIGN = "2e6bqfSg5RhoFXpJC7NmLS6yojHb"
API = "https://api.m.jd.com"
CACHE_DIR = "/ql/data/scripts/suman666_JDOOOK_main/cache/accounts"
EXTRA_FILE = "/ql/data/jd_jjg_extra.json"

BEHAVIOR_TEMPLATE = json.loads("{\"kmC\":[],\"kmMD\":[],\"kmMM\":[],\"kmMMkd\":[],\"kmMMku\":[],\"kmTS\":[\"IMG,2417,108,671,y\",\"IMG,9545,104,739,y\"],\"kmTM\":[\"IMG,2456,108,668,y\",\"IMG,2476,108,662,y\",\"IMG,2491,107,654,y\",\"IMG,2506,106,642,y\",\"IMG,2522,102,618,y\",\"IMG,2540,101,621,y\",\"IMG,2554,99,628,y\",\"IMG,2563,98,628,y\",\"IMG,2571,97,629,y\",\"IMG,2587,96,629,y\",\"IMG,2596,96,630,y\",\"IMG,2604,95,630,y\",\"IMG,2613,94,631,y\",\"IMG,2630,92,630,y\",\"IMG,2648,90,629,y\",\"IMG,2664,89,628,y\",\"IMG,2681,87,629,y\",\"IMG,2697,86,628,y\",\"IMG,2720,85,629,y\",\"IMG,2746,84,629,y\",\"IMG,2762,84,629,y\",\"IMG,2781,83,630,y\",\"IMG,2797,83,630,y\",\"IMG,2813,83,631,y\",\"IMG,2830,82,631,y\",\"IMG,2849,82,630,y\",\"IMG,2862,82,631,y\",\"IMG,2879,82,631,y\",\"IMG,2896,81,630,y\",\"IMG,2913,81,631,y\",\"IMG,3005,80,631,y\",\"IMG,9591,100,728,y\",\"IMG,9607,101,727,y\",\"IMG,9706,82,715,y\",\"IMG,9805,64,716,y\",\"IMG,9907,50,716,y\",\"IMG,10007,39,716,y\"],\"kmI\":[],\"kmMC\":\"\",\"kmMCF\":\"\",\"initTs\":1796269559767,\"reTs\":1796269571775,\"kmTEC\":39,\"kmIEC\":58,\"wc\":0,\"wd\":0,\"l\":\"zh-CN\",\"ls\":\"zh-CN\",\"ml\":2,\"pl\":5,\"ua\":\"jdapp;iPhone;16.1.90;;;M/5.0;appBuild/171240;jdSupportDarkMode/0;lang/zh_CN;ctype/0;site/CN;ccy/CNY;elder/0;ef/1;ep/%7B%22ciphertype%22%3A5%2C%22cipher%22%3A%7B%22ud%22%3A%22EJCmZNLwDNczYtCnEJO4ZNrrYtO3CNSyDJGzC2UzCNUzDzC0CWSnYq%3D%3D%22%2C%22sv%22%3A%22CtYkDs4y%22%2C%22iad%22%3A%22%22%7D%2C%22ts%22%3A1796269557%2C%22hdid%22%3A%22JM9F1ywUPwflvMIpYPok0tt5k9kW4ArJEU3lfLhxBqw%3D%22%2C%22version%22%3A%221.0.3%22%2C%22appname%22%3A%22com.360buy.jdmobile%22%2C%22ridx%22%3A-1%7D;Mozilla/5.0 (iPhone; CPU iPhone OS 26_6_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148;supportJDSHWK/1;\",\"pp\":{\"p1\":\"jd_jZqHNzAoJQGr\"},\"webglFp\":\"fa994290ccc9643f07f9eb17ddcabb6c\",\"extend\":{\"wd\":0,\"l\":0,\"ls\":5,\"wk\":0,\"bu3\":59,\"bu4\":0,\"bu5\":0,\"bu6\":31,\"bu7\":0,\"bu8\":0,\"bu9\":0,\"bu12\":-8,\"uuid\":\"1796089215851604171668\",\"memory\":-1,\"vendor\":\"Apple Computer, Inc.\",\"promise\":0,\"connection\":0,\"notjdip\":\"\",\"winkeynum\":467,\"scripttagnum\":66,\"winkey\":\"h5ExtraPerfDataCb,getComputedStyle,webkitRequestAnimationFrame,$preload,captureEvents,status,collectConfig,jdmataData,ifloorRenderTime,isStatic,postMessage,siteId,iOpenJsonp,createImageBitmap,__sgm__oldFetch,atobFill,getJsToken,outerWidth,ihubFloorModuleRegistered,babel\",\"wur\":\"Apple GPU\",\"position\":0,\"v\":\"20260818\",\"eidfrom\":3,\"paste\":\"\",\"msg\":\"\",\"historyfailed\":\"{}\"},\"pp1\":\"\",\"bu1\":\"_$fV@https://storage.360buyimg.com/webcontainer/main/js-security-v3-rac.js:7:2312\",\"canvas\":\"625adfdb8bbe99819c07ef706577a30e\",\"ccn\":4,\"lsc\":1,\"ssc\":1,\"csc\":1,\"tz\":\"Asia/Shanghai\",\"pld\":\"PDF Viewer,Chrome PDF Viewer,Chromium PDF Viewer,Microsoft Edge PDF Viewer,WebKit built-in PDF\",\"notjd\":\"\",\"extension\":\"\",\"eidfrom\":3,\"eid\":\"UF2KZ4EWWVAEJRVLS7SHL2GTDKP7T7QJBXHJKTSII74NBQZPXEEYEHDGZZUFEM5EKZJOCYML3QWOOWL7MITRJWKVVQ\",\"jsToken\":\"jdd03UF2KZ4EWWVAEJRVLS7SHL2GTDKP7T7QJBXHJKTSII74NBQZPXEEYEHDGZZUFEM5EKZJOCYML3QWOOWL7MITRJWKVVQAAAANCIED2CCAAAAAACPOUBK6WARUKCEX\",\"num\":2,\"labels\":[{\"t\":1796269562153,\"e\":3600,\"v\":\"F4\"}],\"plabel\":{\"t\":1796269526667,\"e\":3600,\"v\":\"xjjxjVAELV\"},\"glabels\":[],\"random\":\"W0zl6nKRgRZU\"}")
RISK_DEFAULT = {"jdkey": "930d0f473b31918d8ab170225433e30537341b1b", "shshshfpb": "BApXWcjgPQsdAJUi8Jvyh1nv32iG-BVQmBiYpMXk89xJ1PdZfQozsgzLFlgr1GbdUYV3X-KjnsaxmcLg87_gPs9ojM1q0r0f7pJA", "jmafinger": "JD0211d47dH8G5BfIiPT1794968476666071JBZ6wvm2Z-e2YEgZBJ7Apl4SjBeM_4tjgZ7Tl8LlOpP4Dpqs3cArhw18ZunmCi-d4rUpfE0vl0rfm34AKL2TDvFngDxwRITeRMM24nzT8XhSmBOTLAPRSy-ddJRUhum0g4d7dv~BApXW6sh978RDZaMftXzfJT9D2AeZkoI5FHV1HDRX9xJ1PdZfQozsgzLFlgr1GbdUYV3X-KjnsaxmcLg87_gPs9ojM1q0rzVwCN4", "shshshfpa": "3fd3e6ac-d4bb-4f62-c93e-b35605c3e5fc-1764683656"}

START = time.time()
BUDGET = 360          # 秒


def enc(s):
    return urllib.parse.quote(str(s), safe="")


def rand_hex(n):
    return "".join(random.choice("0123456789abcdef") for _ in range(n))


def rand_str(n):
    t = string.ascii_letters + string.digits
    return "".join(random.choice(t) for _ in range(n))


def now_ms():
    return int(time.time() * 1000)


def sleep(ms):
    time.sleep(ms / 1000.0 + random.random() * 0.3)


def load_extra():
    try:
        return json.load(open(EXTRA_FILE))
    except Exception:
        return {}


def load_accounts():
    ck = os.environ.get("JD_COOKIE", "")
    out = []
    for line in ck.splitlines():
        line = line.strip()
        if "pt_key=" not in line:
            continue
        p = {}
        for part in line.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                p[k.strip()] = v.strip()
        if p.get("pt_key") and p.get("pt_pin"):
            out.append(p)
    return out


class Ctx(object):
    def __init__(self, acc, extra):
        self.pt_key = acc["pt_key"]
        self.pt_pin = acc["pt_pin"]
        self.cookie = "pt_key=%s;pt_pin=%s;" % (self.pt_key, self.pt_pin)
        for name in ("shshshfpa", "shshshfpb"):
            if extra.get(name):
                self.cookie += "%s=%s;" % (name, extra[name])
        self.profile = {}
        try:
            for fn in os.listdir(CACHE_DIR):
                if fn.endswith(".json"):
                    d = json.load(open(os.path.join(CACHE_DIR, fn)))
                    if d.get("pt_pin") == self.pt_pin:
                        self.profile = d
                        break
        except Exception:
            pass
        p = self.profile
        self.ua = p.get("user_agent") or "jdapp;android;16.2.50;;;M/5.0;appBuild/103160;ef/1;"
        self.area = p.get("area") or "1_72_2799_0"
        self.os_version = str(p.get("os_version") or "14")
        self.d_model = p.get("d_model") or "PJZ110"
        self.d_brand = p.get("d_brand") or "OnePlus"
        self.openudid = p.get("openudid") or p.get("uuid") or rand_hex(28)
        self.client_version = p.get("client_version") or "16.2.50"
        scr = str(p.get("screen") or "360*792")
        self.screen = scr.replace("*", ",")
        self.client = "android" if "android" in self.ua.lower() else "apple"
        self.risk = dict(RISK_DEFAULT)
        for k in ("jdkey", "shshshfpb", "shshshfpa", "jmafinger"):
            if extra.get(k):
                self.risk[k] = extra[k]

    # ---------------- http ----------------
    def post(self, url, data, extra_headers=None, timeout=25):
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://pro.m.jd.com",
            "Referer": ACTIVITY_URL,
            "User-Agent": self.ua,
            "Cookie": self.cookie,
        }
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data.encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            return json.dumps({"code": -1, "msg": str(e)[:100]})

    def get(self, url, timeout=20):
        headers = {"User-Agent": self.ua, "Cookie": self.cookie, "Referer": ACTIVITY_URL}
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            return ""

    # ---------------- 业务接口 ----------------
    def form(self, fn, body_str, t):
        return "&".join([
            "functionId=" + enc(fn),
            "body=" + enc(body_str),
            "appid=home-marketing",
            "loginType=2",
            "area=" + enc(self.area),
            "client=" + self.client,
            "osVersion=" + enc(self.os_version),
            "networkType=wifi",
            "d_model=" + enc(self.d_model),
            "d_brand=" + enc(self.d_brand),
            "screen=" + enc(self.screen),
            "openudid=" + enc(self.openudid),
            "clientVersion=" + enc(self.client_version),
            "t=" + str(t),
        ])

    def api(self, fn, body_obj):
        body_str = json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False)
        t = now_ms()
        form = self.form(fn, body_str, t)
        url = API + "/api?" + form
        raw = self.post(url, form)
        try:
            return json.loads(raw)
        except Exception:
            return {"code": -2, "msg": raw[:200]}

    def risk_post(self, fn, appid, body_obj):
        t = str(now_ms())
        body = "appid=%s&functionId=%s&t=%s&body=%s&client=h5&clientVersion=16.1.83" % (
            enc(appid), enc(fn), t, enc(json.dumps(body_obj, separators=(",", ":"))))
        return self.post(API + "/", body, timeout=20)

    # ---------------- 风控 ----------------
    def behavior_report(self):
        tpl = json.loads(json.dumps(BEHAVIOR_TEMPLATE))
        now = now_ms()
        dwell = 12000 + random.randint(0, 6000)
        tpl["reTs"] = now
        tpl["initTs"] = now - dwell
        tpl["ua"] = self.ua
        if isinstance(tpl.get("labels"), list):
            for l in tpl["labels"]:
                if isinstance(l, dict):
                    l["t"] = now - dwell + 2000
        if isinstance(tpl.get("plabel"), dict):
            tpl["plabel"]["t"] = now - dwell - 2000
        tpl["random"] = rand_str(12)
        raw = json.dumps(tpl, separators=(",", ":"), ensure_ascii=False)
        encd = urllib.parse.quote("".join(chr(ord(ch) ^ 5) for ch in raw), safe="")
        body = "data=" + encd
        return self.post("https://cactus.jd.com/behavior_report", body, timeout=20)

    def establish_session(self, item_url):
        self.get(item_url)
        sleep(1200)
        self.behavior_report()
        sleep(600)
        self.risk_post("getPageConfig", "risk_h5_info", {
            "sessionId": rand_hex(32), "businessId": "babel-core-disposal",
            "pageUrl": item_url, "platform": "h5", "isJdApp": True})
        sleep(450)
        self.risk_post("getTokenC", "risk_h5", {
            "appname": "50888", "jdkey": self.risk["jdkey"],
            "whwswswws": self.risk["shshshfpb"],
            "body": {"platform": "1", "version": "7.2.0",
                     "hs": rand_hex(4).upper(), "assoId": ""}})
        sleep(450)
        w, h = (self.screen.split(",") + ["844", "390"])[:2]
        now = now_ms()
        inner = {
            "sid": rand_hex(32), "squence": "1", "create_time": str(now),
            "page_name": base64.b64encode(item_url.encode()).decode(),
            "page_param": "", "pv_referer": "", "outersize": self.screen,
            "isevalhook": False, "browser_info": rand_hex(32),
            "shshshfpa": self.risk["shshshfpa"], "whwswswws": self.risk["shshshfpb"],
            "ecflag": "e", "jdkey": self.risk["jdkey"], "isJdApp": True,
            "jmafinger": self.risk["jmafinger"], "cookie_pin": "", "msdk_version": "7.2.0",
            "wid": "", "lan": "zh-CN", "scrh": int(h), "scrah": int(h),
            "scrw": int(w), "scaw": int(w), "platf": "iPhone",
            "pros": "20030107", "temp": 30 + random.randint(0, 9),
            "ll": rand_str(10), "lm": 0, "is_headless_browser": "0000",
            "hdr": True, "osv": "iOS|17.0",
            "clog": str(now) + "~" + rand_hex(8),
        }
        self.risk_post("wsgw_getinfo", "risk_h5", {
            "appname": "jdwebm_pv", "client": "h5", "jdkey": self.risk["jdkey"],
            "isJdApp": True, "jmafinger": self.risk["jmafinger"],
            "whwswswws": self.risk["shshshfpb"], "businness": "", "body": inner})
        sleep(600)

    # ---------------- 查询 & 做任务 ----------------
    def query(self):
        tasks = self.api("jjg_queryInteractiveInfoV3", {
            "activityId": ACTIVITY_ID, "isDistinguishReceivedNewUserAward": False, "reqSource": 1})
        main = self.api("jjg_mainPage", {"activityId": ACTIVITY_ID})
        return tasks, main

    def do_task(self, tid, typ, item_id, project, action_type=0, extra=None):
        body = {
            "type": typ, "encryptAssignId": tid, "itemId": str(item_id),
            "actionType": action_type, "assignId": tid,
            "encryptProjectId": project, "activityId": ACTIVITY_ID,
        }
        if extra:
            body.update(extra)
        return self.api("jjg_doInteractiveAssignment", body)


def dig(obj, key):
    if not isinstance(obj, dict):
        return None
    if key in obj and obj[key] is not None:
        return obj[key]
    for w in ("data", "result"):
        v = obj.get(w)
        if isinstance(v, dict):
            r = dig(v, key)
            if r is not None:
                return r
    return None


def is_login_error(j):
    if not isinstance(j, dict):
        return False
    try:
        code = int(j.get("code", j.get("retcode", 0)) or 0)
    except Exception:
        code = 0
    if code in (3, 1001, 1003, 1004):
        return True
    msg = str(j.get("msg") or j.get("message") or "")
    return any(s in msg for s in ("未登录", "请登录", "登录失效"))


def describe(j):
    if not isinstance(j, dict):
        return "无响应"
    if j.get("code") == 0 or j.get("success"):
        return "成功"
    return "code=%s %s" % (j.get("code"), j.get("msg") or "")



POINTS_FILE = "/ql/data/scripts/suman666_JDOOOK_main/cache/points.json"


def save_points(pin, delta):
    """活动积分单独存 points.json，避免被 account_common 的 _clean_scripts 清洗掉。"""
    try:
        if not pin or delta is None or delta <= 0:
            return
        import datetime
        today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
        data = {}
        if os.path.exists(POINTS_FILE):
            try:
                data = json.load(open(POINTS_FILE))
            except Exception:
                data = {}
        days = data.setdefault("days", {})
        day = days.setdefault(today, {})
        pinmap = day.setdefault(pin, {})
        pinmap["京东家居馆"] = max(int(pinmap.get("京东家居馆", 0) or 0), int(delta))
        tmp = POINTS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, POINTS_FILE)
    except Exception as exc:
        print("写积分失败：%s" % exc)

def run_one(acc, extra):
    c = Ctx(acc, extra)
    tasks, main = c.query()
    lst = []
    md = dig(tasks, "hdInteractiveInfoDtoMap") or {}
    if isinstance(md, dict):
        for grp in md.values():
            if isinstance(grp, dict):
                lst.extend(grp.get("assignmentList") or [])
    score = dig(main, "availableScore")
    print("账号 %s 积分=%s 任务数=%d" % (c.pt_pin, score, len(lst)))
    if is_login_error(tasks) or is_login_error(main):
        print("疑似登录失效：%s / %s" % (main.get("msg"), tasks.get("msg")))
    for t in lst:
        if not isinstance(t, dict):
            continue
        if t.get("completionFlag"):
            continue
        if time.time() - START > BUDGET:
            print("超时，提前结束")
            break
        tid = t.get("encryptAssignmentId")
        atyp = t.get("assignmentType")
        name = t.get("assignmentName") or ""
        if atyp == 5:
            sign = (t.get("ext") or {}).get("sign") or {}
            iid = sign.get("itemId") or "1"
            r = c.do_task(tid, 13, iid, PROJ_SIGN, 0)
            print("签到 %s: %s" % (name, describe(r)))
            sleep(1500)
            continue
        if atyp == 0:
            c.get(ACTIVITY_URL); sleep(1500); c.behavior_report(); sleep(600)
            r = c.do_task(tid, 11, "", PROJ_DOTASK, 0)
            print("首页访问 %s: %s" % (name, describe(r)))
            sleep(1500)
            continue
        if atyp == 3:
            fol = (t.get("ext") or {}).get("followShop") or (t.get("ext") or {}).get("followChannel") or []
            iid = (fol[0].get("itemId") if fol and isinstance(fol[0], dict) else "")
            r = c.do_task(tid, 1, iid, PROJ_DOTASK, 0)
            print("关注 %s: %s" % (name, describe(r)))
            sleep(1500)
            continue
        if atyp == 1 and (t.get("ext") or {}).get("extraType") == "shoppingActivity":
            items = (t.get("ext") or {}).get("shoppingActivity") or []
            limit = int(t.get("assignmentTimesLimit") or 1)
            wait_s = (int((t.get("ext") or {}).get("waitDuration") or 10) + 2)
            pending = [x for x in items if isinstance(x, dict) and x.get("status") == 1]
            queue = list(pending or items)
            done = int(t.get("completionCnt") or 0)
            while done < limit and queue and time.time() - START < BUDGET:
                it = queue.pop(0)
                jump = it.get("url") or ""
                r1 = c.do_task(tid, 4, it.get("itemId"), PROJ_DOTASK, 1,
                               {"ext": {"jumpUrl": jump}, "jumpUrl": jump})
                if r1.get("code") in (104, 103) or "已完成" in str(r1.get("msg") or ""):
                    print("浏览[%s] 已做过，换下一个" % (it.get("title") or it.get("itemId")))
                    continue
                if jump:
                    c.establish_session(jump)
                sleep(wait_s * 1000)
                r2 = c.do_task(tid, 4, it.get("itemId"), PROJ_DOTASK, 0)
                print("浏览[%s]: %s" % (it.get("title") or name, describe(r2)))
                if r2.get("code") == 0:
                    done += 1
                elif r2.get("code") in (104, 103):
                    pass
                elif r2.get("code") in (107, 100001):
                    break
                else:
                    queue.append(it)
                sleep(2200)
            continue
        print("跳过 %s (type=%s)" % (name, atyp))
    tasks2, main2 = c.query()
    score2 = dig(main2, "availableScore")
    print("结束：积分 %s -> %s" % (score, score2))
    try:
        save_points(c.pt_pin, (int(score2 or 0) - int(score or 0)))
    except Exception:
        pass


def main():
    extra = load_extra()
    accs = load_accounts()
    if not accs:
        print("没有 JD_COOKIE")
        return 1
    for acc in accs:
        try:
            run_one(acc, extra)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print("账号异常：%s" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
