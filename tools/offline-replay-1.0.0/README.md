# 离线回放工具包 1.0.0

只含 Python 源码、匿名合成样例、说明和清单。保留解压后的完整目录结构。需要 Python 3.11 或更高版本，标准库 sqlite3 支持 JSON 函数，并包含 zlib。无需安装第三方依赖或连接网络。

## 恢复和自检

解压到可写目录，在含有本文件和 selfcheck.py 的文件夹里运行一条命令。

~~~powershell
python -I -S -B -X utf8 selfcheck.py
~~~

看到 JSON 中的 PASS 并且退出码为 0 即为通过。自检先对照 MANIFEST.json 的版本、文件长度及 SHA-256，再用合成输入核验六个模块、增量与全量一致性、旧缓存失效和损坏恢复。测试库仅建在独立临时目录内。缺少文件或校验失败时请从已核对外部摘要的 ZIP 重新解压到新目录，不要混用旧缓存。

## 使用入口

以下示例均在本目录运行。每条命令打印 JSON。模拟流名仅在本地标识实验缓存。

~~~powershell
python -I -S -B -X utf8 shadow-0101/shadow.py --dry-run sim-demo.json
python -I -S -B -X utf8 append-0101/append_runner.py sim-lab sim-tiny.json
python -I -S -B -X utf8 append-0101/append_runner.py sim-lab sim-tinyadd.json
python -I -S -B -X utf8 timecheck-0101/deadline_guard.py --at 2026-12-31T14:00:00+08:00 --text "下周三（1月7日）20:00截止"
python -I -S -B -X utf8 guarded-0101/guarded.py sim-lab sim-block
python -I -S -B -X utf8 semantics-0101/semantic_map.py combined
python -I -S -B -X utf8 semantic-append-0101/entry.py sim-flow review
~~~

最后一行查看模拟基线、净变化和待核对依据。也可将 review 依次替换成 step1、step2、step3、step4、step5、correct、withdraw、review 观察增量和回退。semantic-append 的场景输入在 entry.py 和 fiction.py。日期采用现代上海时间固定东八区，支持 2000 至 2098 年，依据原发送时间判断。没有明确上下文的完成回执、日期矛盾和撤回保留待核对，报名结果维持未知。

## 范围与隐私

保留六个实验模块的源码及其关联、事务、快照和纯日期提取依赖。便携版 preflight 仅将固定格式合成数据规范化，移除了应用监听、账号和历史导入依赖。append 的代码摘要依赖列表相应缩小。没有真实聊天、账号、凭据、个人任务、生产配置、运行数据库或旧缓存。输入仅适用约定的合成格式，不能直接采集群消息或写入日历。

运行示例可能在各模块的 runs 下生成模拟 SQLite 文件。迁移时保留原始 ZIP 和同名 .sha256 文件，避免打包运行后的目录。内部清单不包含自身，外部摘要覆盖整个 ZIP。校验可发现文件损坏，不能证明发布者身份。
