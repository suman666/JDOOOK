#!/bin/sh
# 在青龙容器内执行：把本目录安装到 /ql/data/jdook_dashboard 并刷新一次。
set -eu
SRC="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BASE="${JDOOK_DASHBOARD_DIR:-/ql/data/jdook_dashboard}"
mkdir -p "$BASE/state" "$BASE/vendor"
cp -f "$SRC/jdook_common.py" "$BASE/jdook_common.py"
cp -f "$SRC/build_dashboard.py" "$BASE/build_dashboard.py"
cp -f "$SRC/push_wxpusher.py" "$BASE/push_wxpusher.py"
cp -f "$SRC/encrypt_payload.js" "$BASE/encrypt_payload.js"
cp -f "$SRC/index.html" "$BASE/index.html"
cp -f "$SRC/vendor/jdook-crypto.min.js" "$BASE/vendor/jdook-crypto.min.js"
cp -f "$SRC/README-面板部署.md" "$BASE/README-面板部署.md" 2>/dev/null || true
chmod 700 "$BASE" "$BASE/state" 2>/dev/null || true
python3 "$BASE/build_dashboard.py"
echo "面板已安装到 $BASE"
echo "访问地址: http://<青龙地址>:5700/jdook/"
