# 节点采集器（验活 + 订阅）

采集公开订阅源 → 用 xray 内核实测每个节点 → 只留下真正能出网的 → 生成 Base64 订阅，托管在 GitHub Pages，每 6 小时自动刷新。

## 部署（3 步）

1. 在 GitHub 新建一个仓库（public），把本目录内容推上去：

```bash
git init
git add .
git commit -m "init"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

2. 仓库 **Settings → Pages → Build and deployment → Source** 选 **GitHub Actions**。

3. 仓库 **Actions** 页，选 `collect`，点 **Run workflow**。跑完（约 3–6 分钟）即可访问：

| 用途 | 地址 |
| --- | --- |
| 订阅（Base64，v2rayN / Shadowrocket / NekoBox 直接用） | `https://<用户名>.github.io/<仓库名>/sub.txt` |
| 明文节点列表 | `https://<用户名>.github.io/<仓库名>/nodes.txt` |
| 网页看板 | `https://<用户名>.github.io/<仓库名>/` |

之后每 6 小时自动更新一次，也可以随时手动触发。

## 可调参数（workflow 里改环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TEST_TARGET` | `https://www.gstatic.com/generate_204` | 验活目标。换成 `https://linux.do/` 就只保留能开 linux.do 的节点（403 也算通，那是 CF 质询） |
| `MAX_TOTAL` | 9000 | 单次最多测多少个候选，控制 Actions 时长 |
| `MAX_ALIVE` | 300 | 订阅里最多保留多少条 |
| `TEST_TIMEOUT` | 6 | 单节点超时（秒），网络差可调大 |

订阅源在 `sources.txt` 里，一行一个，支持 Base64 整包或明文；换成自己的源改这个文件就行。

## 验活原理

`scripts/collect.py` 把一批节点塞进**一个** xray 进程：每个节点一个 socks inbound + 一条 routing 规则指向对应 outbound，然后并发 `curl` 逐个探测。比「一条节点起一次 xray」快一到两个数量级；配置里有一条坏节点导致 xray 起不来时，会自动二分递归拆批，把坏的那条剔除。

流程是两段：

1. 全量扫一遍，记下能返回 2xx/3xx/403 的；
2. 对存活节点按延迟排序再复检一遍，剔除第一次的抖动，最终按延迟取前 `MAX_ALIVE` 条。

## 本地先试

```bash
# 需要 xray 可执行文件（改名放到 ./xray/xray）
XRAY_BIN=$PWD/xray/xray python3 scripts/collect.py
```

Windows 本地跑同理，`XRAY_BIN` 指向 `xray.exe` 即可。
