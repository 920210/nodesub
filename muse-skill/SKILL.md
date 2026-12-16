---
name: nodesub-collect
description: 节点订阅采集——从 15 个公开订阅源抓取免费代理节点，用 xray 实测可用性，生成可直接导入的订阅链接文件（sub.txt / clash.yaml / nodes.txt / data.json）并可在沙箱内起网页看板。当用户说“采集节点 / 更新节点 / 跑一次采集 / 生成订阅 / 节点订阅 / 看看现在有多少可用节点”时使用。
---

# 节点订阅采集（Muse 虚拟机技能）

## 何时使用

- 用户说「采集节点 / 更新节点 / 跑一轮采集 / 拉取最新订阅 / 节点订阅」。
- 用户要看当前可用节点数量或最新订阅内容。
- 用户想在本机/沙箱里有一个订阅地址（`http://<主机>:8787/sub.txt`）。

## 环境要求

- Linux（Muse Secure VM / Altare 均可），Python 3.8+，**无需 root、无需 Docker、无需 systemd**。
- 需要外网访问订阅源；xray-core 已内置在 `xray/xray`，缺失时才会自动下载。
- 运行过程中会占用本机 9600 起的端口做本地拨测，请勿同时跑两份采集。

## 一键启动（推荐，直接回答用户“开始采集/给我订阅”）

技能已内置 xray 和上一轮种子结果，解压即可用。执行这一条就完成“验活采集 + 每 10 分钟自动循环 + 网页订阅服务”：

```bash
bash install.sh
```

可选参数：`bash install.sh 8787 600`（端口、循环间隔秒，默认 8787 / 600）。
启动后告诉用户订阅地址（需在 Muse 面板放行 8787 端口）：
- `http://<沙箱公网地址>:8787/sub.txt`（Base64 订阅）
- `http://<沙箱公网地址>:8787/clash.yaml`（Clash）
- `http://<沙箱公网地址>:8787/`（看板）

## 怎么调用

在技能目录（本文件所在目录）执行：

```bash
# 1) 跑一轮采集（约 5~10 分钟，结束后打印 JSON 汇总）
python3 run.py collect

# 2) 只看当前结果摘要（秒出）
python3 run.py status

# 3) 先采集，再起网页看板（前台运行，默认端口 8787）
python3 run.py serve --port 8787

# 4) 后台常驻：定时采集 + 网页看板（每 6 小时一轮）
nohup python3 run.py loop --port 8787 --interval 21600 > logs/loop.out 2>&1 &

# 5) 已有结果，只想立刻起网页服务
python3 run.py serve --no-collect --port 8787
```

可选环境变量：`MAX_TOTAL`（每轮最多抽检候选数，默认 9000）、`MAX_ALIVE`（最多输出节点数，默认 200）、`TEST_TIMEOUT`（单节点拨测超时秒，默认 4）。

## 输出

结果全部在 `docs/` 目录：

| 文件 | 用途 |
|---|---|
| `sub.txt` | base64 整包订阅（v2rayN / Shadowrocket / NekoBox 等直接导入） |
| `sub_raw.txt` | 明文 URI 列表 |
| `nodes.txt` | 明文 URI 列表（同 sub_raw） |
| `clash.yaml` | Clash / Mihomo 订阅 |
| `data.json` | 汇总：`updated`、`verified`、`protocols`、节点列表 |
| `index.html` | 简单网页看板 |

网页服务起来后：`http://<沙箱公网地址>:8787/` 看板，`/sub.txt`、`/clash.yaml` 为订阅地址。

## 给 Muse 的执行提示

1. 用户说“采集/更新节点”时：运行 `python3 run.py collect`，等待其结束（可能要几分钟，属于正常），然后把最后一行 JSON 里的 `updated`、`verified`、`protocols` 用中文简短汇报。
2. 需要订阅地址时：`nohup python3 run.py loop --port 8787 > logs/loop.out 2>&1 &`，然后告诉用户订阅地址（需沙箱面板放行 8787 端口）。
3. 想增删采集源：直接编辑 `sources.txt`（一行一个 URL，# 开头为注释），支持 base64 整包或明文 URI，不解析 Clash YAML。
4. 采集失败先看 `logs/collect.log` 或命令输出；网络被拦时先确认沙箱能访问 github.com / raw.githubusercontent.com。

## 实时自动采集 + 返回订阅链接

用户要求“实时自动采集 / 持续更新并给订阅链接”时：

1. 后台启动（每 10 分钟一轮，采集本身约 5~10 分钟，等于不间断滚动更新；首轮立即开始）：
   ```bash
   mkdir -p logs
   nohup python3 run.py loop --port 8787 --interval 600 > logs/loop.out 2>&1 &
   ```
2. 确认进程和端口：
   ```bash
   pgrep -af "run.py loop"; python3 run.py status
   ```
3. 把订阅链接发给用户：
   - 沙箱有公网地址/已映射 8787 端口时：`http://<公网地址>:8787/sub.txt`（base64 整包订阅）、`http://<公网地址>:8787/clash.yaml`（Clash）、`http://<公网地址>:8787/`（看板）。
   - 沙箱没有可暴露的公网端口时，直接说明限制，并改为把 `docs/sub.txt`、`docs/clash.yaml` 的内容或文件发给用户（每次采集完重新发最新版）。
4. 每轮结束后 `docs/data.json` 的 `updated` / `verified` 会更新；用户再问“现在多少节点”时运行 `python3 run.py status` 回答。
