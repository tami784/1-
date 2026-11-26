"""skill-care のテスト。実行: python3 -m unittest discover -s plugins/skill-care/tests -v"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "skill-care"
SCRIPTS = SKILL / "scripts"
FAKE_SECRET = "sk-" + "ant-" + "Q" * 32  # 実在しないダミー（リポジトリに秘密っぽい文字列を置かない）


def write(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.proj = Path(self.tmp.name) / "proj"
        self.data = Path(self.tmp.name) / "data"
        self.home.mkdir()
        self.proj.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), SKILL_CARE_DIR=str(self.data), PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("CLAUDE_PROJECT_DIR", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_py(self, script, *args, stdin=None):
        r = subprocess.run([sys.executable, str(SCRIPTS / script)] + list(args), input=stdin, env=self.env,
                           cwd=str(self.proj), capture_output=True, text=True, timeout=60)
        return r

    def audit_json(self, *args):
        r = self.run_py("audit.py", "--project", str(self.proj), "--json", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout), r.stdout

    @staticmethod
    def ids(result, target=None):
        return {f["id"] for f in result["findings"] if target is None or f["target"] == target}


class TestSkills(Base):
    def test_bad_skill_findings(self):
        d = self.proj / ".claude" / "skills" / "bad-skill"
        write(d / "SKILL.md", """
            ---
            name: Bad_Skill
            description: Use this: test
            argument-hint: "[x]"
            ---
            # Bad
            See [details](references/missing.md).
            Today: !`date`
            model = "claude-3-5-sonnet-20241022"
            path /Users/taro/work/file.txt
            thinking budget_tokens 2048
            key %s
            """ % FAKE_SECRET)
        r, raw = self.audit_json("--no-mcp")
        got = self.ids(r, "Bad_Skill")
        for want in ["S-NAME", "S-FM-YAML", "S-FM-PORTABLE", "S-LINK-BROKEN", "S-INJECT-FAIL", "MODEL-RETIRED",
                     "PATH-HARDCODED", "API-BUDGET-TOKENS", "SEC-SECRET", "S-DESC-SHORT"]:
            self.assertIn(want, got, want)
        self.assertNotIn(FAKE_SECRET, raw, "秘密情報が出力に出てはいけない")

    def test_good_skill_is_clean(self):
        d = self.proj / ".claude" / "skills" / "inspection-sheet"
        write(d / "SKILL.md", """
            ---
            name: inspection-sheet
            description: 住宅の定期点検チェックシートを作る。「点検シートを作って」「1年目点検の項目を出して」と頼まれたときに使う。部位ごとの点検項目と判定欄を持つ表を作成する。
            ---
            # 点検シート
            詳しい項目は [references/items.md](references/items.md) を、項目を選ぶときに読む。
            """)
        write(d / "references" / "items.md", "# 項目\n- 外壁\n")
        r, _ = self.audit_json("--no-mcp")
        bad = [f for f in r["findings"] if f["target"] == "inspection-sheet" and f["severity"] in ("error", "warn")]
        self.assertEqual(bad, [])

    def test_overlap(self):
        desc = "見積書のPDFを読み取り、金額と品目を表にまとめる。見積を整理してと頼まれたときに使う。"
        for n in ("estimate-a", "estimate-b"):
            write(self.proj / ".claude" / "skills" / n / "SKILL.md", "---\nname: %s\ndescription: %s\n---\n本文\n" % (n, desc))
        r, _ = self.audit_json("--no-mcp")
        self.assertIn("S-OVERLAP", self.ids(r))

    def test_dogfood_skill_care_itself(self):
        r, _ = self.audit_json("--no-mcp", str(SKILL))
        bad = [f for f in r["findings"] if f["target"] == "skill-care" and f["severity"] in ("error", "warn")]
        self.assertEqual(bad, [], json.dumps(bad, ensure_ascii=False, indent=1))

    def test_claude_md_long(self):
        write(self.proj / "CLAUDE.md", "\n".join("- rule %d" % i for i in range(250)))
        r, _ = self.audit_json("--no-mcp")
        self.assertIn("C-CLAUDEMD-LONG", self.ids(r))


class TestMcp(Base):
    def test_mcp_checks_and_no_secret_leak(self):
        write(self.proj / ".mcp.json", json.dumps({"mcpServers": {
            "old": {"type": "sse", "url": "https://example.com/sse"},
            "gh": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
                   "env": {"GITHUB_TOKEN": FAKE_SECRET}},
            "ghost": {"command": "definitely-not-installed-cmd"},
            "ok": {"type": "http", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ${API_KEY:-x}"}},
        }}))
        r, raw = self.audit_json()
        got = {(f["id"], f["target"]) for f in r["findings"]}
        self.assertIn(("M-SSE", "MCP:old"), got)
        self.assertIn(("M-SECRET-INLINE", "MCP:gh"), got)
        self.assertIn(("M-UNPINNED", "MCP:gh"), got)
        self.assertIn(("M-CMD-MISSING", "MCP:ghost"), got)
        self.assertFalse(any(t == "MCP:ok" for _, t in got))
        self.assertNotIn(FAKE_SECRET, raw)

    def test_tool_search_off_setting(self):
        write(self.proj / ".claude" / "settings.json", json.dumps({"env": {"ENABLE_TOOL_SEARCH": "false"}}))
        r, _ = self.audit_json("--no-mcp")
        self.assertIn("CC-TOOL-SEARCH-OFF", self.ids(r))


class TestErrorsAndHooks(Base):
    def fail_event(self, cmd="foo --bar", err="bash: foo: command not found", **kw):
        ev = {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "tool_input": {"command": cmd},
              "error": err, "cwd": str(self.proj), "session_id": "abcdef123456"}
        ev.update(kw)
        return json.dumps(ev)

    def test_errlog_records_redacts_and_skips_interrupt(self):
        for _ in range(3):
            self.assertEqual(self.run_py("errlog.py", stdin=self.fail_event(cmd="curl -H 'token: %s'" % FAKE_SECRET)).returncode, 0)
        self.run_py("errlog.py", stdin=self.fail_event(is_interrupt=True))
        self.run_py("errlog.py", stdin="not json")
        log = (self.data / "errors.jsonl").read_text(encoding="utf-8")
        self.assertEqual(len(log.strip().splitlines()), 3)
        self.assertNotIn(FAKE_SECRET, log)

    def test_recurring_error_hint_and_ack(self):
        for i in range(3):
            self.run_py("errlog.py", stdin=self.fail_event(err="bash: line %d: foo: command not found" % i))
        r, _ = self.audit_json("--errors-only")
        rec = [f for f in r["findings"] if f["id"] == "E-RECUR"]
        self.assertEqual(len(rec), 1)
        self.assertIn("コマンド", rec[0]["fix"])
        sig = r["errors"][0]["sig_id"]
        self.assertEqual(self.run_py("audit.py", "--ack", sig).returncode, 0)
        r2, _ = self.audit_json("--errors-only")
        self.assertFalse([f for f in r2["findings"] if f["id"] == "E-RECUR"])

    def test_nudge_once_per_day(self):
        self.data.mkdir(parents=True)
        (self.data / "state.json").write_text(json.dumps({"last_audit": "2026-01-01T00:00:00+00:00"}))
        out1 = self.run_py("nudge.py").stdout
        out2 = self.run_py("nudge.py").stdout
        self.assertIn("[skill-care]", out1)
        self.assertEqual(out2.strip(), "")

    def test_nudge_silent_when_fresh(self):
        self.assertEqual(self.run_py("audit.py", "--project", str(self.proj), "--record", "--no-mcp").returncode, 0)
        self.assertEqual(self.run_py("nudge.py").stdout.strip(), "")


class TestTools(Base):
    def test_check_rules(self):
        r = self.run_py("audit.py", "--check-rules")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_backup_restore(self):
        f = write(self.proj / "x" / "SKILL.md", "before\n")
        b = self.run_py("audit.py", "--backup", str(f)).stdout.strip()
        f.write_text("after\n", encoding="utf-8")
        self.assertEqual(self.run_py("audit.py", "--restore", b).returncode, 0)
        self.assertEqual(f.read_text(encoding="utf-8"), "before\n")

    def test_hooks_json_points_to_existing_scripts(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        for ev in hooks["hooks"].values():
            for m in ev:
                for h in m["hooks"]:
                    rel = h["command"].split("${CLAUDE_PLUGIN_ROOT}/")[1].rstrip('"')
                    self.assertTrue((ROOT / rel).is_file(), rel)


if __name__ == "__main__":
    unittest.main()
