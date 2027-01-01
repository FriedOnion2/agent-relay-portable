# Compatibility summary

This page covers **v1.7.1** and the client checks repeated on January 1, 2027. See the [Chinese evidence log](../reference/compatibility.md) for details and the [changelog](../../CHANGELOG.md) for published releases.

## Current support

| Source key | Native write target | Scope |
|---|---|---|
| `codex` | Yes | JSONL and Zstd rollouts, fork ancestry, rollbacks and duplicate ID selection. Desktop manages its own index |
| `claude`, `claude_sdk` | Both | The active parent chain in shared project logs. The creator cannot be inferred |
| `workbuddy`, `workbuddy_ai` | Both | Independent stores. Native restore does not register desktop sidebar entries |
| `codebuddy` | CLI only | Reads CLI and IDE. Native IDE moves require a uniquely matching workspace |
| `dsh` | Yes | Reads v0 through v4 logs and writes a v0 log for the client to upgrade |
| `dsh_sqlite` | Read-only | Schema 3, logical v4. Restores individual conversations into `imports/dsh_sqlite` |
| `grok` | Read-only | Grok Build update logs or legacy cache. Restores into `imports/grok` |
| `gemini` | Read-only | Gemini CLI JSON and JSONL. Can export a redacted session file |
| `antigravity` | Read-only | Per-turn transcripts, artifacts and text handoff |
| `gemini_apps` | Read-only | Takeout JSON and snapshots of loaded Windows chats |
| `yuanbao` | Read-only | Compatible Tencent Yuanbao JSON exports restored to AgentRelay |

Of 13 built-in sources, seven accept native writes. File-level regression covers all 42 directed pairs among those seven. [File conversion](convert-history.md) also reads ChatGPT, Claude and Grok web exports and OpenCode files. These are separate from local sources. Gemini CLI and OpenCode handle their own imports.

## Official client and reader checks

These Windows checks used temporary synthetic data without a real account, online model or historical tool execution. Each result applies to the version and operation shown.

| Program | Version | Verified operation |
|---|---|---|
| Codex CLI | `0.180.0` | Two turns via `app-server thread/resume`, including tools and error status |
| DeepSeek Harness | `0.4.0-rc.2` | List, import v0 into SQLite v4, append, flush and reopen |
| Grok Build | `1.0.122` | Compare local reading with `grok export`. Read-only |
| Claude Agent SDK | `0.3.358` | `listSessions` and `getSessionMessages` on two imported project histories including a non-ASCII path |
| Claude Code | `2.1.358` | With empty input, `--resume` rejected the missing ID and accepted it after import. With persistence disabled the file stayed unchanged. Signed-in continuation remains untested |
| CodeBuddy Code | `2.192.0` | `--resume` rejected a missing ID, then accepted the same ID after import. The file stayed unchanged. Signed-in display and continuation remain untested |
| Gemini CLI core | `0.74.1` | Generated JSON, JSONL patch and rewind |
| OpenCode | `2.7.0` | Import one session and export it again to compare the text |

In addition to the local Windows tests, [cross-platform checks](https://github.com/FriedOnion2/agent-relay-portable/actions/runs/53103311138) verified Codex CLI 0.180.0 and DSH 0.4.0-rc.2 on macOS and Linux. A native Codex archive traveled from Windows to Ubuntu 22.04 and back to Windows. After each move, the client continued the session with a local test response and read it back after a restart.

**Development builds** correct a directory naming issue that can prevent CodeBuddy Code from finding sessions imported by v1.7.1 on Linux and macOS. Existing files remain in place and can still be read in AgentRelay. The [cross-platform workflow](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/real-clients.yml) reports individual versions and results for eight official clients and readers on all three systems. The two WorkBuddy desktop checks remain manual.

CodeBuddy Code and WorkBuddy AI derive directory names from path text without accessing the directories named in a transcript. For a project opened through a symlink, select the actual target directory when importing.

On Windows, the v1.7.0 release created a full backup of 12 synthetic Codex sessions with ten title records each. After moving that archive, the v1.7.1 candidate skipped all 12 unchanged sessions and picked up just one after a rename. Both versions could continue the incremental chain. The original backup stayed intact.

Claude desktop continuation, both WorkBuddy editions after restore, signed-in CodeBuddy continuation and real xAI web archives still need validation. In earlier WorkBuddy AI 5.8.4 checks, native reading and ZIP roundtrip passed but the restored copy was absent from the sidebar and global search.

## Development migration checks on 2026-11-26

CodeBuddy CLI and Claude Agent SDK pass file round trips with both WorkBuddy editions. All 42 directed pairs among seven writable entries preserve a four-turn text fixture. Windows CodeBuddy Code 2.187.0 accepted the imported ID with `--resume` and rejected a missing ID. No model turn was sent.  Claude Agent SDK 0.2.189 listed and read an imported conversation. Gemini CLI 0.71.1 imported a session file under a new ID, listed it and exposed both turns for export. Antigravity exports user and assistant transcript turns and accepts a manual new-chat text handoff. The matrix below records earlier versions.

Implementation references include [Gemini CLI session import](https://github.com/google-gemini/gemini-cli/blob/main/packages/cli/src/gemini.tsx), [Antigravity transcript records](https://github.com/rimio-ai/rimz/blob/main/docs/externals/agent-adapter/antigravity-reference.md), [Antigravity native resume](https://antigravity.google/docs/cli/commands/resume/). [showagent](https://github.com/aytzey/showagent) also documents the limits of conversion into Antigravity.

## WorkBuddy edition transfer matrix

The current matrix includes the later addition of CodeBuddy CLI and Claude Agent SDK writes. Their read-only status in the 2026-10-20 test is historical.

| Other endpoint | Domestic WorkBuddy | WorkBuddy AI International |
|---|---|---|
| Other WorkBuddy edition | Both directions | Both directions |
| DSH logs, Claude Code, Codex | Both directions | Both directions |
| CodeBuddy CLI, shared Claude Agent SDK store | Both directions | Both directions |
| Grok Build, DSH SQLite, Gemini CLI, Antigravity, Gemini Apps, Yuanbao | From those sources only | From those sources only |

Checks across fixtures cover text, readable reasoning, tool order, arguments, results and error flags, title, project mapping and unchanged source files. Tool names follow the existing mappings. Argument protocol compatibility remains client-specific.

Another regression places the same session ID with different content in each edition and checks separate listing identities, archive `agent` / `source` fields, restore destinations, and unchanged source files. Codex roundtrip previously lost tool-result error flags; Relay-generated records now preserve an explicit annotation (see the [format contract](../reference/formats/codex.md)). These are file-level checks. They do not establish domestic client recovery, international desktop indexing, or resumed conversations in either edition.

All 14 directions also passed actual CLI `transfer --json` invocations against temporary stores, checking source/target identities, content, error flags, project mapping, and unchanged source files. Local Codex `0.163.0-alpha.10.2` read the imported fixture through `app-server thread/resume` (two turns, 5 / 2 history items), confirming that the annotation does not block history recovery in this version. No new model turn was requested, and this is not evidence of WorkBuddy client resume.

## Supported systems

Windows 10/11 x64, Ubuntu 22.04+ / glibc 2.35+ x64, macOS ARM64 14+ / Intel 15+. The four runtimes ship in one bundle and do not depend on the target machine's Python or Node. Client installation and sign-in, external Skill dependencies, mount permissions and a vendor's actual resumption still have to be checked on the target device.

The web page **Environment** checks the OS, CPU, write access to the data directory, free space, the runtime directory actually in use, Python and Zstandard. The bundle launcher verifies the runtime archive's SHA-256 on start; the panel never reports an already-unpacked cache as integrity-verified. Read-only media can be browsed; choose a writable local directory for storage, and saving device settings needs a writable portable root.

## What was verified for 1.0.0

On 2026-10-10 a cross-system run used a real Codex `0.162.1` and completed a native session-package round trip Windows → Ubuntu 22.04 → Windows. At each stop it checked text, reasoning, and the arguments / results / error status of two tool calls; after mapping to the current device's project it resumed the conversation and restarted the client to read back the added content. It also checked package checksums, that the source package is unchanged, and that a same-id conflict stops with the target files untouched.

The samples and agent roots were temporary directories. The resumed answer came from a loopback Responses test endpoint: no sign-in, no paid model, no historical tool execution. It verifies client resumption and on-disk recovery, **not** online models, real project environments or external tools. The release pipeline runs this gate again and also validates the four frozen runtimes and the final bundle's launch.

In the same three-system client check, Codex `0.162.1` history recovery and DSH `0.2.0-rc.2` listing, v0 → v4 upgrade and recovery passed. The DSH test did not write a new turn to disk. Automatic client tests for Claude / WorkBuddy / CodeBuddy were explicitly skipped and do not count as passed. A Mac test passed by user report, without a client scope. The Ubuntu environment was a GitHub-hosted Ubuntu 22.04, not a dual-boot partition on the maintainer's machine.

Release 1.0.0 predates generic writes to CodeBuddy CLI and the SDK. See the current table above. Portable package manifest v1 and SQLite index schema v1 stay as released; unknown versions are still refused. See [Known limitations](limitations.md).

## Format health check

The page's "format self-check" only generates samples in a temporary directory; it does not read real conversations, run historical tools or call models. The CLI can export JSON and a static HTML report:

```sh
python app/cli.py health --output health-output
```

A [daily format regression](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/format-health.yml) produces a downloadable artifact on Windows, Linux and Mac (kept 30 days). A sample passing means the sample was read successfully; only sources that support native read-back verify that ability. When the client version has no firm evidence it shows "unknown"; latest-version compatibility stays `unknown` and real resumption `not-tested`, and a passing regression never turns them green.

## Migration preview

- The generic migration, Windows/Ubuntu native migration and package restore first list what is kept, degraded, dropped or unknown, and only run after you confirm; cancelling writes nothing. Tool-name mapping does not convert arguments; an image description or reasoning text is not the same as native-feature preservation. Native migration keeps the records, but attachments, sub-agent side files, desktop indexes and resumption state are outside the full guarantee.
- The CLI migration commands and `restore-session` accept `--dry-run` for a preview only. Pass the returned `token` to the same command with `--preview-token`; it is refused if the source records, options or target directory changed. Calls without a token skip that consistency check.
- A token binds the IR, the readable native source files / IDE referenced messages, and the options; a package preview fully validates the SHA-256 and declarations in the package. A preview does not lock third-party software, so stop the source and target tools from writing before you run. Target-id conflicts, strict native format validation and unique IDE workspace matching are still checked at run time, so a successful preview does not prove that the restore will succeed.
- **Several Codex rollouts with one id (dev build, not in 1.0.0):** each file uses `<native-id>@<suffix>` as its selection id; the JSON list keeps `native_id` and `variant_count`. An ambiguous id stops the operation, and a vanished selected file never falls back to another rollout. Nothing is merged or assumed to be the latest or complete.
