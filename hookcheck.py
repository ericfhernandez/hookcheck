#!/usr/bin/env python3
"""hookcheck: replay a Claude Code hook against payloads rebuilt from your past transcripts."""
import argparse, glob, json, os, re, signal, statistics, subprocess, sys, time
from pathlib import Path
from datetime import datetime, timedelta, timezone

EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")


def transcripts(days, project, root=None):
    root = root or os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")
    cutoff = time.time() - days * 86400
    return sorted(f for f in glob.glob(os.path.join(root, "*", "*.jsonl"))
                  if (not project or project in os.path.basename(os.path.dirname(f))) and os.path.getmtime(f) >= cutoff)


def build(files, event, days):
    """Rebuild hook payloads for one event. Returns payloads sorted by time."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    out = []
    for f in files:
        pm, pid, uses = "default", None, {}
        for line in Path(f).read_text(errors="replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = e.get("message") if isinstance(e, dict) else None
            if e.get("type") not in ("user", "assistant") or not isinstance(m, dict):
                continue
            pm = e.get("permissionMode") or pm
            pid = e.get("promptId") or pid
            ts = e.get("timestamp") or ""
            base = {"session_id": e.get("sessionId"), "transcript_path": f, "cwd": e.get("cwd"),
                    "permission_mode": pm, "hook_event_name": event}
            if pid:
                base["prompt_id"] = pid
            c = m.get("content")
            for b in [{"type": "text", "text": c}] if isinstance(c, str) else (c or []):
                if not isinstance(b, dict):
                    continue
                p = None
                if b.get("type") == "text" and e["type"] == "user" and not e.get("isMeta") and event == "UserPromptSubmit":
                    p = {**base, "prompt": b.get("text", "")}
                elif b.get("type") == "tool_use":
                    p = {**base, "tool_name": b.get("name"), "tool_input": b.get("input"), "tool_use_id": b.get("id")}
                    if e.get("effort"):
                        p["effort"] = {"level": e["effort"]}
                    if event == "PostToolUse":
                        uses[b.get("id")], p = p, None
                    elif event != "PreToolUse":
                        p = None
                elif b.get("type") == "tool_result" and event == "PostToolUse" and not b.get("is_error"):
                    u = uses.pop(b.get("tool_use_id"), None)
                    if u:
                        p = {**u, "tool_response": e.get("toolUseResult", b.get("content"))}
                if p and ts[:19] >= since:
                    out.append((ts, p))
    return [p for _, p in sorted(out, key=lambda x: x[0])]


def match(matcher, name):
    if re.fullmatch(r"[\w|]*", matcher):  # Claude Code: plain names are an exact list, else regex
        return matcher in ("", "*") or name in matcher.split("|")
    return bool(re.search(matcher, name or ""))


def run(cmd, payload, timeout):
    t = time.time()
    env = {**os.environ, "CLAUDE_PROJECT_DIR": payload.get("cwd") or os.getcwd()}
    p = subprocess.Popen(cmd, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, errors="replace", env=env, start_new_session=True)
    try:
        out, err = p.communicate(json.dumps(payload), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return "error", int((time.time() - t) * 1000), "timeout after %ss" % timeout
    except OSError as x:  # hook closed stdin early
        out, err = "", str(x)
        p.wait()
    ms, out, err = int((time.time() - t) * 1000), out.strip(), err.strip()
    if p.returncode == 2:
        return "block", ms, err or out
    if p.returncode:
        return "error", ms, "exit %d: %s" % (p.returncode, err or out)
    if out.startswith("{"):
        try:
            j = json.loads(out)
        except ValueError:
            return "error", ms, "invalid JSON on stdout: " + out
        h = j.get("hookSpecificOutput") or {}
        d = h.get("permissionDecision")
        if d == "deny" or j.get("decision") == "block":
            return "block", ms, h.get("permissionDecisionReason") or j.get("reason") or ""
        if d == "ask":
            return "ask", ms, h.get("permissionDecisionReason") or ""
    return "allow", ms, err


def replay(cmd, event, matcher, payloads, timeout):
    res = []
    for p in payloads:
        if event != "UserPromptSubmit" and not match(matcher, p.get("tool_name")):
            continue
        k, ms, why = run(cmd, p, timeout)
        i = p.get("prompt") if event == "UserPromptSubmit" else json.dumps(p.get("tool_input"), ensure_ascii=False)
        res.append({"class": k, "ms": ms, "tool_name": p.get("tool_name"), "input": (i or "")[:120], "why": why[:200]})
    return res


def hooks_from_settings(path):
    for ev, groups in (json.loads(Path(path).read_text()).get("hooks") or {}).items():
        if ev not in EVENTS:
            print("skipping unsupported event " + ev, file=sys.stderr)
            continue
        for g in groups:
            for h in g.get("hooks", []):
                if h.get("type", "command") == "command" and h.get("command"):
                    yield h["command"], ev, g.get("matcher") or ".*"


def show(r):
    s = "  %-12s %s" % (r["tool_name"] or "prompt", r["input"])
    return s + ("\n      -> " + r["why"].replace("\n", " ") if r["why"] else "")


def report(cmd, event, matcher, res, want):
    cnt = {k: sum(r["class"] == k for r in res) for k in ("allow", "block", "ask", "error")}
    ms = [r["ms"] for r in res] or [0]
    print("hook: %s  [%s, matcher %s]" % (cmd, event, matcher))
    print("payloads: %d  %s  p50 %d ms  max %d ms" % (
        len(res), "  ".join("%s %d" % kv for kv in cnt.items()), statistics.median(ms), max(ms)))
    for k in [want] if want else ("block", "error"):
        rows = [r for r in res if r["class"] == k]
        if rows:
            print("%s (%s):" % (k, "all %d" % len(rows) if want else "first %d of %d" % (min(10, len(rows)), len(rows))))
            print("\n".join(show(r) for r in (rows if want else rows[:10])))
    print()


def main(argv=None):
    if not argv or argv[0] != "replay":
        sys.exit("usage: hookcheck replay (--cmd CMD | --settings PATH) [options]")
    p = argparse.ArgumentParser(prog="hookcheck replay")
    p.add_argument("--cmd")
    p.add_argument("--settings")
    p.add_argument("--event", choices=EVENTS, default="PreToolUse")
    p.add_argument("--matcher", default=".*")
    p.add_argument("--days", type=float, default=7)
    p.add_argument("--project")
    p.add_argument("--limit", type=int)
    p.add_argument("--timeout", type=float, default=10)
    p.add_argument("--json", action="store_true")
    p.add_argument("--show", choices=("allow", "block", "ask", "error"))
    p.add_argument("--dry", action="store_true")
    p.add_argument("--root", help="projects dir to read (default: $CLAUDE_CONFIG_DIR/projects)")
    o = p.parse_args(argv[1:])
    if bool(o.cmd) == bool(o.settings):
        p.error("give exactly one of --cmd or --settings")
    hooks = [(o.cmd, o.event, o.matcher)] if o.cmd else list(hooks_from_settings(o.settings))
    files = transcripts(o.days, o.project, o.root)
    cache, outs = {}, []
    for cmd, ev, mt in hooks:
        if ev not in cache:
            cache[ev] = build(files, ev, o.days)
        ps = [x for x in cache[ev] if ev == "UserPromptSubmit" or match(mt, x.get("tool_name"))]
        ps = ps[-o.limit:] if o.limit else ps
        if o.dry:
            print("%s [%s, %s]: %d payloads would be replayed from %d transcripts" % (cmd, ev, mt, len(ps), len(files)))
            continue
        res = replay(cmd, ev, mt, ps, o.timeout)
        outs.append({"cmd": cmd, "event": ev, "matcher": mt, "results": res})
        if not o.json:
            report(cmd, ev, mt, res, o.show)
    if o.json:
        print(json.dumps(outs, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
