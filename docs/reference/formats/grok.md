# Grok Build 与 Grok 网页导出

两条入口适用于不同数据。Grok Build 在「迁移会话」中按来源浏览。Grok 网页导出的 JSON 走「格式转换」。两者都在本机处理，无需 xAI 账号或 API Key。

## 找到 Grok Build 记录

默认从 `~/.grok/sessions/<项目编码>/<会话 ID>/` 读取。可通过「环境设置」、`agent_homes.grok`、`RELAY_GROK_HOME` 或 `GROK_HOME` 指定根目录，填包含 `sessions` 的目录。

```sh
python app/cli.py list grok
python app/cli.py show grok SESSION_ID --head 4
python app/cli.py convert-session grok SESSION_ID --to markdown --redact-secrets -o grok-review.md
python app/cli.py transfer grok SESSION_ID --to codex --no-thinking --redact-secrets --dry-run
python app/cli.py store-sessions grok SESSION_ID
```

将 `SESSION_ID` 换成列表中的完整 ID。最后一条命令创建未加密的单会话 ZIP。恢复写到 AgentRelay 的 `imports/grok`，不生成 Grok 原生日志。要生成可读的脱敏文件，在会话详情打开[格式转换](../../guide/convert-history.md)。

![在桌面会话浏览器中检查 Grok Build 记录](../../images/grok-session.jpg)

## 读取规则

- 每个目录需要 `summary.json`，目录 ID 和摘要 ID 必须一致。列表读取摘要中的标题、项目、模型、时间和消息数。经历撤回后，摘要计数可能高于正文的可见条数。
- 优先使用 `updates.jsonl`。按撤回标记裁掉旧分支后再拼接流式正文，处理显示覆盖、中途纠正、组合提示、工具状态和结果。撤回至空记录会清理旧索引命中。
- 只有缺少更新日志时才尝试 `chat_history.jsonl`，支持已识别的缓存版本 0 和 1。损坏的更新日志不会回退到可能含旧分支的缓存。
- 过滤已明确隐藏的会话和已识别的内部提示、技能正文、后台通知与定时任务内容。工具参数与结果只作记录。加密思考和附件文件不会还原。
- 单个日志最多 32 MiB、100,000 项。重复会话 ID、缺失文件、无法确定格式或文件正在变化时，请停止写入、核对目录后重试。原目录和已恢复副本不能共享同一 ID。

## 网页 JSON

网页导出常含 `conversation` 与 `responses`。支持 `response` 包装、`sender`、`message`、`create_time`，以及 `conversation.leaf_response_id`、`response._id` 和 `parent_response_id` 组成的当前分支。没有链接信息时按文件顺序，存在分支时必须能确定一条有效路径。循环、分支歧义或混入不同会话会被拒绝。

```sh
python app/cli.py convert-file grok.json --from grok --preview
python app/cli.py convert-file grok.json --from grok --to markdown --redact-secrets -o grok.md
```

## 证据

本地日志参考 [xAI Grok Build 源码快照](https://github.com/xai-org/grok-build/tree/2bdd1d6a6369de0e8c68132ea4539e9abd9e14a8)。[客户端对照脚本](../../../scripts/smoke_grok_export.py)通过官方 `grok export` 比较合成记录。网页解析依据可获得的导出样例和[转换回归](../../../tests/test_conversion.py)，未用真实账号验证完整导出包。详见[兼容状态](../compatibility.md)。
