# CodeBuddy 格式契约

- 位置：CLI：`~/.codebuddy/projects`；IDE：Windows `%LOCALAPPDATA%/CodeBuddyExtension/Data`，Mac `~/Library/Application Support/CodeBuddyExtension/Data`，Linux `~/.config/CodeBuddyExtension/Data`。
- 识别：CLI JSONL 与 IDE history manifest / messages 分别识别，ID 带格式和路径前缀；显式根目录只扫描指定位置。
- 能力：读取、导出、迁出；原生同款迁移/存包恢复，IDE 需唯一匹配的现有工作区；跨软件迁入使用 CLI 的 projects JSONL。
- 验证与限制：健康度覆盖 CLI，不覆盖 IDE。IDE 合成回归验证引用和索引失败撤回。Windows CodeBuddy Code 2.192.0 在[离线对照测试](../../../scripts/smoke_codebuddy_resume.py)中用 `--resume` 识别了迁入的 CLI 会话 ID。两次调用都返回退出码 0，只有写入前返回找不到会话的错误事件。测试没有提交新提示，登录后的正文显示和续聊仍待核对。

CLI 识别会话分隔、重新发送和标题事件。IDE 按 manifest 核对引用消息和活跃分支。隐藏上下文不会作为普通问答迁出。备份前复核实际复制的消息，避免把读取过程中更换的文件打进同一个包。

**开发版修复**。v1.7.1 在 macOS 和 Linux 写入的 CLI 会话可能出现在带多余前导短横线的项目目录中，导致 CodeBuddy Code 无法从目标项目恢复。新版按客户端规则保留路径中的大小写、空格和中文，合并连续短横线并去除首尾短横线。项目目录名超过 255 个 UTF-8 字节时，使用最多 180 字节的完整字符前缀和客户端规定的后缀。普通迁入和原生恢复共用此规则。升级不会移动旧文件，已受影响的会话可在 AgentRelay 中读取并重新迁入，保留旧副本以便核对。

CodeBuddy Code 和 WorkBuddy AI 计算目录名时只处理路径文本，不访问历史记录指向的目录。若项目通过符号链接打开，迁入时请指定链接指向的实际项目路径，以便客户端找到会话。

Windows 与 Ubuntu 用户目录备份通过独立只读来源读取。迁移必须指定目标系统实际项目目录；正文、工具参数中的旧路径不重写，同 ID 不覆盖。附件、子代理旁路文件和完整客户端运行状态不在原生包保证范围。

格式证据与详细识别规则见 [来源格式](../source-formats.md)，验证层级及每日报告见 [兼容状态](../compatibility.md)。适配器 API v1；当前健康度样本版本 1，客户端版本没有依据时显示未知。
