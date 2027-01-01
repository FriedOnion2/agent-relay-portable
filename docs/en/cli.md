# Command-line reference

The entry point is `app/cli.py`, identical on all three platforms (use `python` instead of `python3` on Windows):

```bash
python3 app/cli.py <command> [options]
python3 app/cli.py <command> --help      # all options of that command
```

Commands are grouped by purpose below. `--help` is authoritative for full options; this page lists the common ones and the pitfalls. Chinese original: [reference/cli.md](../reference/cli.md).

## Output language

Command-line output (including `--help` and error messages) is Chinese by default. For English, put `--lang en` **before** the subcommand, or set the environment variable `RELAY_LANG=en`:

```bash
python3 app/cli.py --lang en sources
RELAY_LANG=en python3 app/cli.py doctor
```

`--lang` wins over the environment variable, and an unknown language falls back to Chinese. The language is **not** taken from your system locale, so existing scripts keep their output. `--json` output is unaffected; the Markdown written by `export` follows the chosen language.

## Conversation history conversion

`convert-session <source> <ID>` reads one local session into a new file. Use the full ID from `list`. Source-specific read limits apply and output is limited to 32 MiB. Use `--preview` to check what will be kept and omitted.

```bash
python3 app/cli.py --lang en list grok
python3 app/cli.py --lang en convert-session grok SESSION_ID --to messages-jsonl --redact-secrets --preview
python3 app/cli.py --lang en convert-session grok SESSION_ID --to messages-jsonl --redact-secrets -o grok.jsonl
```

`convert-file <file> --preview` lists conversations and export counts without writing a file. Select one with `--number N` (one-based) or omit it for all. Use `-o` to create a new file. Existing files are never overwritten.

```bash
python3 app/cli.py --lang en convert-file conversations.json --preview
python3 app/cli.py --lang en convert-file conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python3 app/cli.py --lang en convert-file history.jsonl --to agentrelay-json -o archive.json
```

The reader recognizes the active ChatGPT branch, Claude and Grok web exports, OpenCode, Gemini CLI, AgentRelay and generic message JSON/JSONL. Use `--from` to constrain detection. Targets are `markdown` (default), `txt`, `messages-json`, `messages-jsonl`, `agentrelay-json`, `gemini-session` and `opencode-session`.

Both commands accept `--include-thinking` for readable thinking and `--redact-secrets` for redaction. Gemini CLI and OpenCode 2 require one conversation and always keep only redacted user and assistant text. For `convert-file`, input and output are each limited to 32 MiB, with at most 4,096 conversations, 100,000 messages and 64 levels of nesting. Conversion leaves client profiles untouched. See the [format guide and working examples](convert-history.md).

## Batch backup and import

`backup` exports a full native backup, sessions only, or a ZIP of Markdown reading files. All three return JSON with the archive path, counts and errors. Without `--agents`, it scans built-in local sources. Partial exports return a nonzero exit code, retain successful items and list failures in the manifest.

```bash
python3 app/cli.py backup --mode all --agents workbuddy workbuddy_ai codex
python3 app/cli.py backup --mode sessions --agents claude codex
python3 app/cli.py backup --mode markdown --agents claude --no-thinking --redact-secrets
python3 app/cli.py import-backup <backup.zip> --mapping mapping.json --dry-run
python3 app/cli.py import-backup <backup.zip> --mapping mapping.json --preview-token <token>
```

`import-backup` accepts native backups; Markdown archives are for reading only. Example mapping: `{"projects":{"C:/old/project":"/home/alice/project"},"skills":{"codex":"/home/alice/.agents/skills"},"conflict":"skip"}`. Project directories must exist. The conflict policy is `skip` (default) or `copy`. Preview writes nothing; import requires its token. Blockers prevent all writes; individual failures during execution are reported while completed restores are kept. See [installation and storage](install.md).

## Source names

In `list`, `show`, `transfer` and similar commands, a "source" is one of:

| Name | Meaning |
|---|---|
| `workbuddy` `workbuddy_ai` `dsh` `codebuddy` `claude` `claude_sdk` `codex` | Read and write. Cross-client writes to CodeBuddy use the CLI format |
| `yuanbao` `gemini` `antigravity` `gemini_apps` `grok` `dsh_sqlite` | Read-only sources. Migrate out to a writable target |
| `windows_<name>` | The same tool's sessions on a mounted Windows partition (Ubuntu dual boot, read-only) |
| `ubuntu_<name>` | Sessions in a backed-up Ubuntu user directory that Windows can access (read-only) |

Only the seven names in the first row accept `transfer --to` or the cross-system prefixes. `grok` reads local Grok Build logs. For Grok web exports use `convert-file`. `dsh_sqlite` reads the database. Write DSH sessions with `--to dsh`. Yuanbao reads compatible JSON exports.

Use the full session id from `list` (CodeBuddy and DSH ids may carry a path prefix); an abbreviation that matches several sessions is an error.

## Inspect the environment and sessions

| Command | Purpose |
|---|---|
| `doctor` | Environment check: Python, each source's session directory and count. Run it first on a new machine |
| `sources [--json]` | Which sources are available and how many sessions each has |
| `list <source> [-f keyword] [-n count] [--json]` | List sessions; `-f` filters by title, directory or id |
| `show <source> <id> [--role …] [--head N] [--max-chars N] [--json]` | View content |
| `health [--output dir]` | Self-check with temporary synthetic samples; it does **not** verify that real clients can resume |
| `device-config [--agent name] [--home dir]` | Show the device check; set this machine's session root for a tool (omit `--home` value to restore auto-detect), without affecting other devices |

## Migrate and verify

| Command | Purpose |
|---|---|
| `transfer <source> <id> --to <target>` | Migrate one session to another tool |
| `batch <source> --to <target>` | Migrate many; **dry run by default, add `--yes` to write** |
| `diff <source> <id> <source2> <id2> [--max N] [--json]` | Compare two sessions (check nothing was lost). Exit code 1 when they differ |
| `scan <source> <id> [--json]` | Look for suspected keys, tokens and passwords; reports type, position and length only |
| `history [--limit N] [--json]` | List the write operations performed on target tools |
| `undo <operation-id> [--force]` | Undo a write: delete created files, truncate appended indexes. Files modified after writing are kept unless `--force` |

Common `transfer` options:

| Option | Meaning |
|---|---|
| `--cwd dir` | Working directory in the target; defaults to the source session's. Required as a local absolute path when migrating across systems (a Windows session on a Mac) |
| `--session-id ID` | New session id; never overwrites an existing one, must not contain path separators |
| `--title text` | Override the title |
| `--no-thinking` | Do not migrate reasoning |
| `--keep-tool-names` | Do not translate tool names |
| `--redact-secrets` | Replace suspected secrets with `[REDACTED:<type>]` before writing |
| `--dry-run` | Produce a fidelity report without writing. The report contains a `token` |
| `--preview-token token` | Run a confirmed preview; refused if the source or options changed meanwhile |

`batch` also takes `--ids a,b,c` (or `--filter` to select), `--limit` (max 500), `--on-conflict skip|new|fail` (what to do when the target already holds a result from the same source; default `skip`) and `--stop-on-error`.

## Export and import files

| Command | Purpose |
|---|---|
| `export <source> <id> [-o file]` | Export a Markdown hand-off document; `--no-thinking`, `--no-tools`, `--max-chars N`, `--redact-secrets` trim the content |
| `import-yuanbao <JSON file>` | Import a Yuanbao JSON export (never reads or modifies the Yuanbao client database) |
| `import-gemini-apps <JSON file>` | Import extracted Takeout JSON from My Activity → Gemini Apps. Each activity is stored separately and repeated records are skipped. |

## Windows ↔ Ubuntu native transfer

Keeps native records; see [Ubuntu dual boot](../guide/ubuntu-dual-boot.md) (Chinese). These all support `--dry-run` / `--preview-token` / `--json`.

| Command | Purpose |
|---|---|
| `windows-users` | Detect user directories on mounted Windows partitions |
| `windows-use <path>` / `--clear` | Save / clear the Windows user directory choice |
| `import-windows <source> <id> --cwd <Ubuntu project dir>` | Import a Windows session into the matching Ubuntu tool |
| `export-windows <source> <id> --cwd <D:\project> --project-path <mount path>` | Write an Ubuntu session into the matching tool on a mounted Windows partition |
| `ubuntu-use <path>` / `--clear` | Save / clear the Ubuntu user-directory backup Windows can reach |
| `import-ubuntu <source> <id> --cwd <D:\project>` | Windows imports a native session from the Ubuntu backup |

Many read commands also accept `--windows-user` / `--ubuntu-user` to pick a user directory for one run without saving it.

## Portable storage

See [Portable storage](../guide/portable-storage.md) (Chinese).

| Command | Purpose |
|---|---|
| `store-sessions <source> [id …] [--all] [--storage dir]` | Save sessions as independent packages, sorted by tool |
| `stored-sessions [--agent name] [--storage dir]` | List stored session packages |
| `restore-session <package> --cwd <dir> [--dry-run]` | Verify and restore a package onto this device |
| `skills <source> [--skills-dir dir]` | List SKILL.md directories |
| `store-skills <source> [path …] [--all] [--skills-dir dir]` | Save complete Skill directories |
| `stored-skills [--agent name]` | List stored Skill packages |
| `restore-skill <package> [--agent …] [--skills-dir dir] [--name new]` | Verify and restore; an existing directory of the same name is never overwritten |

Stored packages are **not encrypted**; keep them as safe as you need.

## Search and Skill drafts

See [Search and Skills](../guide/search-and-skills.md) (Chinese).

| Command | Purpose |
|---|---|
| `index [--source source] [--include-thinking] [--no-packages]` | Update the offline full-text index; reasoning is not indexed by default |
| `search [query] [--source …] [--project …] [--tool …] [--after date] [--before date] [--limit N]` | Search across sources; Chinese short terms work |
| `indexed-session <key>` | Open a session cached in the index without reading the old device's paths |
| `extract-skills` | Extract reviewable Skill drafts from indexed sessions (no model calls) |
| `export-draft <Markdown> --directory <dir> --confirm` | Export a reviewed draft; never overwrites, never installs |

## Server and plugins

| Command | Purpose |
|---|---|
| `serve [--host …] [--port N] [--no-browser]` | Start the web interface; default port 8745, the next 5 are tried if busy |
| `plugins [list\|enable\|disable\|check] [name] [path]` | Manage trusted community read plugins; code is never discovered or run automatically, see [writing a plugin](../dev/writing-a-plugin.md) (Chinese) |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | An error (message on stderr); `diff` found differences; a `batch` entry failed; a storage command failed. Set `RELAY_DEBUG=1` for the full traceback |
| 2 | `scan` found suspected secrets (0 when none), handy as a gate in scripts |
| 130 | Cancelled with Ctrl+C |

### `gemini-session` exports a Gemini CLI session file

```sh
relay gemini-session codex <id> -o session-agentrelay.json
gemini --session-file session-agentrelay.json
```
