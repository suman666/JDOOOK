# -*- coding: utf-8 -*-
"""把 _payload 里写死的作者助力号换成自己的号。

用法（在仓库根目录执行）：
    python3 tools/patch_payload.py                 # 预览
    python3 tools/patch_payload.py --write         # 真正改写 _payload/*.bin
    python3 tools/patch_payload.py --write --pin jd_xxxx

默认把 `jd_60427e59ee594`（上游作者号）替换成环境变量 `MY_JD_PIN`，
没有就用本文件里的 DEFAULT_PIN。
新增需替换的目标：往 TARGETS 里加 (payload 文件名, 旧字符串模板, 新字符串模板)。
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from _aes import decrypt, encrypt  # noqa: E402
from _key import KEY  # noqa: E402

UPSTREAM_PIN = "jd_60427e59ee594"
DEFAULT_PIN = os.environ.get("MY_JD_PIN", "jd_6b17c72cd765b")

# (payload 文件, 需要替换的模板, 说明)
TARGETS = [
    ("jd_jdjx.py.bin", 'AUTHOR_PIN = "{old}"', "京东惊喜：助力目标"),
    ("jd_xqmh.py.bin", 'ASSIST_PIN = "{old}"', "新奇盲盒：助力目标"),
    ("jd_xqmh.py.bin", 'DEFAULT_TICKET = ("{old}",', "新奇盲盒：票数任务大号"),
]


def patch(blob_path, old_tpl, new_pin, old_pin, write):
    with open(blob_path, "rb") as fh:
        blob = fh.read()
    src = decrypt(KEY, blob).decode("utf-8")
    old = old_tpl.format(old=old_pin)
    new = old_tpl.format(old=new_pin)
    if new in src:
        return "已是目标值，跳过"
    if old not in src:
        return "未找到模板，跳过"
    src = src.replace(old, new)
    out = encrypt(KEY, src.encode("utf-8"))
    decrypt(KEY, out)  # 自检
    if write:
        with open(blob_path, "wb") as fh:
            fh.write(out)
        return "已改写"
    return "待改写"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="真正写入")
    ap.add_argument("--pin", default=DEFAULT_PIN, help="目标助力 pin")
    args = ap.parse_args()
    if args.pin == UPSTREAM_PIN:
        print("目标 pin 与上游作者号相同，拒绝执行")
        return 2
    print("目标 pin:", args.pin, "| 模式:", "写入" if args.write else "预览")
    for name, tpl, desc in TARGETS:
        path = os.path.join(ROOT, "_payload", name)
        if not os.path.exists(path):
            print("  %-22s %s" % (name, "文件不存在"))
            continue
        print("  %-22s %-14s %s" % (name, desc, patch(path, tpl, args.pin, UPSTREAM_PIN, args.write)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())