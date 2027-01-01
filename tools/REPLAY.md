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

## 转发通知的截止时间：notice-audit

`python -B app.py --offline-replay notice-audit` 在独立 Python 进程里跑 43 条虚构通知，输出逐条预期核对、依据及 6 例裸日历解析/加门槛的对照；不读真实消息，不创建、删除或改期待办。独立启动还需 `tools/notice_audit.py` 和 `tools/notice_audit_demo.py`。这个新入口不替换上面的 128 项原包自检，更没有改变线上服务规则。

- **为什么要保留两种时间？** 原通知 1 月 1 日 23:50 说「明天18:00前交」，1 月 2 日 00:05 才被转发。截止是 **1 月 2 日 18:00**；把转发时间用作相对日期基准，会误成 1 月 3 日。已知转发但缺原发送时间时，这里宁可留待核对。转发时已到期会标 `expired`，不当成新待办。
- **带时间不等于截止。**「明天18:00发布题目／开始报名／后方可提交」与「提醒时间：明天18:00」不会生成截止候选。分句不能借时间；分属不同事项的开、关时间不能拼。只接受同一通知中两个不带事项名称、分别明示开放和截止且均可独立解析的字段。候选同时提供 `opens_at` 和 `deadline`，顺序反了就待核。
- **接口前提。** `tools/notice_audit.py:audit_notice` 是纯函数；调用方显式传日历解析器、来源类型和有时区的来源消息时间。`received_at` 指当前消息的来源时间戳，不能用入库/扫描的墙钟代替。转发另传 `original_sent_at`。只支持现代北京时间语境和显式时区；不推断嵌套转述、未标原时、跨事项关系或多语种。文本中同时有提醒、多个事项、没有具体钟点时可能保守待核。`candidate` 只是候选，不代表通知真实或已送达。

## 重复、改期和撤销：revision-audit

`python -B app.py --offline-replay revision-audit` 使用 25 组虚构课程通知，比较整段重放结果和内存 SQLite 增量结果。所有结果只作为审查，不写课程库或提醒。这个入口并没有替换原版 demo 或生产收件器。

已有缺陷：同一课程/平台的两条通知 ID 不同，但老师、文字和分钟都一样。引用第二条的「取消作业」在旧样本逻辑里会改指第一条。新门槛保留此前确认的第一条和原期限，将第二条及引用它的变更留待核对。用同一入口即可看到 `comparison.legacy` 的 `cancelled` 与 `comparison.guarded` 的 `open`，而引用明确且身份一致的改期、取消仍可生效。

- 仅当**课程范围、平台/群来源、消息 ID 和原始内容**均与此前相同才认定重复投递；通知与历史补录可重复，但发送者、秒级原时间、内容或引用变化都不能算重复。两个不同 ID 绝不因为标题和分钟一样就互相代指。
- 同课同题另发一条、或跨平台转贴，但没有原始稳定 ID：保留待核，不创建第二个提醒，也不强行合并。没有已确认基线时，冲突候选都待核；不同课程可同时使用相同平台 ID，不互相覆盖。
- 指向待核条目的变更链一并保留待核，跟到达顺序无关。独立事项不受牵连；已取消的项目不会靠不相干的延期消息复活。初始基线同一 ID、内容却矛盾时拒绝整组。
- **边界**：此处是有完整批次、已验证身份/课程/出处的离线审查；一组最多 200 条，不能事后收回已发的真实提醒。无明确课程/来源映射、没有稳定 ID、同一课确实布置了两份同编号作业、多老师联合改期等情况仍需人核，不用名字、标题或语义相似度自作裁决。入口只接受随包虚构样本。独立使用还需相邻的 `tools/revision_guard.py`、`tools/revision_audit_demo.py` 和完整 v1 套件。

## 接入独立开发入口：来源证据预演与发布检查

在已安装 CourseHub 的工具目录（不需要替换或重启线上服务）或独立开发 checkout 根目录，可直接运行以下命令：

```powershell
python -I -S -B -X utf8 tools/replay_cli.py demo
python -I -S -B -X utf8 tools/replay_cli.py selfcheck
python -I -S -B -X utf8 tools/replay_cli.py notice-audit
python -I -S -B -X utf8 tools/replay_cli.py revision-audit
python -I -S -B -X utf8 tools/replay_cli.py review-demo
python -I -S -B -X utf8 tools/replay_cli.py review-demo --html
python -I -S -B -X utf8 tools/replay_cli.py transaction-demo
python -I -S -B -X utf8 tools/replay_cli.py reminder-preview
python -I -S -B -X utf8 tools/replay_cli.py release-check --repo <完整开发仓库路径>
```

review-demo 将前面两套审查连接到同一虚构来源流：经过预先核验的模拟原消息 ID、课程 ID、群/平台来源、原发布者、原发送与观测时间、明确引用。只读输出原通知、变更的前后候选、出处、拒绝原因；同份通知重放一次不产生第二个候选，改期晚到也能够按原发送顺序审查，跨课、身份不明、缺原时间或起交通知不会被当成安全变更。示例 12 条接收记录，4 条候选（含 2 条虚构基线）、1 条重复无变化、7 条待核；展示未能自动接受的原因。--html 只把静态 HTML 输出到终端；若需要文件，可由用户明确重定向。

注意，`verified_source` 是演示夹具的断言，不是平台鉴权。未连接真实 QQ/微信身份提供方、未调用实际服务的 ingest、未读取课程库；此后真正接入需要平台原始 ID/发送时间的可信契约、独立授权和回滚验收。HTML 预览不带确认提交按钮，不能操作任务。

release-check 只接受显式选中的 CourseHub Git 根目录，并检查候选可达提交；不接受任意数据文件路径。使用完整历史，浅克隆会阻拦。不联网、不发布、不扫描未跟踪的本机资料；规则启发式检查仍不能代替人工脱敏。

## 可撤销确认与事务演示：transaction-demo

只使用上述预演的固定虚构数据和新建临时 SQLite。将拟修订/取消的稳定来源 ID、原发送时间、可信来源断言、明确原件、受影响任务 ID、旧值、新值和当下版本共同绑定到预览令牌；明确确认时重新核对链接、旧值、版本和完整审计投影。缺信任/身份、过时预览、原件不明确时拒绝。SQLite 写入、原事件消费、回执、链式审计在同一事务内提交。重复确认返回相同回执；确认失败时不残留部分写入；撤销是新的补偿事务，恢复旧值但版本单调递增，已有后续改动不得跨越撤销。

该入口运行 12 个实际故障/重放场景，包括写任务后、写审计及回执后故障注入、并发写锁、另一连接确认导致过时、撤销失败、重复确认、版本恢复相同值仍拒绝旧预览。另在 unittest 中强制退出真实子进程并重新打开临时 SQLite，核对数据库自己恢复事务前快照，再重试一次。链式审计用于检查本机记录和投影一致性，未独立锚定，不防有能力重算整库历史的攻击者。没有真实可信平台身份、生产数据迁移、共享确认 UI 或生产事务，严禁以演示断言代替实际授权。

源代码分发候选见 [OFFLINE-BUNDLE.md](OFFLINE-BUNDLE.md)。它不是原生接收器 EXE 或正式发布。

审阅分支的离线 CI 使用现有六组诊断 unittest（真实 CLI、恢复故障及隐私负例），随后执行固定提交的完整历史发布检查。标准库即可运行，无下载依赖、真实通知或部署。复现命令：

```powershell
python -B -X utf8 -m unittest -v tests.test_offline_replay tests.test_notice_audit tests.test_revision_audit tests.test_review_demo tests.test_transaction_demo tests.test_reminder_preview tests.test_publication_check
python -I -S -B -X utf8 tools/replay_cli.py release-check --repo <完整开发仓库路径>
```
