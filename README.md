# hookcheck

[![test](https://github.com/divex2407-collab/hookcheck/actions/workflows/test.yml/badge.svg)](https://github.com/divex2407-collab/hookcheck/actions/workflows/test.yml)

Test a Claude Code hook against your real history before you turn it on.

A naive hook that blocks `rm ` also blocks `git rm`, `npm rm` and even `echo 'please inform me'`. You only find out after it fires on your work. hookcheck replays your past session transcripts through the hook first. Here is a naive "block rm" hook run against the demo session in this repo (23 Bash calls, all made up):

```
$ python3 hookcheck.py replay --cmd "python3 examples/block_rm_rf.py" --event PreToolUse --matcher Bash --days 3650 --root examples/demo-transcript
hook: python3 examples/block_rm_rf.py  [PreToolUse, matcher Bash]
payloads: 23  allow 15  block 8  ask 0  error 0  p50 28 ms  max 30 ms
block (first 8 of 8):
  Bash         {"command": "npm rm left-pad", "description": "run"}
      -> blocked: command contains 'rm '
  Bash         {"command": "rm -f /tmp/cache.db", "description": "run"}
      -> blocked: command contains 'rm '
  Bash         {"command": "git rm --cached .env", "description": "run"}
      -> blocked: command contains 'rm '
  Bash         {"command": "echo 'please inform me'", "description": "run"}
      -> blocked: command contains 'rm '
  Bash         {"command": "terraform plan", "description": "run"}
      -> blocked: command contains 'rm '
  ...
```

Eight blocks, two real removals (`rm -f /tmp/cache.db`, `rm -rf build`). The other six are false positives.

Quickstart (Python 3.8+, standard library only):

```
curl -O https://raw.githubusercontent.com/divex2407-collab/hookcheck/main/hookcheck.py
python3 hookcheck.py replay --cmd "python3 my_hook.py" --event PreToolUse --matcher Bash --days 7 --dry
python3 hookcheck.py replay --cmd "python3 my_hook.py" --event PreToolUse --matcher Bash --days 7
```

hookcheck rebuilds hook payloads from your transcripts (`~/.claude/projects/*/*.jsonl`, or `$CLAUDE_CONFIG_DIR/projects`) and pipes each one to your hook on stdin, the way Claude Code does. It counts how many calls your hook would have allowed, blocked, asked about or crashed on. Everything runs locally and hookcheck sends nothing anywhere.

## Warning: side effects

hookcheck runs your hook for real, once per replayed payload. A hook that writes logs, calls an API or edits files will do that for every payload (thousands on a busy history). Run `--dry` first to see the count. hookcheck itself never runs tools, only the hook.

## Options

```
python3 hookcheck.py replay --cmd "python3 my_hook.py" --event PreToolUse --matcher Bash --days 7 --dry
python3 hookcheck.py replay --cmd "python3 my_hook.py" --event PreToolUse --matcher Bash --days 7
python3 hookcheck.py replay --settings .claude/settings.json      # every command hook in the file, one summary each
```

Options: `--event PreToolUse|PostToolUse|UserPromptSubmit` (default PreToolUse), `--matcher REGEX` on tool_name (default `.*`; plain names and `A|B` match exactly, like Claude Code), `--days N` (7), `--project SUBSTR` (match the project folder name), `--limit N` (most recent N payloads), `--timeout SEC` (10), `--json` (full results), `--show allow|block|ask|error` (list every payload in one class), `--dry` (count only), `--root DIR` (read transcripts from DIR instead of the Claude projects folder).

Classes: `block` is exit code 2, or JSON on stdout with `hookSpecificOutput.permissionDecision` = `deny` or top-level `decision` = `block`. `ask` is `permissionDecision` = `ask`. `error` is any other non-zero exit, stdout starting with `{` that is not valid JSON, or a timeout. Everything else is `allow`.

## Demo files

`examples/block_rm_rf.py` is the naive hook. `examples/demo-transcript/` is a made-up session with 30 tool calls. `--days 3650` is there because the demo transcript is dated. Replay a whole settings file with `python3 hookcheck.py replay --settings .claude/settings.json`.

## How payloads are rebuilt

| Event | Source in the transcript |
| --- | --- |
| PreToolUse | each `tool_use` block of an assistant message: `tool_name`, `tool_input`, `tool_use_id` |
| PostToolUse | the same, paired with its `tool_result`; `tool_response` is the entry's `toolUseResult` (else the result content). Calls that errored are skipped |
| UserPromptSubmit | user messages with text: `prompt`. Meta messages are skipped |

Every payload also has `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `permission_mode` (the last mode recorded in the transcript, else `default`) and `prompt_id`. PreToolUse and PostToolUse carry `effort` when the transcript has it. I compared these keys with payloads captured from a live `claude -p` run: the only keys the transcript can't give are `scratchpad_dir` (all events) and `duration_ms` (PostToolUse). Other differences to expect:

- `tool_response` is stored by the transcript and may differ in detail from what Claude Code passed to the hook at the time.
- `transcript_path` points at the file being read, `cwd` is the recorded directory (it may no longer exist; the hook runs in your current directory with `CLAUDE_PROJECT_DIR` set to it).
- Subagent calls are replayed like any other call. Hooks whose matcher uses an `if` condition: the `if` is ignored, use `--matcher`.
- Only `type: command` hooks and the three events above are replayed.

## Tests

```
python3 -m unittest discover -s tests -v
```

## License

MIT
