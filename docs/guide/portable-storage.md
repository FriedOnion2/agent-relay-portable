# 对话与 Skill 的跨设备存储

会话包恢复现在先显示保真度预览，确认后核对包与选项是否改变；取消不写入。CLI `restore-session` 支持 `--dry-run` 和 `--preview-token`。本机路径在「环境与兼容」重选，覆盖配置按设备保存在 `devices/`，不会把设备 A 的选择当作设备 B 的默认目标。

对话包保存在项目目录 `storage/conversations/<agent>/<包ID>.zip`。把整个 `storage` 文件夹放到移动盘
或复制到另一台设备，启动那台设备上的 AgentRelay 即可恢复。也可以只复制一个 ZIP 包。
Release 总包中默认 `storage/` 位于总包根目录，Windows / Mac / Linux 共用，不落在解压运行库的本机缓存内。
默认目录相对程序定位，不依赖原设备的盘符；`--storage` 或 `RELAY_STORAGE_HOME` 可以指定另一存储目录。

## 先选保存方式

| 要保留的内容 | 选择 | 恢复边界 |
|---|---|---|
| 可独立搬运的原生会话文件 | 原生会话 ZIP | 在同款目标软件目录恢复。依赖父日志或包含隐藏前缀的 Codex 分支不能单独原生打包 |
| Grok Build、DSH SQLite、Gemini 等只读来源的单条历史 | 标准化会话 ZIP | 在 AgentRelay 导入目录恢复，不改动厂商数据库或写回客户端 |
| 可分享的说明和代码片段 | [格式转换](convert-history.md)或 Markdown 阅读包 | 分享前启用脱敏并人工复核。阅读包不支持原生恢复 |

ZIP 包未加密。原生备份中的敏感信息扫描只作提醒。保存整机或项目备份时，程序复核选中会话的来源和项目，跳过或报告读取期间发生变化的记录。保存后请查看成功项与错误清单，再移走存储介质。

备份期间请暂停会话改名和来源目录切换。每个来源使用开始扫描时选定的目录。Codex 的会话清单和改名历史来自同一份标题索引。如果结束核对时索引已变化，整机或仅对话备份不会生成总包。请等 Codex 停止写入后重试。分开保存的单会话 ZIP 会保留已经完成的副本，重试前可先检查已保存列表。

## 移动硬盘独立运行

使用完整 Release 总包，保留 `runtimes/` 和各系统启动器，即可离线启动，不需要目标设备安装 Python、Node.js 或 Zstandard。源码 ZIP 不包含独立运行时。总包把当前系统的运行时解压到本机可写缓存，以兼容移动盘 `noexec`、exFAT 和 macOS 符号链接差异；因此“独立运行”指无需安装开发环境，并非完全不写本机缓存。

缓存按版本及运行时归档 SHA-256 前 16 位区分；同版本重新打包时不会继续使用旧缓存。每次启动仍校验归档完整 SHA-256。`config.json`、`devices/`、`storage/`、`index/` 和通常的 `logs/` 留在移动盘总包根目录；macOS 在盘不可写时可将启动诊断日志写入本机日志目录。不要把缓存当作对话备份。

搬动前退出服务，再复制整个目录。共享配置中的相对 Agent 路径随目录搬迁；本机 Agent 的绝对路径不可访问时需重新选择，不自动重写或回退到另一软件的目录。历史正文、Skill 内路径和插件依赖也不会自动变为可移植路径。目标 Agent 本身仍需在新设备安装并登录。

2026-10-20 增加原生独立包搬迁检查：复制完整程序目录，存包并建立索引后移动目录、移除旧路径；清空 PATH、不设置数据根覆盖变量，从其他工作目录启动，验证相对配置、会话列表、原生 ZIP、离线搜索、恢复和操作日志位置。此检查随四平台打包执行；Windows 本机通过，其他平台以对应 CI 结果为准。它不模拟物理断电或所有移动硬盘文件系统。

同轮 Windows 实测还将最新构建的完整独立包从 C: 移到 D:，移除 C: 原目录后清空 PATH 启动；相对配置、ZIP 列表、离线搜索及恢复通过。两卷均为本机 NTFS；本轮未挂载外置盘，不能将此结果写成真实 exFAT / USB 硬盘插拔测试。

## 网页操作

### 一键导出与导入

在「跨设备搬运」页的顶部勾选本机 Agent，再点三个独立按钮之一：

- **整机搬家**：将所选来源可打包的会话和可发现的 Skill 目录合成一个 ZIP。
- **仅对话**：只打包全部原生会话，保留各 Agent 的独立标识。
- **阅读文件**：将全部对话导出为按 Agent 分类的 Markdown ZIP，可选包含思考；这个包不能恢复原生会话。

导出包自动下载，并在移动盘的 `storage/backups/` 保留一份。未安装的 Agent 可不选；Claude Code 与 SDK 共用的相同文件路径只打包一次。Skill 扫描沿用默认候选目录，尚未覆盖的自定义目录继续用下方单项 Skill 存储。包不包含账号配置、登录状态、软件安装包、项目文件或离线搜索索引；“整机搬家”指所选 Agent 可读取的对话与 Skill，不是整盘镜像。

到新设备后选择 ZIP 文件（也可填写完整路径），核对每个原项目对应的本机目录，按 Agent 指定 Skill 根目录或留空使用默认目录。点「预览批量导入」，检查可导入、跳过、需修正三类结果，再点「确认，一键导入」。项目目录必须存在；阻断项修正前不会写入任何项目。包、配置、目录映射或目标状态变化后需要重新预览。

默认保留 ID 并跳过冲突；也可选择独立副本，使用稳定的新 ID 和 Skill 目录名，重试时不会无限生成副本。同 ID 的多个 Codex rollout 均可导出；保留 ID 时只恢复一份并显示其余跳过，以独立副本恢复可保留各份。默认不覆盖，失败逐项报告；取消保留已完成的恢复，重试跳过已完成项。源读取失败会标记部分导出并将错误写入清单，不会显示为完整成功。任务与全文索引共用单个后台任务槽。

上限仍为单文件 32 MiB、每包原始文件总计 256 MiB、4096 个文件，超过总容量时不发布截断的包。可减少所选 Agent，或使用下方的单会话、Skill 存储。上传也受大小与全量校验限制；所有包未加密。原生会话里的敏感内容不会自动删除；Markdown 导出也不自动脱敏。关闭目标软件后再恢复；恢复文件不保证客户端侧栏索引和真实续聊。

### 单会话包存储与恢复

1. 关闭正在写入源会话的 Agent。在左侧列表勾选会话，或点击“全选当前列表”，再点击“存储所选对话”；单条也可预览后点击“存储此会话”。
2. 如需自定义存储目录，先在“对话存储”面板填写目录。结果显示按 Agent 分类保存的包路径，该面板也可列出所有已保存的包。
3. 将包复制到目标设备；在“对话存储”中选择包，或填写外部 ZIP 包路径。
4. 填写目标设备上已存在的项目目录，关闭目标 Agent，点击“恢复到对应软件”。

全选只包含当前列表中的可读取项目；不跨 Agent，也不选中搜索过滤掉的项目。切换来源或重新搜索会清空选择。
批量逐项保存，成功项取消勾选，失败项保留勾选，结果显示数量、包路径和失败原因；可继续重试失败项。
下方单会话包逐包恢复；搬家包使用顶部的批量导入入口。

目标已有相同会话 ID 时拒绝覆盖。可填写新的 UUID，另存一份。恢复结果给出新文件路径、会话 ID 和
可用的恢复命令；软件中的真实续聊仍需核对。两端新增内容不自动合并。

## 命令行操作

```sh
# 一条或多条会话；ID 取 list 的输出，压缩 DSH 使用装有 zstandard 的 Python
python app/cli.py store-sessions codex <ID1> <ID2>
python app/cli.py store-sessions claude --all
python app/cli.py store-sessions windows_codebuddy <完整ID> --storage /media/alice/USB/relay-storage
python app/cli.py stored-sessions --agent codex

# 到目标设备后，使用该设备的真实项目路径
python app/cli.py restore-session <会话包.zip> --cwd <本机项目绝对路径>
python app/cli.py restore-session <会话包.zip> --cwd <本机项目绝对路径> --session-id 11111111-1111-4111-8111-111111111111
```

`--all` 每条会话独立成包，失败项会输出 errors 并返回非零状态；成功项的包仍保留。
会话包只恢复到对应 Agent；跨 Agent 转换继续使用 `transfer`，避免混淆两种行为。

## 包内容和边界

每包含原生记录、版本化 manifest、每个文件的字节数与 SHA-256：

- WorkBuddy / Claude / SDK / CodeBuddy CLI：对应原生 JSONL。
- Codex：rollout 和仅属于该会话的标题索引条目；不复制整库、不修改 Desktop SQLite。
- CodeBuddy IDE：会话 manifest、引用的消息文件及仅属于该会话的工作区索引条目。
- DSH：原生 canonical 日志，支持 v4 和可验证的 v0 seed 原生恢复；其他旧世代先由 DSH 升级。

恢复映射 cwd 等项目元数据，正文和历史工具参数保持原样。CodeBuddy IDE 需要目标项目中已存在的
唯一原生工作区：先在目标软件创建一条会话并关闭软件。SDK 仍使用 Claude 共享存储，不能凭日志判断创建者。
DSH 分叉必须保留原 ID；搬家包按父会话先、子会话后恢复。缺失父会话、循环依赖、独立副本策略下的父子关系以及独立子代理会在预览中阻断。单包需手动先恢复父会话。附件与子代理旁路文件不包含在会话包中。

包不包含 Agent 登录配置或凭据；原生会话正文可能包含用户写入的敏感内容，包本身没有加密。
列表只读清单；恢复前才逐文件校验 SHA、CRC、大小和路径。符号链接、越界路径、重复大小写文件名、
未声明条目和损坏包会被拒绝，不向目标目录解压整个归档。
限制为单文件 32 MiB、每包原始文件总计 256 MiB、最多 4096 个文件；损坏或读取截断不会静默保存为完整包。
默认 `storage/` 已从 Git 忽略，发布代码不会附带你的对话包。

## Skill 跨设备存储

Skill 包保存在 `storage/skills/<agent>/<包ID>.zip`，保存 `SKILL.md`、脚本、references 和资源文件。
包的版本、SHA 校验与大小限制和会话包相同；脚本内容仅作为文件，不会执行其中的指令。

网页点击“Skill 存储”，选择 Agent，点击“查找 Skill”。未找到时填写实际 Skill 根目录，再扫描。
勾选目录或点击“全选当前列表”，点击“存储所选 Skill”批量保存；也可直接填写一个含 `SKILL.md` 的目录，
点击“存储 Skill”保存单项。全选仅包含可读取目录，重新扫描或切换 Agent 清空选择；失败项保留勾选，结果报告成功和失败数量。
复制包到目标设备后，在该面板选包、目标 Agent、
实际 Skill 根目录，点击“恢复 Skill”。已有同名目录（包括空目录）不会覆盖，填写新目录名可以另存一份。

```sh
python app/cli.py skills codex
python app/cli.py skills claude --skills-dir <实际Skill根目录>
python app/cli.py store-skills codex <包含SKILL.md的目录>
python app/cli.py store-skills claude --all --skills-dir <实际Skill根目录>
python app/cli.py stored-skills --agent claude

# 复制 ZIP 或整个 storage 后，在目标设备恢复
python app/cli.py restore-skill <Skill包.zip> --skills-dir <目标设备Skill根目录>
python app/cli.py restore-skill <Skill包.zip> --agent codex --skills-dir <目标Skill根目录> --name <新目录名>
```

默认扫描候选目录：Codex 的 `~/.agents/skills` 和 `~/.codex/skills`，Claude / SDK 的 `.claude/skills`，
其余 Agent 的 `<Agent根目录>/skills`。Codex 默认恢复到 `.agents/skills`；如使用旧目录、项目级 Skill
或插件管理位置，请通过 `--skills-dir` 指定。WorkBuddy / DSH / CodeBuddy 的目录是扫描候选，
不保证每个厂商版本都会从那里自动加载；实际发现位置以软件配置为准。
双系统来源支持 Windows / Ubuntu 用户目录中的相应候选路径。`--storage` 可使用同一移动盘存储目录。

不会收集 `.git`、虚拟环境、node_modules、缓存以及 `.env*`、`auth.json`、credentials、SSH 私钥名、
`.pem` / `.key` 文件；排除项在包清单中列出；网页单项存储结果也显示排除清单。链接或 Windows reparse point 会被拒绝，
请指定实际文件目录；隐藏的内置 `.system` 目录不会被批量扫描。
复制时保留源脚本执行标记；带 shebang 的脚本在 Linux/macOS 恢复为可执行文件。
空目录不打包。Skill 内的绝对路径、依赖和各 Agent 的工具差异不会自动改写，必要时在目标软件中调整。
跨 Agent 恢复只复制标准目录内容，不保证其指令、权限、插件或工具接口兼容。
