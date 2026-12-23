[English](README.md) · 简体中文

# MacroRadar-V1 市场雷达

独立的 React 全页、Python 只读接口和后台采集器。点击任一指标查看定义、单位、来源、观察时间和不可用原因。页面支持简中、英语、日语、韩语和西班牙语，无需启动原扫描器。

## 先看演示

在项目根目录执行。使用 macOS 或 Linux、Python 3.12、系统时区数据库和 Node.js（验证版本 24.19.0）。后端只用标准库。交付压缩包附带构建好的 frontend/dist，解压后可以直接进入 backend 执行最后一行。

```sh
cd frontend
npm ci
npm run build
cd ../backend
python3.12 -m radar serve --mode demo --static ../frontend/dist --port 8765
```

打开 [演示页](http://127.0.0.1:8765/)。演示使用固定示例，SPY 数值来自原项目回放。演示不会读写采集数据库。按 Ctrl+C 停止。

## 启动真实采集

从根目录打开两个终端。第一个运行页面与只读接口。

```sh
cd backend
python3.12 -m radar serve --static ../frontend/dist --port 8766
```

在第二个终端为采集进程配置所需的环境变量，再启动采集。

```sh
cd backend
python3.12 -m radar collect
```

打开 [行情页](http://127.0.0.1:8766/)。采集器每轮结束后默认等待 900 秒，按交易日更新股票池。保持进程运行，尤其是美股收盘后。页面每分钟重新读取已发布快照，手动刷新也只读取快照。首次采集期间可能只有部分指标。停止采集后，页面保留本地记录并标出过期项。

| 在 backend 目录执行 | 用途 |
| --- | --- |
| `python3.12 -m radar collect --once` | 立即采集一轮，包含股票池。补采当日缺失数据或更换名单后可用 |
| `python3.12 -m radar collect --once --macro-only` | 更新宏观指标和 SPY，跳过股票池 |
| `RADAR_SYMBOLS=AAPL,MSFT,BRK.B python3.12 -m radar collect --once` | 用自定义名单替换标普 500 成分证券 |
| `python3.12 -m radar import /path/to/history.csv` | 停止常驻采集后导入带证据的历史原始报价 |
| `python3.12 -m radar serve --mode offline --static ../frontend/dist` | 仅查看已有本地快照，默认使用 8765 端口 |

## 数据和限制

- **SPY** 显示净 GEX、正负状态和零伽马价。自动计算需要 Alpaca 合约清单、前一交易日持仓量、OPRA 期权和 SIP 标的行情。请只在采集进程设置 `APCA_API_KEY_ID`、`APCA_API_SECRET_KEY` 和适用的 `RADAR_ALPACA_ENV`。也可用 `RADAR_SPY_FILE` 指向带独立清单的可信快照。[数据要求与文件格式](docs/spy.md)
- **股票池** 默认采集标普 500 成分证券。IV 需要授权的 OPRA、SIP 和公司行动数据，取收盘前 5 分钟内的 30 天平值看涨期权估计。每只证券取含当日最近 252 个有效交易日，至少 90 日。IV Rank 中位数与 50 日广度各需 80% 覆盖率。页面分别显示合格数量和最长历史。没有凭据时仍会尝试公开日线，无法自动积累 IV。[CSV 导入、去重与口径](docs/equities.md)
- **公开指标** 来自美国财政部、Cboe、FRED 与 Yahoo Finance。网络、授权、时间戳或覆盖不足会影响可用性。演示数据不会填入行情页。
- **存储** 默认写入 backend/var。使用相同的 `RADAR_DATA` 绝对路径可让不同进程共享快照。采集与导入互斥，接口可同时读取。请妥善保存历史库和原始归档。后端直接读环境变量，[配置示例](.env.example) 不会自动加载。

## 开发与验证

只运行 API 时省略 `--static`。在 frontend 运行 `npm run dev`，Vite 默认将 /api 转到本机 8765。分开部署时在构建前配置 `VITE_API_BASE`，接口侧设置 `RADAR_ALLOWED_ORIGIN`。默认绑定回环地址，无登录功能。GET /health 检查服务，GET /api/v1/macro 返回 schema v2。

```sh
cd backend
python3.12 -m unittest discover -s tests
cd ../frontend
npm test
npm run build
```

[实施方案](implementation_plan.md) · [原项目对照](docs/source-baseline.md) · [验证与审查记录](docs/verification.md)
