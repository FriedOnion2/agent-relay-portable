# 验证与测试

测试命令与验证范围。回到 [README](../../README.md)。

## 验证

```sh
python -m pip install -r requirements-optional.txt
python -m unittest discover -s tests -v
node --test tests/web.test.cjs
```

GitHub Actions 的 Python 测试矩阵覆盖 Windows、Ubuntu、macOS 和 Python 3.8、3.12、3.14。macOS 跳过 Python 3.8。独立作业验证安装后的 wheel 和覆盖率。当前门槛见 [pyproject.toml](../../pyproject.toml)。以下工具仅用于开发检查，文档构建依赖见 [docs/requirements.txt](../requirements.txt)。

```sh
ruff check .
mypy
python scripts/check_repository_hygiene.py
python -m coverage run -m unittest discover -s tests
python -m coverage report
mkdocs build --strict
python app/cli.py health --output health-output
```

格式自检覆盖 13 个内置入口。只有可写来源执行文件往返，只读入口核对合成数据读取。转换测试另行覆盖格式识别、工具与思考、输出限制和预览一致性。可直接用[两条合成记录](../samples/conversations.json)检查七种输出。网页手测包括从本机会话进入转换、单文件拖入、多文件拒绝、切换语言与格式、下载、键盘搜索和焦点返回。测试时使用临时目录，避免读取或写入个人历史。

可选实机验证：`python3 tests/macos_launch_smoke.py` 启动实际 `.app`，只读探测本机来源，
验证 HTTP 和退出接口后停止本次服务。DSH 官方原生验证可使用 `tests/dsh_native_smoke.mjs` / `tests/dsh_catalog_smoke.mjs`；运行参数见脚本头部。
Release 构建还在四类设备上验证内置依赖、DSH 导入、共享存储根目录、端口重试、HTTP 与退出，再发布同一个总包。
跨平台 CI 验证的是项目行为，厂商原生续聊、设备权限和挂载仍需在目标环境确认。

Linux 便携包保留 Ubuntu 22.04 的 glibc 基线。该系统自带的 SQLite 3.37 无法解析 DSH 表结构中的 `->>`。构建与官方程序检查通过[同一个环境准备步骤](../../.github/actions/portable-python/action.yml)选用自带新版 SQLite 的独立 CPython。uv 只用于准备 Linux 构建环境。冻结程序还会单独运行格式自检，检查 JSON 运算符和 FTS5。测试进程使用临时用户目录，忽略已有的 `RELAY_*` 存储、日志和账号设置。

## 本地索引基准

在仓库根目录运行[基准脚本](../../scripts/benchmark_search.py)。它会在临时目录写入 WorkBuddy 合成 JSONL，分别计时首次建库、无变化刷新、中文首页和英文翻页。每次更新都核对新增或复用数量，查询核对分页结果。生成样例的时间不计入建库。对照旧提交时，把同一脚本复制到旧版的 `scripts/` 下再运行。

```sh
python scripts/benchmark_search.py
python scripts/benchmark_search.py --count 300 --length 12000
```

2026-12-31（UTC），同一台 Windows 设备，Python 3.12.15、SQLite 3.53.1。每组运行三轮独立进程，每轮从空库开始，首次建库取 3 次中位数，其余各取 15 次中位数。单位为毫秒。对照提交为 `8b2defe` 和 `3d1dced`。

| 会话数 × 每条字符数 | 版本 | 首次建库 | 无变化刷新 | 中文首页 | 英文翻页 |
|---|---|---:|---:|---:|---:|
| 120 × 80 | 基线 | 2,566.55 | 337.07 | 2.01 | 2.18 |
| 120 × 80 | 开发版 | 638.80 | 71.59 | 2.09 | 2.09 |
| 300 × 12,000 | 基线 | 53,775.93 | 1,050.26 | 56.30 | 74.89 |
| 300 × 12,000 | 开发版 | 2,599.80 | 186.43 | 39.59 | 35.24 |

长记录的首次建库收益主要来自减少重复扫描。短记录查询均约 2 毫秒，中文首页略慢，短记录索引从 240 KiB 增至 300 KiB。长记录索引均约 14.8 MiB。样例没有附件、压缩或复杂工具结果，不能据此推断其他来源、真实会话和外置盘的速度。

## 批量备份与转换预览基准

[基准脚本](../../scripts/benchmark_portable.py)在临时目录生成两组会话，计时从启动仅对话备份到 ZIP 落盘。计时结束后，脚本重新打开包，逐条核对原始文件、标题历史和清单中的最终标题。转换部分用同一段英文正文构造长对话，最后一条含表情字符。输入解析完毕后才启动 `tracemalloc`，单独测量 AgentRelay JSON 预览新增的 Python 分配峰值。

```sh
python scripts/benchmark_portable.py
python scripts/benchmark_portable.py --workbuddy 30 --codex 60 --turns 2400
```

2027-01-01（UTC），Windows、Python 3.12.15。将同一份脚本复制到 v1.7.0 的 `scripts/` 目录，使用默认参数。按旧、新、新、旧、旧、新的顺序启动六个独立进程，各取三次中位数。

| 合成样本 | v1.7.0 | v1.7.1 开发版 |
|---|---:|---:|
| WorkBuddy 300 条短会话 | 4.114 秒 | 1.707 秒 |
| Codex 600 条短会话，每条 10 次改名 | 22.282 秒 | 5.113 秒 |
| 24,000 条消息，输入 25,366,989 字节 | 241,170,998 字节 | 24,396,430 字节 |

小文件读取按实际长度分配，Codex 在同一次备份中只解析一次标题索引。预览逐块检查输出字节数，仍需保留解析后的对话结构。最后一行不包含源文件解析、浏览器下载或整个进程的工作集。上述时间只反映这台机器上的合成样例，压缩记录、附件、外接盘和其他客户端需要单独测量。

## 真实客户端冒烟测试

使用官方程序或读取器核对 AgentRelay 生成或解析的合成数据。依赖只在测试环境安装。`smoke_all.py` 汇总通过、失败和跳过，单项脚本用退出码 77 表示缺少客户端或测试环境。跳过不能作为通过证据。

```sh
python scripts/smoke_all.py --json smoke-results.json
```

| 脚本 | 环境 | 核对范围 |
|---|---|---|
| `smoke_codex_resume.py` | `codex` 或 `RELAY_CODEX_BIN` | `app-server thread/resume` 的正文、工具和错误状态 |
| `smoke_dsh_native.py` | Node、Zstandard，`dsh` 或 `RELAY_DSH_MODULES` | v0 升级、追加、落盘和重开 |
| `smoke_grok_export.py` | `grok` 或 `RELAY_GROK_BIN` | 与官方导出比较显示文本、分片拼接和隐藏提示 |
| `smoke_gemini_recording.py` | Node、`RELAY_GEMINI_MODULES` | 官方 Gemini CLI core 读取 JSON、补丁和回退 |
| `smoke_opencode_session.py` | OpenCode 2 或 `RELAY_OPENCODE_BIN` | 导入会话文件，重新导出并核对问答 |
| `smoke_claude_sdk.py` | Node、`RELAY_CLAUDE_SDK_MODULES` | 官方 SDK 列出和读取两个项目下的迁入记录 |
| `smoke_claude_code.py` | 原生 `claude` 或 `RELAY_CLAUDE_BIN` | 空输入运行 `--resume`，核对写入前的缺失 ID、写入后的识别及文件不变 |
| `smoke_codebuddy_resume.py` | Node、`RELAY_CODEBUDDY_MODULES` | 临时项目下对同一 ID 执行两次空输入 `--resume`，对照写入前后的错误事件，核对文件不变 |

`*_MODULES` 指向测试安装的 `node_modules` 目录。本地运行只检查已安装的客户端，缺少的项目标为跳过，不会自动下载。不同客户端的依赖可能冲突，建议分目录安装。

[Real client compatibility](../../.github/workflows/real-clients.yml) 在 Windows x64、macOS ARM64 和 Linux x64 上分别运行上表全部八项检查。[准备脚本](../../scripts/smoke_prepare.py)只在测试机的临时目录安装客户端。便携包不包含这些客户端，用户启动、导入和转换时也不会触发安装。

- Codex、DSH 会话及 SQLite 组件、Gemini CLI core、Claude Agent SDK 和 CodeBuddy Code 跟随 npm 默认发布渠道。测试使用 Node.js 24，安装时禁用生命周期脚本。Claude Code 取自同一次安装的 SDK 平台包。
- Grok Build 1.0.122 和 OpenCode 2.7.0 使用固定版本的官方程序。每个平台都在解包和运行前校验 SHA-256。升级时需同步核对三个平台的下载地址、文件名与摘要。
- CI 使用 `--require-all`，只运行准备步骤指定的客户端。安装失败会显示为跳过，任何一项自动检查跳过或失败都会让该系统的作业失败。查看运行摘要可核对版本和跳过原因，各系统的 `smoke-*.json` 保留详细结果。两版 WorkBuddy 的桌面侧栏与真实续聊始终单列为人工检查。

这些检查使用临时目录和合成会话。Codex 另有 Windows → Ubuntu → Windows 原生会话往返，使用本地回环服务验证续写及重启后恢复。Claude Code 与 CodeBuddy 的空输入检查只验证客户端能识别迁入的会话。真实账号登录与在线模型续聊需另行验证。

Codex 冒烟测试逐项核对两轮会话的正文、可读思考、工具参数、成功结果和失败结果，不能仅靠轮次与项目数量判通过。
测试会先关闭客户端输入、等待进程和输出读取线程退出，再清理临时目录；Windows 的短暂文件占用做有限重试，持续失败仍报告错误。
子进程输出按 UTF-8 捕获，避免中文 Windows 默认 GBK 编码把真实错误遮蔽。

## 格式漂移告警

两个计划任务（每日的 `format-health`、每周的 `real-clients`）失败时，`alert` 作业会调用 `scripts/drift_issue.py`：

- 只在 **定时触发** 且上游作业失败时执行；手动触发和 push 触发由发起人自己看结果。
- 用标签 `format-drift` 找同名的未关闭 issue：没有就新建（`real-clients` 会附上软件×系统支持表），已有就追加评论，不会每周刷出新 issue。
- 问题修复后手动关闭该 issue；下次再失败会重新建一个。
- 需要工作流的 `issues: write` 权限（作业里已声明），不使用任何额外密钥。

## 网页界面的多语言

稳定词条放在 `app/web/locales.zh.json` 与 `app/web/locales.en.json`。网页测试核对词条、占位符和运行时切换，具体写法见[国际化维护](i18n.md)。
