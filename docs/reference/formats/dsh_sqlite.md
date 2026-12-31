# DeepSeek Harness SQLite 格式契约

`dsh_sqlite` 只读分段数据库。要读取旧日志或迁入 DeepSeek Harness，选择 [`dsh`](dsh.md)。两个入口可同时出现，不会把独立的存储后端合并为一条会话。

## 定位和使用

默认继承 DSH 根目录 `~/.dsh`，实际数据库为 `sessions/.segments/sessions.sqlite`。可设置 `agent_homes.dsh_sqlite` 或 `RELAY_DSH_SQLITE_HOME`。填写包含 `sessions` 的根目录，不填写数据库文件名。

原生表的生成列使用 [SQLite 3.38 引入的 JSON 运算符](https://sqlite.org/releaselog/3_38_0.html)。便携包在构建时检查这项能力。使用源码或 pip 安装版时，执行 `python -c "import sqlite3; print(sqlite3.sqlite_version)"` 查看 Python 实际链接的版本，再运行 `python app/cli.py health`。如果报告运行环境不兼容，换用带 JSON 支持的 SQLite 3.38+ 的 Python 或新版便携包。无需改写会话库，单独升级系统的 sqlite3 命令可能不会改变 Python 使用的版本。

```sh
python app/cli.py list dsh_sqlite
python app/cli.py show dsh_sqlite SESSION_ID --head 4
python app/cli.py transfer dsh_sqlite SESSION_ID --to claude --dry-run
python app/cli.py store-sessions dsh_sqlite SESSION_ID
```

将 `SESSION_ID` 换成列表中的完整 ID。最后一条命令保存单条标准化会话。包里没有整个数据库、WAL、其他会话或冷归档。恢复写到 AgentRelay 的 `imports/dsh_sqlite`，不改动 DSH。迁入 DSH 使用 `--to dsh` 生成兼容日志，后续升级由 DSH 负责。

## 数据校验

- 区分存储结构与事件版本。识别 SQLite `application_id=0x44535043`、`user_version=3` 和逻辑版本 4 的会话头。校验实际表、序号和事件结构，拒绝未知版本。
- 以只读事务读取已提交的数据。存在活动 WAL 时同时核对 WAL 和共享内存状态。缺少配套文件或读取中发生改变时停止。先退出 DSH 再复制完整目录，避免只复制主库遗漏最近的提交。
- 按 `segment_paths` 还原父段前缀和当前分支。支持 JSON 与 Zstandard 事件。冷归档只读取数据库指定的 `sessions.sqlite.cold/<UUID>.jsonl.zst`，核对大小、SHA-256、会话头和事件对应关系，无需把冷数据写回原库。
- 单条会话最多 100,000 个事件，最多 4,096 段。事件读取有 32 MiB 内容预算，数据库本身可以更大。缺少可选 `zstandard` 时，压缩事件和冷归档不能解码。便携总包已内置。
- 输出是可见历史的转换结果。调度状态、进程、外部附件、权限和可执行的工具上下文都不在恢复范围内。

[SQLite 回归样例](../../../tests/test_dsh_sqlite.py)覆盖分段、活动 WAL、冷归档和异常数据。[官方客户端检查](../../../scripts/smoke_dsh_native.py)使用临时目录核对 DSH 导入、追加、关闭和重开。版本及覆盖范围见[兼容状态](../compatibility.md)。
