#!/usr/bin/env python3
"""X の保存（ブックマーク）を取り込み、初心者向けの解説付きノートとして Obsidian に振り分ける。

流れ:
  1. x-bookmarks/inbox/ に置かれた書き出しファイル（JSON / CSV）を読む
  2. すでに取り込み済みのポストは飛ばす（ノートの tweet_id で判定）
  3. Gemini / Claude / Muse / その他 のどれ向けかを判定
  4. ANTHROPIC_API_KEY があれば Claude で「何ができるようになるか」を初心者向けに解説
     （キーが無ければ「解説: 未」のノートを作り、あとで Claude Code が解説を書き足す）
  5. Obsidian/X保存/<対象>/ にノートを書き、一覧ノート（判断待ち・Muse用まとめ）を作り直す
  6. 読み終えた書き出しファイルを x-bookmarks/processed/ へ移す

使い方:
  python3 x-bookmarks/import_bookmarks.py            # 取り込み
  python3 x-bookmarks/import_bookmarks.py --dry-run  # 何が起きるかだけ表示
  python3 x-bookmarks/import_bookmarks.py --reindex  # 一覧ノートだけ作り直す（判断を書き換えた後など）
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / "x-bookmarks" / "inbox"
PROCESSED = ROOT / "x-bookmarks" / "processed"
VAULT = Path(os.environ.get("VAULT_DIR", ROOT / "Obsidian"))
BASE = VAULT / "X保存"

TARGETS = ["Gemini", "Claude", "Muse", "その他"]
DECISIONS = ["未判断", "反映する", "見送り", "保留"]

# どの AI 向けの話かを見分けるキーワード（小文字で比較）
KEYWORDS = {
    "Gemini": [
        "gemini", "ジェミニ", "ジェミナイ", "notebooklm", "ai studio", "aistudio", "gems", "gem ",
        "nano banana", "nanobanana", "veo", "antigravity", "jules", "imagen", "google ai", "bard",
        "deep think",
    ],
    "Claude": [
        "claude", "クロード", "anthropic", "アンソロピック", "claude code", "claudecode", "sonnet",
        "opus", "haiku", "fable", "mcp", "artifact", "アーティファクト", "cowork",
        "claude.md", "subagent", "サブエージェント",
    ],
    "Muse": [
        "muse", "ミューズ", "meta ai", "metaai", "メタai", "meta superintelligence",
        "muse spark", "llama", "ray-ban", "レイバン", "meta glasses",
    ],
}

CONTINUES_RE = re.compile(r"返信|リプ|スレ|👇|↓|続き|コメント欄|詳しくは|作り方は|設定方法")

MODEL = os.environ.get("X_BOOKMARKS_MODEL", "claude-opus-5-5")


# ---------------------------------------------------------------- 読み込み

def _dig(obj, *paths):
    """入れ子の dict から最初に見つかった値を返す。path は 'a.b.c' 形式。"""
    for path in paths:
        cur = obj
        ok = True
        for key in path.split("."):
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                ok = False
                break
        if ok and cur not in (None, ""):
            return cur
    return ""


def normalize(raw: dict) -> dict | None:
    """いろいろな書き出しツールの形式を、共通の形にそろえる。"""
    if not isinstance(raw, dict):
        return None
    # X の内部形式（GraphQL）をそのまま書き出すツール向け
    if "tweet_results" in raw:
        raw = _dig(raw, "tweet_results.result") or raw
    if raw.get("__typename") == "TweetWithVisibilityResults":
        raw = raw.get("tweet") or raw

    url = str(_dig(raw, "url", "tweet_url", "tweetUrl", "link", "permalink"))
    tid = str(_dig(raw, "id", "tweet_id", "tweetId", "id_str", "rest_id", "legacy.id_str"))
    if not tid:
        m = re.search(r"/status(?:es)?/(\d+)", url)
        tid = m.group(1) if m else ""
    if not tid or not tid.isdigit():
        return None

    handle = str(_dig(
        raw, "author_handle", "screen_name", "username", "handle", "user.screen_name",
        "author.username", "author.screen_name", "user.username",
        "core.user_results.result.legacy.screen_name", "core.user_results.result.core.screen_name",
    )).lstrip("@")
    if not handle:
        m = re.search(r"(?:x|twitter)\.com/([^/]+)/status", url)
        handle = m.group(1) if m else ""
    name = str(_dig(
        raw, "author_name", "name", "user.name", "author.name", "display_name",
        "core.user_results.result.legacy.name", "core.user_results.result.core.name",
    ))
    text = str(_dig(
        raw, "note_tweet.note_tweet_results.result.text", "text", "full_text", "tweet_text",
        "content", "legacy.full_text", "body",
    ))
    created = str(_dig(raw, "created_at", "createdAt", "date", "timestamp", "legacy.created_at"))
    links = raw.get("links") or []
    if not links:
        for u in _dig(raw, "legacy.entities.urls", "entities.urls") or []:
            if isinstance(u, dict) and u.get("expanded_url"):
                links.append({"text": u.get("display_url", ""), "href": u["expanded_url"]})
    if not url:
        url = f"https://x.com/{handle or 'i'}/status/{tid}"

    return {
        "id": tid,
        "url": url,
        "author_handle": handle,
        "author_name": name,
        "created_at": created,
        "text": text.strip(),
        "links": links if isinstance(links, list) else [],
        "truncated": bool(raw.get("truncated")),
    }


def load_file(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            rows = data.get("items") or data.get("bookmarks") or data.get("tweets") or data.get("data") or []
        else:
            rows = data
    out = []
    for r in rows:
        n = normalize(r)
        if n:
            out.append(n)
    return out


# ---------------------------------------------------------------- 既存ノート

FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def read_frontmatter(path: Path) -> dict:
    m = FM_RE.match(path.read_text(encoding="utf-8"))
    if not m:
        return {}
    fm = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    return fm


def existing_notes() -> list[tuple[Path, dict]]:
    notes = []
    if BASE.exists():
        for p in BASE.rglob("*.md"):
            if p.name.startswith("_"):
                continue
            fm = read_frontmatter(p)
            if fm.get("tweet_id"):
                notes.append((p, fm))
    return notes


# ---------------------------------------------------------------- 振り分け

def classify_by_keywords(text: str) -> str:
    low = text.lower()
    scores = {t: sum(low.count(k) for k in kws) for t, kws in KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "その他"


# ---------------------------------------------------------------- Claude で解説

SYSTEM_PROMPT = """あなたは AI ツールにくわしい、やさしい先生です。
ユーザーは X（旧Twitter）で保存したポストを読み返して、自分の AI 環境に取り入れるかどうかを決めようとしています。
ユーザーが使っている AI は3つです:
- Gemini（Google の AI）
- Claude（Anthropic の AI。Claude Code なども含む）
- Muse（Meta の AI エージェント。Meta AI アプリ / Muse Spark）

ポストを読んで、次のことを日本語で答えてください。
- 専門用語は使うなら必ず一言で言いかえる。中学生でもわかる言葉で。
- ポストに書かれていないことは推測で断定しない。わからないことは「ポストからはわからない」と書く。
- 宣伝・誇張っぽい内容なら、そのことも正直に書く。
- target は、このポストの内容がどの AI で使う話かを選ぶ。複数に当てはまるなら一番中心のもの。AI と無関係なら「その他」。"""

SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": TARGETS},
        "title": {"type": "string", "description": "ノートのタイトル。30文字以内で内容がわかるもの"},
        "one_liner": {"type": "string", "description": "ひとことで言うと何の話か（1文）"},
        "what_you_can_do": {"type": "string", "description": "これを取り入れると何ができるようになるのか。具体的に"},
        "beginner_explanation": {"type": "string", "description": "初心者向けのかみくだいた説明。たとえ話を1つ入れる"},
        "steps": {"type": "array", "items": {"type": "string"}, "description": "ポストが言っているやり方の手順。無ければ空配列"},
        "requirements_and_caveats": {"type": "string", "description": "必要なもの・お金がかかるか・注意点・リスク"},
        "what_changes": {"type": "string", "description": "取り入れると、ユーザーの環境の何がどう変わるか。何も変わらないなら「何も変わりません」と書く"},
        "effort_cost_risk": {"type": "string", "description": "「手間：小／お金：なし／リスク：なし」の形で1行"},
        "recommendation": {"type": "string", "enum": ["おすすめ", "場合による", "なくてもよさそう"]},
        "recommendation_reason": {"type": "string", "description": "おすすめ度の理由（1〜2文）"},
    },
    "required": [
        "target", "title", "one_liner", "what_you_can_do", "beginner_explanation", "steps",
        "requirements_and_caveats", "what_changes", "effort_cost_risk", "recommendation", "recommendation_reason",
    ],
    "additionalProperties": False,
}


def make_client():
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return None
    try:
        import anthropic
    except ImportError:
        print("⚠️ anthropic パッケージが無いので解説はスキップします（pip install anthropic）", file=sys.stderr)
        return None
    return anthropic.Anthropic()


def explain(client, item: dict) -> dict | None:
    import anthropic

    links = "\n".join(f"- {l.get('text', '')} {l.get('href', '')}" for l in item["links"]) or "（なし）"
    note = "\n※ 長いポストのため途中で切れている可能性があります。" if item["truncated"] else ""
    user = (
        f"投稿者: {item['author_name']} (@{item['author_handle']})\n"
        f"URL: {item['url']}\n\n"
        f"本文:\n{item['text'] or '（本文なし。画像や動画だけのポストかもしれません）'}{note}\n\n"
        f"ポスト内のリンク:\n{links}"
    )
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM_PROMPT,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.RateLimitError as e:
        print(f"  ⚠️ 混雑のため解説をスキップ: {e}", file=sys.stderr)
        return None
    except anthropic.APIStatusError as e:
        print(f"  ⚠️ API エラーのため解説をスキップ ({e.status_code}): {e.message}", file=sys.stderr)
        return None
    except anthropic.APIConnectionError as e:
        print(f"  ⚠️ 接続できなかったため解説をスキップ: {e}", file=sys.stderr)
        return None
    if resp.stop_reason == "refusal":
        print(f"  ⚠️ {item['id']}: 解説を断られたのでスキップ", file=sys.stderr)
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        print(f"  ⚠️ {item['id']}: 解説の読み取りに失敗", file=sys.stderr)
        return None


# ---------------------------------------------------------------- ノート作成

def safe_filename(s: str) -> str:
    s = re.sub(r"[\\/:*?\"<>|#^\[\]\n\r\t]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:40] or "無題"


def posted_date(created: str) -> str:
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%a %b %d %H:%M:%S %z %Y"):
        try:
            return dt.datetime.strptime(created, fmt).date().isoformat()
        except ValueError:
            pass
    return created[:10] if re.match(r"\d{4}-\d{2}-\d{2}", created) else ""


def yaml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def render_note(item: dict, target: str, ex: dict | None, today: str) -> tuple[str, str]:
    title = (ex or {}).get("title") or (item["text"].splitlines() or ["無題"])[0][:30] or "無題"
    fm = [
        "---",
        f"tweet_id: \"{item['id']}\"",
        f"url: {item['url']}",
        f"author: {yaml_str('@' + item['author_handle'])}",
        f"posted: {posted_date(item['created_at'])}",
        f"imported: {today}",
        f"対象: {target}",
        "判断: 未判断",
        f"解説: {'済' if ex else '未'}",
        f"おすすめ度: {(ex or {}).get('recommendation', '')}",
        f"tags: [X保存, {target}]",
        "---",
    ]
    body = [f"# {title}", ""]
    body += [
        "> [!tip] 判断のしかた",
        "> 上のプロパティ「判断」を **反映する / 見送り / 保留** のどれかに書き換えてください。",
        "",
    ]
    if ex:
        body += ["## ひとことで", ex["one_liner"], ""]
        body += ["## これで何ができるようになる？", ex["what_you_can_do"], ""]
        body += ["## 初心者向けにかみくだくと", ex["beginner_explanation"], ""]
        body += ["## やり方（ポストが言っている手順）"]
        body += [f"{i}. {s}" for i, s in enumerate(ex["steps"], 1)] or ["ポストに具体的な手順は書かれていません。"]
        body += ["", "## 必要なもの・お金・注意点", ex["requirements_and_caveats"], ""]
        body += ["## 取り入れるべき？", f"**{ex['recommendation']}** — {ex['recommendation_reason']}", ""]
        body += ["## 反映するとどうなる？", ex["what_changes"], "", f"**{ex['effort_cost_risk']}**", ""]
    else:
        body += [
            "## 解説",
            "（まだ解説がありません。Claude Code で「Xの保存取り込んで」と頼むと、ここに初心者向けの解説が入ります）",
            "",
        ]
    who = f"{item['author_name']} (@{item['author_handle']})" if item["author_name"] else f"@{item['author_handle']}"
    if CONTINUES_RE.search(item["text"]):
        body += [
            "> [!warning] 続きの確認が必要",
            "> このポストは、返信やスレッド（続きの投稿）に本題がある可能性があります。"
            "ここに取り込めているのは1つ目のポストだけです。Xで開いて、続きを確認してください。",
            "",
        ]
    body += ["## 元のポスト", f"投稿者: {who}", ""]
    quoted = item["text"] or "（本文なし）"
    body += ["> " + line if line else ">" for line in quoted.splitlines()]
    if item["truncated"]:
        body += ["", "※ 長いポストのため途中までしか取り込めていない可能性があります。"]
    if item["links"]:
        body += ["", "リンク:"] + [f"- [{l.get('text') or l.get('href')}]({l.get('href')})" for l in item["links"]]
    body += ["", f"[Xで開く]({item['url']})", ""]
    return title, "\n".join(fm + body)


def write_note(item: dict, target: str, ex: dict | None, today: str) -> Path:
    title, content = render_note(item, target, ex, today)
    folder = BASE / target
    folder.mkdir(parents=True, exist_ok=True)
    date = posted_date(item["created_at"]) or today
    path = folder / f"{date} {safe_filename(title)}.md"
    n = 2
    while path.exists():
        path = folder / f"{date} {safe_filename(title)} ({n}).md"
        n += 1
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------- 一覧ノート

def section(text: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else ""


def rebuild_indexes(today: str) -> None:
    notes = existing_notes()
    BASE.mkdir(parents=True, exist_ok=True)

    lines = [
        "---", f"updated: {today}", "---",
        "# X保存 — 判断待ち一覧", "",
        "## この一覧の見かた",
        "- **「判断」を選んだだけでは、何も変わりません。** あなたの Muse や Claude の設定が、勝手に変わることはありません。",
        "- **反映する** ＝「やる」と決める。そのあと、AI が手順を1つずつ一緒に進めます。",
        "- **見送り** ＝ やらない。この一覧から外れます。",
        "- **保留** ＝ あとで考える。",
        "- 迷ったら、AI に「3番と5番は反映、ほかは見送り」のように番号で伝えれば、AI がノートの「判断」を書き換えます。", "",
    ]
    n = 0
    for target in TARGETS:
        group = sorted((p for p, fm in notes if fm.get("対象") == target), key=lambda p: p.name)
        pending = [p for p in group if read_frontmatter(p).get("判断", "未判断") == "未判断"]
        lines += [f"## {target}（未判断 {len(pending)} / 全 {len(group)}）", ""]
        for p in pending:
            n += 1
            fm = read_frontmatter(p)
            text = p.read_text(encoding="utf-8")
            title = (re.search(r"^# (.*)$", text, re.M) or [None, p.stem])[1]
            lines.append(f"### {n}. [[{target}/{p.stem}|{title}]]")
            one = section(text, "ひとことで")
            chg = section(text, "反映するとどうなる？")
            if one:
                lines.append(f"- **ひとこと**：{one}")
            if chg:
                lines.append("- **反映するとどうなる？**：" + chg.replace("\n\n", "\n  "))
            if fm.get("おすすめ度"):
                lines.append(f"- **おすすめ度**：{fm['おすすめ度']}")
            if "続きの確認が必要" in text:
                lines.append("- ⚠ 続き（返信）の確認が必要です")
            lines.append(f"- [Xで開く]({fm.get('url', '')})")
            lines.append("")
        decided = [p for p in group if p not in pending]
        if decided:
            lines += ["<details><summary>判断済み</summary>", ""]
            for p in decided:
                lines.append(f"- [[{target}/{p.stem}]] — {read_frontmatter(p).get('判断')}")
            lines += ["", "</details>", ""]
    (BASE / "_判断待ち一覧.md").write_text("\n".join(lines), encoding="utf-8")

    # Muse は GitHub 連携でこの 1 ファイルだけ読めばよいようにまとめる
    muse_dir = BASE / "Muse"
    muse_dir.mkdir(parents=True, exist_ok=True)
    out = [
        "---", f"updated: {today}", "---",
        "# Muse用まとめ（X保存から取り込んだ Muse 向けの情報）", "",
        "Muse へ: このファイルは「Xの保存取り込んで」と言われたときに読むファイルです。",
        "読み方とやることは同じフォルダの `_Museへの指示.md` に書いてあります。", "",
    ]
    muse_notes = sorted((p for p, fm in notes if fm.get("対象") == "Muse"), key=lambda p: p.name)
    pending = [p for p in muse_notes if read_frontmatter(p).get("判断", "未判断") == "未判断"]
    adopted = [p for p in muse_notes if read_frontmatter(p).get("判断") == "反映する"]
    out += [f"## 未判断（{len(pending)}件）", ""]
    if not pending:
        out += ["未判断のものはありません。", ""]
    for p in pending:
        text = p.read_text(encoding="utf-8")
        fm = read_frontmatter(p)
        out += [f"### {p.stem}", f"- 元のポスト: {fm.get('url', '')}", f"- おすすめ度: {fm.get('おすすめ度') or '未評価'}"]
        for h in ["ひとことで", "これで何ができるようになる？", "やり方（ポストが言っている手順）", "必要なもの・お金・注意点"]:
            s = section(text, h)
            if s:
                out += [f"- **{h}**", "", s, ""]
        if fm.get("解説") != "済":
            out += ["- 元のポスト本文:", "", section(text, "元のポスト"), ""]
        out.append("")
    out += [f"## 反映済み（{len(adopted)}件）", ""]
    out += [f"- {p.stem}（{read_frontmatter(p).get('url', '')}）" for p in adopted] or ["まだありません。"]
    out.append("")
    (muse_dir / "_Muse用まとめ.md").write_text("\n".join(out), encoding="utf-8")


# ---------------------------------------------------------------- メイン

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="書き込まずに結果だけ表示")
    ap.add_argument("--reindex", action="store_true", help="一覧ノートだけ作り直す")
    ap.add_argument("--no-llm", action="store_true", help="API キーがあっても解説を作らない")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    if args.reindex:
        rebuild_indexes(today)
        print("一覧ノートを作り直しました。")
        return 0

    files = sorted(p for p in INBOX.glob("*") if p.suffix.lower() in (".json", ".csv"))
    if not files:
        print(f"受け取りフォルダ {INBOX.relative_to(ROOT)} に書き出しファイルがありません。")
        rebuild_indexes(today) if not args.dry_run else None
        return 0

    known = {fm["tweet_id"] for _, fm in existing_notes()}
    new_items: dict[str, dict] = {}
    for f in files:
        try:
            items = load_file(f)
        except (json.JSONDecodeError, UnicodeDecodeError, csv.Error) as e:
            print(f"⚠️ {f.name} を読めませんでした: {e}", file=sys.stderr)
            continue
        print(f"📄 {f.name}: {len(items)} 件")
        for it in items:
            if it["id"] not in known:
                new_items.setdefault(it["id"], it)

    print(f"🆕 新しく取り込むポスト: {len(new_items)} 件（取り込み済み {len(known)} 件は飛ばします）")
    client = None if (args.no_llm or args.dry_run) else make_client()
    if new_items and not client and not args.dry_run:
        print("ℹ️ ANTHROPIC_API_KEY が無いので、解説なしでノートを作ります（あとで Claude Code が書き足せます）")

    counts = {t: 0 for t in TARGETS}
    for i, it in enumerate(new_items.values(), 1):
        guess = classify_by_keywords(it["text"] + " " + " ".join(l.get("href", "") for l in it["links"]))
        ex = explain(client, it) if client else None
        target = ex["target"] if ex else guess
        counts[target] += 1
        if args.dry_run:
            print(f"  [{target}] @{it['author_handle']}: {it['text'][:50]!r}")
            continue
        path = write_note(it, target, ex, today)
        print(f"  ({i}/{len(new_items)}) [{target}] {path.relative_to(ROOT)}")

    if not args.dry_run:
        rebuild_indexes(today)
        PROCESSED.mkdir(parents=True, exist_ok=True)
        for f in files:
            dest = PROCESSED / f.name
            if dest.exists():
                dest = PROCESSED / f"{f.stem}-{dt.datetime.now():%H%M%S}{f.suffix}"
            shutil.move(str(f), dest)
    print("📊 振り分け結果: " + " / ".join(f"{t} {n}件" for t, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
