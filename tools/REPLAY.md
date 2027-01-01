# 离线回放（v1.0.0）

这个入口用于验证 QQ 与微信的课程通知识别规则。它不需要登录、Windows 通知权限、课程助手数据库或第三方 Python 包。在仓库根目录用 Python 3.11+（需有 SQLite JSON 和 zlib）运行：

```powershell
python -B app.py --offline-replay demo
python -B app.py --offline-replay selfcheck
python -B -m unittest tests.test_offline_replay
```

- **demo**：用随包提供的虚构双平台消息回放，输出每一批的接收数、待核对和变更分类、模拟事项的前后差异，以及是否与全量回放一致。固定样例预期为 4 次合法变更、6 次待核对、1 次无变化，共影响 3 个模拟事项。回放使用内存 SQLite，不写待办。
- **selfcheck**：先比对 24 份原包文件的 SHA-256，再跑 128 项日期、归属、重复、缓存失效、撤回等检查；仅在单独的临时目录测试可恢复写入，结束即清理。通过时退出码为 0 且标准输出为 JSON。
- **范围**：这些命令不启动在线服务、监听 QQ/微信、轮询学校公告或发送提醒；不接受账号、聊天导出、外部数据路径或应用配置。不要把真实资料放到夹具目录。日常程序仍按原方式启动。此诊断基线不替代线上规则，样例通过不等于真实通知已核对。

为保证判断基线可复现，`offline-replay-1.0.0/` 的内容保留原发布包文件字节；它刻意不是实时服务模块。源压缩包 SHA-256：`fffc8c929a3d25df6067c69ef28d306a45a8696a6e3042c69a2746cfe8b7fd82`。离线入口、负例和集成测试在包外维护；下次升级请另建版本目录并重跑本页三条命令。工具不能根据真实通知自作主张更改期限。

对于尚未部署该分支的旧版安装，只需保留相邻的 `tools/replay_cli.py` 和完整的 `tools/offline-replay-1.0.0/`；命令为 `python -I -S -B -X utf8 tools/replay_cli.py demo`（或 `selfcheck`）。不用替换服务的 app.py，也不用重启。
