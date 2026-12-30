# JDOOOK 收益面板 · 青龙部署说明

这是一个**只读**的收益与任务面板。不改青龙、不换青龙，不申请额外端口：
它把页面放到青龙自带的前端静态目录 `/ql/static/dist/jdook/`，通过青龙现有的 5700 端口访问。

## 一、面板内容

- **总览**：今日京豆、红包、水滴、收获值、累计、活跃日均、近 14 天京豆趋势、今日 Top 10 活动、近 7 天明细。
- **账号**：从 JDOOOK 账号缓存读取的账号列表和今日收益；不读取/不展示 Cookie、User-Agent、eid、wg-token、uuid、unionId 等敏感字段。
- **任务**：读取青龙数据库中的 JDOOOK 定时任务和今日执行统计。
- **日志**：读取 `/ql/data/log` 中 JDOOOK 相关任务的最新日志尾部。
- **汇总**：一键生成每日汇总文本并复制；可另配 WxPusher 极简推送。

## 二、安装前设置

在青龙 **环境变量** 中新增（`自动拆分` 选 **否**）：

| 名称 | 值 | 说明 |
|---|---|---|
| `JDOOK_DASHBOARD_PASSWORD` | 你自己设定的强密码 | **强烈建议设置**。设置后 `data.json` 为 AES-GCM 加密，打开页面时输入密码解锁。不设置则数据明文展示。 |
| `WXPUSHER_SPT` | `SPT_...` | 可选。WxPusher 极简推送令牌；不填则推送任务自动跳过。不要把这个值发给别人。 |
| `JDOOK_DASHBOARD_TITLE` | 可选，如 `我的京东面板` | 面板标题。 |

JDOOOK 相关环境变量（`JD_COOKIE`、`KDXG_UNIONID`、`WEBJD_COOKIE` 等）保持原样。

## 三、上传安装脚本

本包提供一个**单文件安装器**：`install_jdook_dashboard.py`。

1. 打开青龙面板 → **脚本管理** → 上传（或新建文件）`install_jdook_dashboard.py`，保存在 `/ql/data/scripts/` 下。
2. 打开青龙面板 → **定时任务** → 新建一个临时任务：
   - 名称：`JDOOK面板-安装`
   - 命令：`python3 /ql/data/scripts/install_jdook_dashboard.py`
   - 定时规则：随便填一个合法规则，例如 `0 0 1 1 *`
   - 保存后手动点 **运行一次**。
3. 日志里看到“面板已安装”“加密: True”等字样后，这个临时任务可以禁用或删除。

安装器会把源码写到 `/ql/data/jdook_dashboard/`，并首次生成 `/ql/static/dist/jdook/` 下的页面和 `data.json`。

> 如果青龙脚本管理只能上传源码目录，也可以把 `jdook-dashboard.tar.gz` 传到服务器解压后，用 `sh install_jdook_dashboard.sh` 安装。

## 四、建立两个定时任务

在青龙 **定时任务** 中再建两个任务（命令中路径固定）：

### 1. 刷新面板

| 项 | 值 |
|---|---|
| 名称 | `JDOOOK收益面板-刷新` |
| 命令 | `python3 /ql/data/jdook_dashboard/build_dashboard.py` |
| 定时规则 | `*/15 * * * *` |

它会读取 JDOOOK 收益缓存、青龙任务库和最新日志，刷新页面数据，并维护 180 天的收益历史归档。

### 2. WxPusher 每日推送（可选）

| 项 | 值 |
|---|---|
| 名称 | `JDOOOK收益面板-推送` |
| 命令 | `python3 /ql/data/jdook_dashboard/push_wxpusher.py` |
| 定时规则 | `55 23 * * *` |

前提是已设置 `WXPUSHER_SPT`。没有配置时运行会打印“跳过推送”，不会报错。推送内容为 Markdown 每日汇总，标题类似：

```text
JDOOOK 2026-12-16 京豆352 水滴2937 成功48/54
```

## 五、打开页面

浏览器打开：

```text
http://<你的青龙地址>:5700/jdook/
```

例如青龙是 `http://192.168.1.10:5700`，就打开 `http://192.168.1.10:5700/jdook/`。

若设置了 `JDOOK_DASHBOARD_PASSWORD`，页面会先显示密码框；输入密码后显示数据。密码只存在当前浏览器页面内存里，不写 localStorage。

## 六、数据来源与限制

- 收益：`JDOOOK/cache/earnings/<pt_pin>.json`
- 账号：`JDOOOK/cache/accounts/<pt_pin>.json`，只取 `pt_pin`、昵称、验证状态/时间
- 任务：`/ql/data/db/database.sqlite` 的 `Crontabs`、`CrontabStats`（自动识别表名）
- 日志：`/ql/data/log/` 下 JDOOOK 相关目录的最新日志尾部
- JDOOOK 本身只保留约 **3 天**的日收益，面板会每 15 分钟把数据快照归档到 `jdook_dashboard/state/history.json`，保留 180 天，所以 **14 天趋势需要从安装后开始积累**；刚安装时只会看到现有 3 天数据。
- 青龙的 `CrontabStats` 没有独立的超时字段，面板的超时数显示 0；失败次数来自青龙统计。
- 页面是只读的，不能从网页直接执行/停止青龙任务。
- `data.json` 和 `/ql/static/dist/jdook/` 是青龙自带的可公开静态路径。**一定要设置 `JDOOK_DASHBOARD_PASSWORD`**，否则知道地址的人都能看到收益数据。

## 七、常见问题

- **页面 404**：青龙版本的前端目录不是 `/ql/static/dist`，或前端被替换过。可设置环境变量 `JDOOK_DASHBOARD_STATIC=/实际的前端目录/jdook` 后重跑刷新任务。
- **任务页显示未读取到青龙数据库**：在环境变量设置 `JDOOK_DASHBOARD_QLDB=/ql/data/db/database.sqlite`（按实际路径）后重跑。
- **JDOOOK 目录不是默认路径**：设置 `JDOOK_DIR=/ql/data/scripts/实际目录名`。
- **刷新任务日志里显示“警告: 未设置 JDOOK_DASHBOARD_PASSWORD”**：添加密码变量后重跑，页面会切换为加密模式。
- **改密码**：修改环境变量值后重跑刷新任务即可，页面旧密码失效。
- **日志/任务列为 0**：确认青龙数据库已启用统计，且 JDOOOK 任务的命令中包含 `JDOOK` 或目录名；可用 `JDOOK_TASK_MATCH=addasx233_JDOOK_main` 追加匹配关键字。
- **推送没收到**：检查 `WXPUSHER_SPT` 环境和运行日志；SPT 是私密凭证，失效时重新扫码获取。


---

## v2 更新（2026-12-16）
- 总览新增「今日任务完成情况」：完全成功 / 部分失败 / 失败 / 未运行，及今日执行次数和成功率。
- 统计口径自动排除核查/服务任务：一键完成、收益统计、豆子7天统计、JDOOK收益面板-刷新、JDOOK修复-青龙令牌。
- 任务页可筛选（成功 / 部分失败 / 失败 / 未运行）并搜索，附今日京豆、最近结果、耗时。
- 新增「活动」页：今日全部活动收益明细与占比。
- 日志页显示每条日志的成功/失败与耗时。
- 页面每 30 秒自动刷新；刷新任务建议改为每分钟一次。
