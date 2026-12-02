#!/usr/bin/env python3
"""SessionStart フック: 点検が必要なときだけ1行のヒントを Claude に渡す（1日1回まで）。

条件: 前回点検から7日以上 / 前回点検後に同じ失敗が3回以上 / 点検ルールが45日以上前。
何もなければ何も出力しない（コンテキストを使わない）。
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit  # noqa: E402


def main():
    now = dt.datetime.now(dt.timezone.utc)
    st = audit.load_json(audit.STATE_FILE, {}) or {}
    today = now.date().isoformat()
    if st.get("last_nudge") == today:
        return
    st.setdefault("first_seen", now.replace(microsecond=0).isoformat())
    reasons = []
    base = audit.parse_iso(st.get("last_audit") or st["first_seen"])
    days = (now - base).days if base else 0
    if days >= 7:
        reasons.append("前回のスキル点検から%d日" % days if st.get("last_audit") else "スキル点検をまだ一度もしていない")
    rules = audit.load_rules()
    rec = [g for g in audit.analyze_errors(st, rules, since=audit.parse_iso(st.get("last_audit") or "")) if g["count"] >= 3]
    if rec:
        top = rec[0]
        reasons.append("繰り返しの失敗%d種（例: %s ×%d）" % (len(rec), top["tool"], top["count"]))
    ca = audit.parse_iso((rules.get("checked_at") or "") + "T00:00:00+00:00") if rules.get("checked_at") else None
    if ca and (now - ca).days >= 45:
        reasons.append("点検ルールが%d日前のまま（refresh 推奨）" % (now - ca).days)
    if reasons:
        print("[skill-care] " + "、".join(reasons) + "。ユーザーの依頼を優先し、区切りの良いところで一言だけ skill-care スキルでの点検を提案してよい（作業を中断させない）。")
        st["last_nudge"] = today
    audit.save_json(audit.STATE_FILE, st)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
