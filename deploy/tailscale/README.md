# Tailscale 私域部署（macOS）

Web/API 只读取已发布快照。采集器独立运行，默认包含宏观、SPY 和股票池，每轮完成后等待 900 秒。三个 LaunchAgent 使用同一个绝对数据目录。

## 安装与恢复

需要 macOS、Python 3.12 或更新版本。全量和恢复模式需要已构建的 frontend/dist。以下命令从项目根目录执行。

```sh
# 全量安装或升级，需要 Tailscale CLI 在线
./deploy/tailscale/install-darwin.sh

# 恢复采集和本机访问，保留现有 tailnet 服务运行
./deploy/tailscale/install-darwin.sh --recover

# 仅安装或重启采集器，无需前端构建或 Tailscale
./deploy/tailscale/install-darwin.sh --collector-only
```

默认全量模式管理 com.macroradar.collector、com.macroradar.loopback-http 和 com.macroradar.tailnet-http。前者采集数据，本机 HTTP 绑定 127.0.0.1:8766，私域 HTTP 绑定本机 Tailscale IPv4 的同一端口。恢复模式检查已有 tailnet 配置的数据目录和端口，不一致时停止。安装器只替换可识别为本项目的所选 LaunchAgent，不终止其他监听进程。

可通过 PYTHON 指定 Python 可执行文件，通过 RADAR_DATA 指定数据目录，通过 RADAR_PORT 修改端口。默认数据目录为项目的 backend/var。全量升级可统一更新服务配置。既有自定义 tailnet 标签可通过 RADAR_LABEL 指定，卸载时也应使用相同值。

## 采集器环境

默认无需密钥即可使用公共数据源。需要配置提供方时，可在 ~/.config/macroradar/collector.env 中填写可信的 shell 赋值，例如 APCA_API_KEY_ID、APCA_API_SECRET_KEY 和 RADAR_ALPACA_ENV。文件必须由当前用户拥有，权限为 600 或 400。也可用绝对路径设置 RADAR_COLLECTOR_ENV。采集器启动时读取该文件，密钥不会写入 plist。环境文件可以执行 shell 语句，请只使用自己管理的文件。数据目录以安装参数为准。更改环境后运行 --collector-only 重新加载。

采集器使用数据目录内的运行锁，防止同一目录出现多个采集器。不要同时手动启动采集，也不要给不同服务配置不同的数据目录。

## 关机与历史恢复

安装器为常驻采集器启用 `collect --recover-history`。Mac 重启后，部署账号登录时 LaunchAgent 会自动启动。正常关机或卸载服务时，采集器收到 `SIGTERM` 后停止调度，并退出当前写入上下文。SQLite 使用 WAL 和 `FULL` 同步模式保留已提交的事务，未提交的写入可在重新打开数据库时回滚。

采集器启动后及随后每天尝试在数据目录的 `backups/` 中为 `radar.sqlite3` 和 `release-calendar.sqlite3` 各生成一份快照。SQLite 在线备份会纳入已提交的 WAL 内容，通过完整性快检后才发布文件。每个数据库每天最多保留一份，最多七份，文件日期使用 UTC。本机快照与数据库位于同一磁盘。

自动回填检查截至最近已完成交易日的 30 个自然日。历史请求在后台执行，生成结果后由采集器在调度循环中写入缺失记录。启动时或关机期间缺失的公开日终数据可在数据源发布历史值后补入。SPY、广度和 IV Rank 仍需要当日已有的合格证据。检查 `logs/collector.err.log` 中的 `History recovery` 记录，确认回填写入条数或失败原因。超过自动窗口的历史可使用已有的 `radar backfill --days 90` 或 `--days 365` 手动处理。

## 访问与检查

```sh
curl http://127.0.0.1:8766/health
curl http://100.79.185.58:8766/health
launchctl print gui/$(id -u)/com.macroradar.collector
launchctl print gui/$(id -u)/com.macroradar.loopback-http
launchctl print gui/$(id -u)/com.macroradar.tailnet-http
```

私域设备可使用实际节点的 MagicDNS 名称或 Tailscale IP。日志位于数据目录的 logs，文件名为 collector、loopback、tailnet 加 .out.log 或 .err.log。HTTP 健康检查仅证明服务可响应。检查 collector-status.json 的完成时间及页面观察时间确认数据更新。首次采集可能需要较长时间，部分数据可能缺失。

## 安全边界与卸载

HTTP 仅绑定回环地址或 Tailscale IPv4，不监听通配地址。应用没有登录功能，私域访问权限由 tailnet ACL 管理。请勿将端口转发至公网或局域网。本方案不启用 Tailscale Funnel。

```sh
./deploy/tailscale/uninstall-darwin.sh
```

卸载保留数据、日志及前端构建。如安装或启动失败，查看对应日志和 launchctl print。修复配置后可重新运行安装命令。安装按服务顺序执行，失败时可能已有部分服务完成升级。
