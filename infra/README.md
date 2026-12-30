# infra —— 自建运维设施（非上游脚本）

这里放的是**跑在青龙里的自研组件**，上游仓库没有。升级/换机时按下面的路径部署，避免每次重写。

## 目录与部署位置

| 本仓库路径 | 青龙宿主机路径（容器内 `/ql/data/...`） | 作用 |
|---|---|---|
| `infra/jdook_dashboard/build_dashboard.py` | `/opt/qinglong/data/jdook_dashboard/build_dashboard.py` | 收益面板构建（cron 60，`*/5`，用绝对路径调用） |
| `infra/jdook_dashboard/jdook_common.py` | `/opt/qinglong/data/jdook_dashboard/jdook_common.py` | 面板公共库：读青龙数据库、探测 JDOOK 目录、生成静态页 |
| `infra/scripts/jd_status.py` | `/opt/qinglong/data/scripts/jd_status.py` | 状态汇总（cron 1633） |
| `infra/scripts/jd_runtime_watchdog.py` | `/opt/qinglong/data/scripts/jd_runtime_watchdog.py` | 运行超时看门狗（cron 1580） |
| `infra/scripts/jd_cookie_guard.py` | `/opt/qinglong/data/scripts/jd_cookie_guard.py` | Cookie 守护（cron 330） |
| `infra/scripts/rerun_jd_failed.py` | `/opt/qinglong/data/scripts/rerun_jd_failed.py` | 失败补跑（cron 1389） |
| `infra/scripts/gen_task_limits.py` | `/opt/qinglong/data/scripts/gen_task_limits.py` | 阈值表重算 |

部署时注意：属主 `root:root`、权限 `644`；`ubuntu` 对 `/opt/qinglong/data` 无写权限，用 `sudo -n cp`。

## 关键约定（血泪经验）

1. **备份不要放 `scripts/` 下**。`jdook_common.detect_jdook_dir()` 早期版本会"取 scripts 里第一个像 JDOOK 的目录"，备份结构同构就会被误认，导致面板读不到任务、`latest.json` 永不刷新（2026-12-30 真实踩坑，面板显示 `0/67`）。请放 `/opt/qinglong/data/backup/`。
2. **目录探测现在按优先级**：`JDOOK_DIR` 环境变量 → 青龙 `Crontabs.command` 里的 `task <dir>/jd_*.py` → 扫 `scripts/`（排除 `bak/backup/old/copy/tmp/test/sync-20` 命名）→ 兜底 `suman666_JDOOOK_main`。
3. **看门狗分级停任务**：`stall`（原样刷屏）> `idle`（日志 ≥45 分钟无新行）> `hard_cap`（超硬顶）会真正杀；**`overtime` 且日志 3 分钟内仍有新行 → 只标记 `over_soft`，不杀**，避免杀掉正在干活的慢任务。
4. **面板"无变化就跳过"**：`build_dashboard.py` 比对签名，必要时用 `--force` 强制重建。

## 部署后自检

```bash
# 1) 面板能否认出正确目录（应打印 /ql/data/scripts/suman666_JDOOOK_main）
sudo -n docker exec qinglong python3 -c "import sys;sys.path.insert(0,'/ql/data/jdook_dashboard');import jdook_common as j;print(j.JDOOK_DIR)"

# 2) 强制重建一次面板
sudo -n docker exec qinglong python3 /ql/data/jdook_dashboard/build_dashboard.py --force

# 3) 看门狗干跑（不杀任务）
sudo -n docker exec -e QL_CLIENT_ID=... -e QL_CLIENT_SECRET=... qinglong python3 /ql/data/scripts/jd_runtime_watchdog.py --dry-run
```