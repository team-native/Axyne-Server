---
name: debug
description: Enable debug logging for this session and help diagnose issues
disable-model-invocation: true
---

# Debug Skill

Help the user debug an issue they're encountering in this current Solis CLI session.

## Debug Logging Just Enabled

Debug logging was OFF for this session until now. Nothing prior to this /debug invocation was captured.

Tell the user that debug logging is now active at `~/.solis/debug/{{SESSION_ID}}.txt`, ask them to reproduce the issue, then re-read the log. If they can't reproduce, they can also restart with `solis --debug` to capture logs from startup.

## Session Debug Log

The debug log for the current session is at: `~/.solis/debug/{{SESSION_ID}}.txt`

No log file exists yet.

For additional context, grep for [ERROR] and [WARN] lines across the full file.

## Daemon

No daemon lock or status file found — the background daemon does not appear to be running. If the issue involves background sessions or `solis agents`, the daemon log (if any) is at `~/.solis/daemon.log`.

## Issue Description

The user did not describe a specific issue. Read the debug log and summarize any errors, warnings, or notable issues.

## Settings

Remember that settings are in:
* user - ~/.solis/settings.json
* project - /private/tmp/skillcap/.solis/settings.json
* local - /private/tmp/skillcap/.solis/settings.local.json

## Instructions

1. Review the user's issue description
2. The last 20 lines show the debug file format. Look for [ERROR] and [WARN] entries, stack traces, and failure patterns across the file
3. Consider launching the solis-code-guide subagent to understand the relevant Solis CLI features
4. Explain what you found in plain language
5. Suggest concrete fixes or next steps
