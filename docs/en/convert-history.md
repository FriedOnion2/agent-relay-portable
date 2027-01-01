# Convert conversation history

[Chinese original](../guide/convert-history.md) · [CLI reference](cli.md) · [Migrate one session](migrate-a-session.md)

Conversion creates a new file. It leaves the source and client profiles untouched. To create a session directly in another project, use **Migrate sessions**. For a move that needs original files, use **Move between devices**.

## Try it in a minute

1. Open **Convert files** and drop in [two synthetic conversations](../samples/conversations.json), or click **Choose a conversation file**. The sample is at `docs/samples/conversations.json` in the source tree. Unzip vendor exports first.
2. Select conversation 2, *Atlas · Release checklist*, and **AgentRelay JSON**. The preview should show two messages, one tool call and one result. One thinking block is omitted by default.
3. Choose **OpenCode 2**. The preview now lists the tool records and thinking as omitted. Only redacted user and assistant text remains.
4. Click **Download file**. Use **Clear** before starting over. For a local session, open **Migrate sessions**, pick a session and select **Convert files** in the session toolbar.

![Conversation selection and export preview](../images/convert-history-en.jpg)

The local service checks each preview and download. The preview returns summaries such as titles, recognized formats and counts. It leaves out message excerpts. If the source changes after preview, refresh the preview. Clearing the form leaves the original and previous downloads alone.

## From the command line

Run these examples in the repository root. After installation, `relay` can replace `python app/cli.py`. Numbering starts at 1. Omit `--number` for all conversations. `--preview` prints a JSON report. Use a **new path** for `-o` when writing a file.

```sh
python app/cli.py --lang en convert-file docs/samples/conversations.json --preview
python app/cli.py --lang en convert-file docs/samples/conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python app/cli.py --lang en convert-file docs/samples/conversations.json --to messages-jsonl --redact-secrets -o messages.jsonl
python app/cli.py --lang en convert-file messages.jsonl --number 2 --to agentrelay-json -o selected.json
```

Use `--from` to constrain detection. The default is `auto`. Choose `jsonl` to require line-oriented input. Use UTF-8 with or without a BOM. Convert one file at a time. Input and rendered output are each limited to 32 MiB, with up to 4,096 conversations, 100,000 messages and 64 levels of nesting. If the output is too large, select one conversation or fewer content types. Split oversized input at conversation boundaries first.

For local history, run `python app/cli.py --lang en list grok` to find a full ID. Then run `python app/cli.py --lang en convert-session grok SESSION_ID --to markdown --redact-secrets -o review.md`. You can substitute another [source key](cli.md) and its ID. The native reader's limits apply to the input. Output is limited to 32 MiB. This command also accepts `--preview` and all seven targets below.

## Inputs

| `--from` | Recognized shape | Interpretation |
|---|---|---|
| `chatgpt` | `mapping` and `current_node` | Visible user and assistant messages on the current parent chain. Without a cursor, only an unambiguous complete chain is accepted |
| `claude` | Web export with `chat_messages` | Messages, supported content blocks and timestamps. Use the session browser for local Claude Code logs |
| `grok` | `responses` and optional `conversation` | Follow the active leaf in linked records. Preserve file order in flat exports. Use the Grok Build source for local logs |
| `opencode` | `info` and `messages` with legacy `parts` or newer messages | Skip reverted suffixes, synthetic and hidden blocks. Commands and results remain historical records |
| `gemini` | Gemini CLI session JSON or JSONL | Apply recognized patches and rewinds. Each log must represent one session |
| `agentrelay` | `turns[].blocks` | Known roles, times and block fields. For native ZIP files, use the restore workflow |
| `messages` | A `messages` array, `role/content` rows or an array of rows | Text and known typed blocks, including tools, results and optional thinking |

Vendor exports change. Ambiguous active branches, cycles, invalid roles and unreadable structures can stop conversion. Recognized hidden messages are filtered during parsing. Omission counts cover recognized blocks and cannot account for every field a provider may store. Conversations with no exportable content are skipped and reported. If all are empty, conversion stops.

## Choose an output

| `--to` | Use | Structure and trade-offs |
|---|---|---|
| `markdown` (default) | Reading and review | Sections by speaker with fenced tool arguments and results |
| `txt` | Pasting a handoff | Tool records become plain text and lose their structure |
| `messages-json` | Scripts | Plain text as strings, rich messages as typed content blocks |
| `messages-jsonl` | Line-by-line processing | One message per line. Multiple chats use `conversation_index` and may have `conversation_title` on each group's first row |
| `agentrelay-json` | Future conversions | `format` is `agentrelay-conversation-v1`. Retains supported roles, times, blocks and tool links |
| `gemini-session` | Gemini CLI | One chat, redacted user and assistant text, fresh IDs |
| `opencode-session` | OpenCode 2 | One chat, redacted user and assistant text, fresh IDs |

Messages JSON and AgentRelay JSON use one object for a single conversation and `{"conversations":[…]}` for multiple conversations. Groups in JSONL start at 1, increment consecutively and cannot interleave. Messages formats are for file exchange. Check the role and tool schemas before passing them to a provider API. Markdown and TXT are output-only.

### Open a file in Gemini CLI or OpenCode 2

Generate a target file first. Run the relevant client command from the target project, passing an absolute file path if necessary. The last two commands load or import a session in the client.

```sh
python app/cli.py --lang en convert-file docs/samples/conversations.json --number 2 --to gemini-session -o session-agentrelay.json
python app/cli.py --lang en convert-file docs/samples/conversations.json --number 2 --to opencode-session -o session.json
gemini --session-file session-agentrelay.json
opencode session import session.json
```

Both files exclude the source project, system prompts, attachments, tools and thinking. Fresh IDs let copies coexist, so importing multiple exports of the same conversation can create duplicates. The destination manages accounts, models, permissions and the runtime.

## Before sharing

- Web conversion defaults to redaction. Add `--redact-secrets` for ordinary CLI conversions. Readable thinking requires `--include-thinking`. Both client session formats always redact text and exclude thinking.
- Native session IDs, working directory fields, source paths, raw metadata and attachment files are excluded. Message text, arguments and results may still contain paths, personal data and undetected secrets. Review the file before sharing.
- File conversion works without a login or the original client. Use a synthetic example to report problems. Keep private export archives out of public issues.
