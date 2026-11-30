from pathlib import Path
import json, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import hookcheck as hc

PY = sys.executable


def stamp(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.root = os.path.join(self.d.name, "projects")
        os.makedirs(os.path.join(self.root, "-home-dev-app"))
        self.n = 0

    def transcript(self, days_ago=0):
        def e(**k):
            return {"sessionId": "s1", "cwd": "/home/dev/app", **k}
        rows = [
            e(type="user", timestamp=stamp(days_ago), promptId="p1", permissionMode="plan",
              message={"role": "user", "content": "clean up"}),
            e(type="assistant", timestamp=stamp(days_ago), effort="high", message={"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git rm a.txt"}}]}),
            e(type="user", timestamp=stamp(days_ago), toolUseResult={"stdout": "rm a.txt"}, message={
                "role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "rm a.txt"}]}),
            e(type="assistant", timestamp=stamp(days_ago), message={"role": "assistant", "content": [
                {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "/x"}}]}),
            "not json",
        ]
        self.n += 1
        with open(os.path.join(self.root, "-home-dev-app", "s%d.jsonl" % self.n), "w") as f:
            f.write("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))

    def hook(self, body):
        self.n += 1
        p = os.path.join(self.d.name, "h%d.py" % self.n)
        Path(p).write_text("import sys, json, time\njson.load(sys.stdin)\n" + body)
        return "%s %s" % (PY, p)

    def classify(self, body, timeout=10):
        self.transcript()
        ps = hc.build(hc.transcripts(7, None, self.root), "PreToolUse", 7)
        return [r["class"] for r in hc.replay(self.hook(body), "PreToolUse", ".*", ps, timeout)]


class Classify(Base):
    def test_allow(self):
        self.assertEqual(self.classify("pass"), ["allow", "allow"])

    def test_exit2_blocks(self):
        self.assertEqual(self.classify("sys.exit(2)"), ["block", "block"])

    def test_json_deny_blocks(self):
        body = 'print(json.dumps({"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "no"}}))'
        self.assertEqual(self.classify(body), ["block", "block"])

    def test_json_allow_is_allow(self):
        body = 'print(json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}}))'
        self.assertEqual(self.classify(body), ["allow", "allow"])

    def test_top_level_decision_block(self):
        self.assertEqual(self.classify('print(json.dumps({"decision": "block", "reason": "r"}))'), ["block", "block"])

    def test_ask(self):
        body = 'print(json.dumps({"hookSpecificOutput": {"permissionDecision": "ask"}}))'
        self.assertEqual(self.classify(body), ["ask", "ask"])

    def test_crash_is_error(self):
        self.assertEqual(self.classify("sys.exit(1)"), ["error", "error"])

    def test_bad_json_is_error(self):
        self.assertEqual(self.classify('print("{oops")'), ["error", "error"])

    def test_timeout_is_error(self):
        res = self.classify("time.sleep(5)", timeout=0.5)
        self.assertEqual(res, ["error", "error"])


class Build(Base):
    def test_pre_payload_keys(self):
        self.transcript()
        p = hc.build(hc.transcripts(7, None, self.root), "PreToolUse", 7)[0]
        self.assertEqual(sorted(p), sorted(["session_id", "transcript_path", "cwd", "permission_mode", "hook_event_name",
                                            "prompt_id", "effort", "tool_name", "tool_input", "tool_use_id"]))
        self.assertEqual((p["permission_mode"], p["effort"]), ("plan", {"level": "high"}))

    def test_post_pairs_result_and_skips_unpaired(self):
        self.transcript()
        ps = hc.build(hc.transcripts(7, None, self.root), "PostToolUse", 7)
        self.assertEqual([(p["tool_use_id"], p["tool_response"]) for p in ps], [("t1", {"stdout": "rm a.txt"})])

    def test_prompt(self):
        self.transcript()
        ps = hc.build(hc.transcripts(7, None, self.root), "UserPromptSubmit", 7)
        self.assertEqual([p["prompt"] for p in ps], ["clean up"])

    def test_days_filter(self):
        self.transcript(days_ago=10)
        self.assertEqual(hc.build(hc.transcripts(30, None, self.root), "PreToolUse", 7), [])
        self.assertEqual(len(hc.build(hc.transcripts(30, None, self.root), "PreToolUse", 30)), 2)

    def test_project_filter(self):
        self.transcript()
        self.assertEqual(hc.transcripts(7, "nomatch", self.root), [])


class Matcher(Base):
    def test_matcher(self):
        self.assertTrue(hc.match("Bash", "Bash"))
        self.assertFalse(hc.match("Bash", "NotebookBash"))
        self.assertTrue(hc.match("Edit|Write", "Write"))
        self.assertTrue(hc.match("mcp__.*", "mcp__x__y"))
        self.assertTrue(hc.match(".*", "Read"))

    def test_replay_filters_by_matcher(self):
        self.transcript()
        ps = hc.build(hc.transcripts(7, None, self.root), "PreToolUse", 7)
        self.assertEqual(len(hc.replay(self.hook("pass"), "PreToolUse", "Bash", ps, 10)), 1)

    def test_settings(self):
        p = os.path.join(self.d.name, "settings.json")
        Path(p).write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "a"},
                                                                          {"type": "prompt", "prompt": "x"}]}],
                             "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "b"}]}],
                             "Stop": [{"hooks": [{"type": "command", "command": "c"}]}]}}))
        self.assertEqual(list(hc.hooks_from_settings(p)), [("a", "PreToolUse", "Bash"), ("b", "UserPromptSubmit", ".*")])


if __name__ == "__main__":
    unittest.main()
