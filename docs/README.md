# 文档索引

**English:** a partial translation is in [en/](en/README.md).

回到 [项目首页](../README.md)。文档按读者分四类：

## 使用指南（`guide/`）：怎么用

| 文档 | 内容 |
|---|---|
| [install.md](guide/install.md) | 下载、安装、启动与退出，源码与 pip 安装 |
| [migrate-a-session.md](guide/migrate-a-session.md) | 教程：从查找、预演到核对、撤销，迁移一条会话 |
| [convert-history.md](guide/convert-history.md) | 网页导出与本机会话转换、七种格式、[合成样例](samples/conversations.json) |
| [web-workflow.md](guide/web-workflow.md) | 网页任务导航、恢复与草稿打包 |
| [storage-and-migration.md](guide/storage-and-migration.md) | 批量存储、跨软件 / 双系统迁移、预览、撤销、批量迁移、脱敏、对比 |
| [portable-storage.md](guide/portable-storage.md) | 对话 / Skill 的便携存储包与恢复 |
| [ubuntu-dual-boot.md](guide/ubuntu-dual-boot.md) | Windows ↔ Ubuntu 双系统原生搬迁 |
| [search-and-skills.md](guide/search-and-skills.md) | 全文搜索与 Skill 草稿 |
| [configuration.md](guide/configuration.md) | 配置与数据目录 |
| [troubleshooting.md](guide/troubleshooting.md) | 故障排查 |

命令行的完整说明见 [reference/cli.md](reference/cli.md)。

## 参考（`reference/`）：事实与边界

| 文档 | 内容 |
|---|---|
| [cli.md](reference/cli.md) | 命令行参考：全部命令、迁移参数、退出码 |
| [compatibility.md](reference/compatibility.md) | 兼容状态与验证证据 |
| [limitations.md](reference/limitations.md) | 已知限制与未验证项 |
| [source-formats.md](reference/source-formats.md) | 各来源的格式与识别依据 |
| [yuanbao-compatibility.md](reference/yuanbao-compatibility.md) | 腾讯元宝接入范围与格式证据 |
| [reference/formats/](reference/source-formats.md) | 逐个来源的格式说明（claude、claude_sdk、codebuddy、codex、dsh、[dsh_sqlite](reference/formats/dsh_sqlite.md)、[grok](reference/formats/grok.md)、workbuddy、workbuddy_ai、yuanbao） |

## 开发与维护（`dev/`）

| 文档 | 内容 |
|---|---|
| [adapters.md](dev/adapters.md) | 适配器接口 |
| [writing-a-plugin.md](dev/writing-a-plugin.md) | 编写并自检一个插件 |
| [testing.md](dev/testing.md) | 测试、CI 与漂移告警 |
| [i18n.md](dev/i18n.md) | 界面词条维护 |
| [maintainers.md](dev/maintainers.md) | 仓库设置、版本与发布规则、网页前端结构 |

## 调研记录（`research/`）

带日期的评估和竞品笔记，反映写作当时的判断，**不是现行规范**：

| 文档 | 日期 |
|---|---|
| [session-migration-alternatives.md](research/session-migration-alternatives.md) | 2026-10-07 |
| [maintenance-review.md](research/maintenance-review.md) | 2026-10-10 |
| [research-competitors-2026-10-09.md](research/research-competitors-2026-10-09.md) | 2026-10-09 |
| [product-priority-2026-10-09.md](research/product-priority-2026-10-09.md) | 2026-10-09 |
| [collaborator-review-2026-10-12.md](research/collaborator-review-2026-10-12.md) | 2026-10-12 |
| [从查找到迁移，八个对话历史工具的设计取舍](research/agent-history-tools-2026-12-31.md) | 2026-12-31 |

## English（`en/`）

[en/README.md](en/README.md) 是英文入口：安装、迁移教程、格式转换、配置、排查、命令行参考、兼容摘要、已知限制。英文页是中文页的翻译，**以中文为准**；改了对应的中文页，请同步英文页。

图片放在 `images/`。新增文档请放进对应目录，并在本页加一行。
