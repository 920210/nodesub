# 节点订阅采集 · Muse 技能包

一个可直接放进 Muse Secure VM（或 Altare 等无 root 沙箱）的技能包：抓取 15 个公开订阅源 → xray 实测可用性 → 生成订阅文件（`sub.txt` / `clash.yaml` / `nodes.txt` / `data.json`）→ 可起网页看板。

## 文件

- `SKILL.md`：Muse 技能说明（何时用、怎么调用、输出怎么读）
- `run.py`：技能入口，零第三方依赖；自动下载 xray-core、跑采集、起网页、循环调度
- `scripts/collect.py`：采集 + 验活 + 生成订阅的核心脚本
- `sources.txt`：15 个采集源（一行一个 URL，可自行增删）

## 部署到 Muse

1. 把 `nodesub-muse-skill.zip`（或整个文件夹）发给你的 Muse 对话。
2. 对 Muse 说：「把附件里的技能安装到你的虚拟机：解压到你的 skills 目录，按 SKILL.md 登记为技能。」
3. 安装完成后直接说：「用 nodesub-collect 采集一轮节点」或「用 nodesub-collect 起一个订阅服务（8787 端口）」。
   Muse 会执行 `python3 run.py collect`，自行等待几分钟后汇报可用节点数量。

## 手动验证（可选）

```bash
bash install.sh          # 一键启动：验活采集 + 自动循环 + 订阅服务
python3 run.py status    # 看当前结果
python3 run.py collect   # 跑一轮完整采集
```

首次运行会自动下载 xray-core 到 `xray/`；结束时打印一段 JSON，包含 `updated`、`verified`、`protocols` 等字段。

## 注意

- 采集一轮约 5~10 分钟（取决于网络和源站响应速度）；期间占用本机 9600 起的本地回环端口。
- Muse 沙箱休眠/重启后 `nohup` 进程会消失，重新执行 `nohup python3 run.py loop --port 8787 &` 即可，之前的结果在 `docs/` 里保留。
- 网页订阅地址要在 Muse/Altare 面板暴露 8787 端口后，才能从公网访问。