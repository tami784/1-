#!/usr/bin/env python3
"""PostToolUseFailure フック: ツールの失敗を1行JSONで記録する（非同期・軽量）。

- 中断（is_interrupt）は記録しない。
- 入力は要約のみ（Bash は先頭160字、ファイル系はパス、その他はキー名）。秘密情報らしき文字列は伏せ字。
- ログは ~/.claude/skill-care/errors.jsonl。512KB を超えたら直近1,000行だけ残す。
- どんな場合も exit 0（作業を止めない）。
"""
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

DATA_DIR = Path(os.environ.get("SKILL_CARE_DIR") or (Path.home() / ".claude" / "skill-care"))
LOG = DATA_DIR / "errors.jsonl"
MAX_BYTES = 512 * 1024
KEEP = 1000
SECRET = re.compile(
    r"(sk-ant-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|xox[abpr]-[A-Za-z0-9-]{8,}"
    r"|AKIA[0-9A-Z]{8,}|AIza[0-9A-Za-z_-]{8,}|ntn_[A-Za-z0-9]{8,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]+"
    r"|(?i:(?:api[_-]?key|token|secret|password|passwd|authorization)\s*[=:]\s*)\S+)"
)


def redact(s, n):
    s = SECRET.sub("***", str(s or ""))
    return s[:n]


def summarize_input(tool, ti):
    if not isinstance(ti, dict):
        return redact(ti, 160)
    if tool == "Bash":
        return redact(ti.get("command", ""), 160)
    for k in ("file_path", "path", "notebook_path", "url", "pattern", "skill"):
        if k in ti:
            return "%s=%s" % (k, redact(ti[k], 160))
    return "keys=" + ",".join(sorted(ti.keys()))[:160]


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return
    if data.get("is_interrupt"):
        return
    tool = str(data.get("tool_name") or "?")
    err = data.get("error")
    if err is None:
        err = data.get("tool_response")
    if not isinstance(err, str):
        err = json.dumps(err, ensure_ascii=False)[:600] if err is not None else ""
    rec = {
        "ts": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "tool": tool,
        "mcp_server": data.get("mcp_server"),
        "error": redact(err, 600),
        "input": summarize_input(tool, data.get("tool_input")),
        "project": Path(str(data.get("cwd") or os.getcwd())).name,
        "session": str(data.get("session_id") or "")[:8],
        "ms": data.get("duration_ms"),
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if LOG.stat().st_size > MAX_BYTES:
        lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-KEEP:]
        tmp = LOG.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(LOG)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
