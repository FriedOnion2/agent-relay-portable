# Known limitations

Known limits and unverified items. Chinese original: [reference/limitations.md](../reference/limitations.md), which wins if the two differ.

- Codex supports plain and Zstandard rollouts up to 128 MiB expanded. Backups compress plain rollouts above 32 MiB and require each stored member to fit within 32 MiB.
- WorkBuddy / Claude / SDK / CodeBuddy CLI read at most 32 MiB. Beyond that, marked partial content can be exported but migration stops. DSH data (plain or decompressed) and total CodeBuddy IDE reads over the limit are refused.
- Claude / SDK read the current `parentUuid` main chain by default and do not merge old branches or sub-agents. Original text from before a compaction stays in the source file but is not migrated again as current context.
- DSH export keeps the event history. It does not replay surface replacement, compaction, seed or native resume state.
- Native DSH segment stores use generated columns with [SQLite JSON operators](https://sqlite.org/releaselog/3_38_0.html). Source and pip installations need Python linked against SQLite 3.38+ with JSON enabled for this source. Run `python app/cli.py health` or `relay health` to check. The portable build verifies these features before packaging.
- Seven targets accept native writes. CodeBuddy receives CLI sessions and Claude SDK uses shared storage. Grok Build, DSH SQLite, Gemini CLI, Antigravity, Gemini Apps and Yuanbao are read-only. See [compatibility](compatibility.md).
- Grok Build and DSH SQLite portable copies restore into AgentRelay's `imports/` directory. Grok summary counts can differ from visible messages after rewinds. Grok web JSON support is based on samples and has not been tested against a real account archive.
- [File conversion](convert-history.md) limits input and output to 32 MiB each. It cannot reconstruct attachments, private runtime state or unreadable thinking. Gemini CLI and OpenCode 2 files carry redacted user and assistant text from one chat. Redaction is opt-in for ordinary CLI conversions. Review the result before sharing.
- Tencent Yuanbao is supported only through compatible JSON exports: obtain the local JSON first, and ZIPs are restored into AgentRelay's export directory. Reading the desktop database automatically, writing back to Yuanbao, cloud collection and Yuanbao Skill management are not implemented. Synthetic format tests cannot prove that a real export is complete or that the client can resume. See the [Yuanbao format contract](../reference/formats/yuanbao.md) (Chinese).
- DSH import writes v0 native Zstd logs. It is compatible with the local 0.1.2-rc.1 and has also been verified for strict migration to v4 against the official 0.2.1-alpha.1 format catalogue. Imported history has tool calls turned off; a tool call without a result is kept as text and is not pending work. Images and non-native content blocks degrade to annotated text. The target working directory must be an absolute path on the current system.
- Native transfers between matching applications preserve their records. DSH supports full v4 and verifiable v0 seeds; forks migrate the parent session first, and sub-agents are not imported on their own. CodeBuddy IDE needs a uniquely matching existing native workspace and must be imported with the app closed.
- Stream-json output saved by an SDK application is not a native transcript; applications with persistence off or using only an external SessionStore may have no default local history.
- The CodeBuddy CLI/IDE formats come from third-party consumer observation and have not been validated against a vendor-native resume protocol; see [source formats](../reference/source-formats.md) (Chinese).
- Images, encrypted reasoning and vendor-specific metadata are not guaranteed to be preserved.
- Tool-name translation neither installs the target's tools nor converts each tool's argument protocol.
- Codex Desktop may need its own database index; a generated JSONL does not guarantee the session shows up in the desktop list.
- Target tool formats may change; a read-back test passing in this program is no substitute for actually resuming in the target tool.
- Both the `.app` and terminal launches were tested on an Apple Silicon Mac; Gatekeeper permissions on other machines and native resumption in the target tools still need verification.
