# tools 使用说明

## patch_payload.py —— 定制载荷补丁（**只在追上游时用**）

### 它解决什么

`_payload/*.bin` 是 AES-256-CTR + HMAC 加密的脚本源码，里面写死了上游作者的京东号
（`jd_60427e59ee594`）。本仓库把它换成自己的号，避免助力名额送给作者。

**日常不需要跑。** 本仓库的 `_payload/*.bin` 已经是改好的版本，青龙直接拉就是定制版。

### 什么时候才需要跑

只有一种情况：**你把上游（`addasx233/JDOOOK` 或 `suman666/JDOOOK` 的原始提交）合并进本仓库之后**。
上游更新会把 `_payload/jd_jdjx.py.bin`、`jd_xqmh.py.bin` 覆盖回原版（作者号），这时重跑一次：

```bash
python3 tools/patch_payload.py            # 预览：看哪几个模板待改写
python3 tools/patch_payload.py --write    # 真正写入 _payload/*.bin
git add _payload/jd_jdjx.py.bin _payload/jd_xqmh.py.bin
git commit -m "同步上游后重新套用助力定制"
git push
```

不提交推送的话，青龙拉到的还是旧包，改动等于没做。

### 参数

| 参数 | 说明 |
|---|---|
| 无参数 | 预览模式，只打印状态，不改文件 |
| `--write` | 真正改写 `_payload/*.bin`（写前会重新解密自检） |
| `--pin jd_xxx` | 指定目标京东号；默认读环境变量 `MY_JD_PIN`，再默认 `jd_6b17c72cd765b` |

### 幂等与失效

- **幂等**：目标值已经存在时打印「已是目标值，跳过」，重复执行无副作用。
- **会失效的情况**：上游若把作者号换掉，替换模板 `jd_60427e59ee594` 就匹配不到，
  脚本会打印「未找到模板，跳过」。此时改 `patch_payload.py` 里的 `UPSTREAM_PIN` 常量即可。

### 当前覆盖范围

| 载荷 | 替换内容 |
|---|---|
| `jd_jdjx.py.bin`（京东惊喜） | `AUTHOR_PIN` → 自己号 |
| `jd_xqmh.py.bin`（新奇盲盒） | `ASSIST_PIN`、`DEFAULT_TICKET` 大号 → 自己号 |

> 注意：`jd_xqmh` 的 `ASSIST_CODE` / `ASSIST_ROUND` 是作者那一期的活动码与场次，
> **只换 pin 并不能让助力真的成功**。要让它可用，得改成实时读取自己号的码，属于待做的功能扩展。

### 加解密说明

`_aes.py` 同时提供 `decrypt()` 与 `encrypt()`（AES-256-CTR + HMAC-SHA256，密钥在 `_key.py`），
所以既能解密看逻辑，也能重新封装回写。改动后脚本会用 `decrypt()` 自检一次再落盘。