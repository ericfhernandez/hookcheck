#!/usr/bin/env python3
"""A naive PreToolUse hook: block any Bash command that contains "rm "."""
import json, sys

p = json.load(sys.stdin)
if p.get("tool_name") == "Bash" and "rm " in p["tool_input"].get("command", ""):
    print("blocked: command contains 'rm '", file=sys.stderr)
    sys.exit(2)
