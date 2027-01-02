# -*- coding: utf-8 -*-
"""幂等补丁：裂变抽奖段支持环境变量 linkId 覆盖，并在本期下线时优雅跳过。

用法（仓库根目录执行）：
    python3 tools/patch_lottery_skip.py            # 预览
    python3 tools/patch_lottery_skip.py --write    # 写入并重封 _payload

逻辑：会场签到/浏览照常跑；抽奖段仅在遇到 data does not exist 时优雅跳过，
其它异常（如火爆）照常抛出；新一期活动可用 JD_AIZB_LINK_ID / JD_CJYHL_LINK_ID 覆盖 linkId。
"""
import argparse
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from _aes import decrypt, encrypt  # noqa: E402
from _key import KEY  # noqa: E402

MARKER = "跳过抽奖段；签到/浏览已正常完成"

PATCHES = {
    "jd_aizb.py.bin": (
        'LINK_ID = "NSQSfVYLpEfSOmdbM1aByQ"',
        'LINK_ID = (os.environ.get("JD_AIZB_LINK_ID") or "NSQSfVYLpEfSOmdbM1aByQ").strip()',
        "    LotteryClient(cookie).run()",
        "    try:\n        LotteryClient(cookie).run()\n    except ApiError as exc:\n"
        "        if \"data does not exist\" in str(exc):\n"
        "            print(\"裂变抽奖段本期未开放或已下线（data does not exist），" + MARKER + "\")\n"
        "        else:\n            raise",
    ),
    "jd_cjyhl.py.bin": (
        'LINK_ID = "6l8gLCDM8lvssBmaBPCvzQ"',
        'LINK_ID = (os.environ.get("JD_CJYHL_LINK_ID") or "6l8gLCDM8lvssBmaBPCvzQ").strip()',
        "            info = self.open_home()\n",
        "            try:\n                info = self.open_home()\n            except ApiError as exc:\n"
        "                if \"data does not exist\" in str(exc):\n"
        "                    print(\"裂变抽奖段本期未开放或已下线（data does not exist），" + MARKER + "\")\n"
        "                    return\n                raise\n",
    ),
}


def patch_text(name, src):
    if MARKER in src:
        return src, "已是目标状态"
    old_link, new_link, old_call, new_call = PATCHES[name]
    for old in (old_link, old_call):
        if src.count(old) != 1:
            raise RuntimeError("%s 模板匹配异常（上游可能改版）：%r" % (name, old[:50]))
    src = src.replace(old_link, new_link, 1).replace(old_call, new_call, 1)
    if "import os\n" not in src:
        for anchor in ("import time\n", "import re\n"):
            if anchor in src:
                src = src.replace(anchor, "import os\n" + anchor, 1)
                break
        else:
            raise RuntimeError("%s 缺少 import 锚点" % name)
    compile(src, name, "exec")
    return src, "已打补丁"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    rc = 0
    for name in PATCHES:
        p = os.path.join(ROOT, "_payload", name)
        src = decrypt(KEY, io.open(p, "rb").read()).decode("utf-8")
        try:
            new_src, msg = patch_text(name, src)
        except Exception as exc:
            print("  %-18s 失败：%s" % (name, exc))
            rc = 1
            continue
        if args.write and msg != "已是目标状态":
            out = encrypt(KEY, new_src.encode("utf-8"))
            assert decrypt(KEY, out).decode("utf-8") == new_src
            tmp = p + ".tmp"
            io.open(tmp, "wb").write(out)
            os.chmod(tmp, 0o644)
            os.replace(tmp, p)
        print("  %-18s %s%s" % (name, msg, "（已写入）" if args.write and msg != "已是目标状态" else ""))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
