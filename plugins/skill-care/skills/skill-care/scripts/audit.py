#!/usr/bin/env python3
"""skill-care audit: スキル / CLAUDE.md / MCP接続 / 失敗ログ の静的点検。

標準ライブラリのみ（Python 3.8+）。設定ファイルの「値」は出力しない（秘密情報対策）。
使い方:  python3 audit.py [追加パス...] [--project DIR] [--json] [--record]
         python3 audit.py --errors-only | --brief | --check-rules
         python3 audit.py --backup FILE... | --restore BACKUP_DIR | --ack SIG_ID
"""
import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
RULES_FILE = SKILL_DIR / "rules" / "rules.json"
HOME = Path.home()
DATA_DIR = Path(os.environ.get("SKILL_CARE_DIR") or (HOME / ".claude" / "skill-care"))
LOCAL_RULES = DATA_DIR / "rules.local.json"
STATE_FILE = DATA_DIR / "state.json"
ERRLOG = DATA_DIR / "errors.jsonl"
HISTORY = DATA_DIR / "history.jsonl"

SEV_ORDER = {"error": 0, "warn": 1, "info": 2}
SEV_ICON = {"error": "🔴", "warn": "🟡", "info": "⚪"}
SEV_JA = {"error": "要修正", "warn": "推奨", "info": "参考"}

# Claude Code が解釈する SKILL.md frontmatter（2026-11 時点の公式一覧）
CC_KEYS = {
    "name", "description", "when_to_use", "argument-hint", "arguments",
    "disable-model-invocation", "user-invocable", "allowed-tools", "disallowed-tools",
    "model", "effort", "context", "agent", "background", "hooks", "paths", "shell",
    "metadata", "license", "compatibility", "version",
}
# claude.ai アップロード / Skills API で許可されるキー
CLAUDEAI_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}

CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".rb", ".go", ".ps1"}
TEXT_EXT = {".md", ".markdown", ".txt"}
DATA_EXT = {".json", ".yaml", ".yml", ".toml"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next"}
MAX_FILE = 512 * 1024
CJK = re.compile(r"[　-ヿ㐀-鿿＀-￯]")


# ───────────────────────── 共通ユーティリティ ─────────────────────────
def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(s):
    try:
        d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def est_tokens(text):
    """推定トークン数（英数字 ≈ 4文字/トークン、日本語 ≈ 1.2文字/トークン）。"""
    if not text:
        return 0
    cjk = len(CJK.findall(text))
    return int((len(text) - cjk) / 4 + cjk / 1.2)


def read_text(p):
    try:
        if p.stat().st_size > MAX_FILE:
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def short(path):
    s = str(path)
    h = str(HOME)
    s = "~" + s[len(h):] if s.startswith(h + os.sep) else s
    return re.sub(r"(?<=[/\\])[0-9a-f_-]{30,}(?=[/\\])", "…", s)


def load_rules():
    rules = load_json(RULES_FILE, {}) or {}
    local = load_json(LOCAL_RULES, None)
    if local:
        by_id = {p["id"]: p for p in rules.get("patterns", [])}
        for p in local.get("patterns", []):
            by_id[p["id"]] = p
        rules["patterns"] = list(by_id.values())
        hints = {h["id"]: h for h in rules.get("error_hints", [])}
        for h in local.get("error_hints", []):
            hints[h["id"]] = h
        rules["error_hints"] = list(hints.values())
        rules["watch"] = rules.get("watch", []) + local.get("watch", [])
        if str(local.get("checked_at", "")) > str(rules.get("checked_at", "")):
            rules["checked_at"] = local["checked_at"]
    return rules


# ───────────────────────── frontmatter ─────────────────────────
def _finish_scalar(first, buf, notes, key):
    if first[:1] in (">", "|"):
        parts = [b.strip() for b in buf]
        return (" " if first[0] == ">" else "\n").join(parts).strip()
    if first:
        v = " ".join([first] + [b.strip() for b in buf if b.strip()])
        if v[:1] in ("'", '"'):
            q = v[0]
            if v.endswith(q) and len(v) >= 2:
                return v[1:-1]
            notes.append((key, "引用符が閉じていない"))
            return v[1:]
        if re.search(r":\s", v):
            notes.append((key, "引用符なしの値に「: 」がある（YAMLエラーで読み込まれない恐れ）"))
        if " #" in v:
            notes.append((key, "引用符なしの値に「 #」がある（以降がコメント扱いで消える）"))
            v = v.split(" #")[0]
        if v[:1] in ("[", "{", "*", "&", "!", "%", "@", "`"):
            notes.append((key, "値が YAML の特殊文字で始まっている（引用符で囲む）"))
        return v
    items = [b.strip()[2:].strip() for b in buf if b.strip().startswith("- ")]
    if items:
        return items
    sub = {}
    for b in buf:
        m = re.match(r"^\s+([A-Za-z0-9_.-]+):\s*(.*)$", b)
        if m:
            sub[m.group(1)] = m.group(2).strip()
    return sub


def parse_frontmatter(text):
    """(dict|None, body, body_start_line, notes) を返す。notes は YAML 上の注意点。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, 1, []
    end = None
    for i in range(1, min(len(lines), 300)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return None, text, 1, [("frontmatter", "閉じの --- がない")]
    fm_lines = lines[1:end]
    body = "\n".join(lines[end + 1:])
    notes = []
    data, key, first, buf = {}, None, "", []
    for ln in fm_lines:
        m = re.match(r"^([A-Za-z0-9_-]+):(?:\s+(.*))?$", ln)
        if m and not ln[:1].isspace():
            if key is not None:
                data[key] = _finish_scalar(first, buf, notes, key)
            key, first, buf = m.group(1), (m.group(2) or "").rstrip(), []
        elif key is not None:
            buf.append(ln)
    if key is not None:
        data[key] = _finish_scalar(first, buf, notes, key)
    try:  # PyYAML があれば厳密に検証
        import yaml  # type: ignore
        try:
            y = yaml.safe_load("\n".join(fm_lines))
            if isinstance(y, dict):
                data = {str(k): v for k, v in y.items()}
                notes = [n for n in notes if "コメント" not in n[1] and "特殊文字" not in n[1] and "「: 」" not in n[1]]
        except Exception as e:  # noqa
            notes.append(("frontmatter", "YAMLとして読めない: " + str(e).splitlines()[0][:80]))
    except ImportError:
        pass
    return data, body, end + 2, notes


# ───────────────────────── スキル発見 ─────────────────────────
def _walk(root, name, max_depth=6):
    root = Path(root)
    if not root.is_dir():
        return
    base = len(root.parts)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS and not (d.startswith(".") and d not in (".claude", ".claude-plugin"))]
        if len(Path(dp).parts) - base >= max_depth:
            dns[:] = []
        if name in fns:
            yield Path(dp) / name


def _plugin_author(plugin_root):
    pj = load_json(Path(plugin_root) / ".claude-plugin" / "plugin.json", {}) or {}
    a = pj.get("author")
    return (a.get("name") if isinstance(a, dict) else a) or ""


def discover_skills(project, extra, include_builtin):
    found = []

    def add(p, scope, editable, where=""):
        found.append({"file": Path(p).resolve(), "scope": scope, "editable": editable, "where": where})

    personal = HOME / ".claude" / "skills"
    if personal.is_dir():
        for d in sorted(personal.iterdir()):
            if d.name == "synced" or not d.is_dir():
                continue
            if (d / "SKILL.md").is_file():
                add(d / "SKILL.md", "個人", True)
            if (d / ".claude-plugin" / "plugin.json").is_file():
                for s in sorted((d / "skills").glob("*/SKILL.md")):
                    add(s, "個人プラグイン", True)
        for man in sorted((personal / "synced").glob("*/manifest.json")):
            info = {s.get("name"): s for s in (load_json(man, {}) or {}).get("skills", [])}
            for s in sorted(man.parent.glob("*/SKILL.md")):
                src = str((info.get(s.parent.name) or {}).get("source", ""))
                if src.startswith("anthropic") and not include_builtin:
                    continue
                add(s, "claude.ai同期", False, "claude.ai のスキル設定で編集")

    if project:
        for s in _walk(project, "SKILL.md"):
            parts = s.parts
            if ".claude" in parts and "skills" in parts:
                add(s, "プロジェクト", True)
        for pj in _walk(project, "plugin.json"):
            if pj.parent.name != ".claude-plugin":
                continue
            for s in sorted((pj.parent.parent / "skills").glob("*/SKILL.md")):
                add(s, "プラグイン(リポジトリ内)", True)

    for base in (HOME / ".claude" / "plugins" / "cache", HOME / ".claude" / "plugins" / "synced"):
        for s in _walk(base, "SKILL.md", max_depth=8):
            proot = s.parent.parent.parent
            if "anthropic" in _plugin_author(proot).lower() and not include_builtin:
                continue
            add(s, "インストール済みプラグイン", False, "プラグインの配布元で編集")

    for e in extra:
        e = Path(e).expanduser()
        if e.is_file() and e.name == "SKILL.md":
            add(e, "指定パス", True)
        elif e.is_dir():
            for s in _walk(e, "SKILL.md", max_depth=8):
                add(s, "指定パス", True)

    seen, uniq = set(), []
    for f in sorted(found, key=lambda x: (not x["editable"],)):
        if f["file"] in seen:
            continue
        seen.add(f["file"])
        uniq.append(f)
    return uniq


def load_ignore(skill_dir):
    rules = []
    txt = read_text(skill_dir / ".skillcareignore") or ""
    for ln in txt.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        glob, _, rid = ln.partition(":")
        rules.append((glob.strip(), rid.strip()))
    return rules


def ignored(rel, rule_id, ign):
    for glob, rid in ign:
        if fnmatch.fnmatch(rel, glob) and (not rid or rule_id.startswith(rid)):
            return True
    return False


# ───────────────────────── 点検本体 ─────────────────────────
class Audit:
    def __init__(self, rules):
        self.rules = rules
        self.findings = []
        self.compiled = []
        for p in rules.get("patterns", []):
            try:
                self.compiled.append((p, re.compile(p["regex"])))
            except re.error as e:
                self.add("error", "RULES", "rules.json", "ルールの正規表現が壊れている: %s (%s)" % (p.get("id"), e), "refresh で修正")

    def add(self, sev, rid, target, msg, fix="", file=None, line=None, saves=0, editable=True, source=""):
        self.findings.append({
            "severity": sev, "id": rid, "target": target, "message": msg, "fix": fix,
            "file": short(file) if file else "", "line": line, "saves_tokens": saves,
            "editable": editable, "source": source,
        })

    # パターン照合（ファイル1つ）
    def scan_text(self, target, path, text, kind, ign=None, rel="", editable=True):
        ign = ign or []
        lines = text.splitlines()
        for p, rx in self.compiled:
            scope = p.get("scope", "all")
            if scope == "code" and kind != "code":
                continue
            if scope == "text" and kind != "text":
                continue
            if ignored(rel, p["id"], ign):
                continue
            hits = [i + 1 for i, ln in enumerate(lines) if rx.search(ln) and "skill-care:ignore" not in ln]
            if not hits:
                continue
            more = " ほか%d箇所" % (len(hits) - 1) if len(hits) > 1 else ""
            self.add(p.get("severity", "info"), p["id"], target, p["message"] + more, p.get("fix", ""),
                     file=path, line=hits[0], editable=editable, source=p.get("source", ""))

    def check_skill(self, sk):
        f = sk["file"]
        d = f.parent
        text = read_text(f)
        name_guess = d.name
        if text is None:
            self.add("error", "S-READ", name_guess, "SKILL.md が読めない/大きすぎる", file=f, editable=sk["editable"])
            return None
        fm, body, body_line, notes = parse_frontmatter(text)
        ed = sk["editable"]
        info = {"name": name_guess, "scope": sk["scope"], "editable": ed, "where": sk["where"], "file": short(f),
                "desc_chars": 0, "body_lines": len(body.splitlines()), "body_tokens": est_tokens(body),
                "listing_tokens": 0, "model_invocable": True, "desc": ""}
        if fm is None:
            self.add("error", "S-NO-FRONTMATTER", name_guess, "frontmatter（先頭の --- ブロック）がない、または1行目が --- でない",
                     "1行目を --- にして name / description を書く", file=f, line=1, editable=ed)
            fm = {}
        name = str(fm.get("name") or name_guess)
        info["name"] = name
        for key, note in notes:
            self.add("warn", "S-FM-YAML", name, "frontmatter %s: %s" % (key, note), "値をダブルクォートで囲む", file=f, line=1, editable=ed)

        # name
        if not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", name) or len(name) > 64:
            self.add("warn", "S-NAME", name, "name は英小文字・数字・ハイフン（64字以内）が安全（claude.ai では必須）",
                     "例: inspection-sheet", file=f, line=1, editable=ed)
        if re.search(r"anthropic|claude", name):
            self.add("info", "S-NAME-RESERVED", name, "name に anthropic / claude を含むと claude.ai にアップロードできない", file=f, editable=ed)
        if fm.get("name") and str(fm.get("name")) != name_guess and sk["scope"] not in ("claude.ai同期",):
            self.add("info", "S-NAME-DIR", name, "name「%s」とフォルダ名「%s」が違う（呼び出し名が分かりにくい）" % (name, name_guess), file=f, editable=ed)

        # description
        desc = fm.get("description")
        desc = " ".join(desc) if isinstance(desc, list) else str(desc or "")
        wtu = str(fm.get("when_to_use") or "")
        info["desc"] = desc
        info["desc_chars"] = len(desc) + len(wtu)
        dmi = str(fm.get("disable-model-invocation", "")).lower() in ("true", "yes", "on", "1")
        info["model_invocable"] = not dmi
        if not desc.strip():
            self.add("error", "S-DESC-MISSING", name, "description がない（Claude が使い時を判断できない）",
                     "1文目=何をするか、2文目=どんな依頼で使うか を書く", file=f, line=1, editable=ed)
        else:
            if len(desc) > 1024:
                self.add("warn", "S-DESC-LONG", name, "description が %d 字（claude.ai/Agent Skills の上限1024字超え）" % len(desc),
                         "要点と呼び出し条件だけ残し、詳細は本文へ", file=f, line=1, editable=ed, saves=est_tokens(desc[400:]))
            elif not dmi and len(desc) > 600:
                self.add("info", "S-DESC-HEAVY", name, "description が %d 字。毎ターン一覧に載るので長いほど常時コストが増える" % len(desc),
                         "300〜400字を目安に圧縮", file=f, line=1, editable=ed, saves=est_tokens(desc[400:]))
            if info["desc_chars"] > 1536:
                self.add("warn", "S-DESC-TRUNC", name, "description+when_to_use が1536字超え（Claude Code の一覧で切り捨て）", file=f, editable=ed)
            if len(desc) < 40:
                self.add("warn", "S-DESC-SHORT", name, "description が短すぎる（%d字）。呼び出されにくい" % len(desc),
                         "何をするか＋どんな依頼のときに使うか（具体的な言い回し）を書く", file=f, line=1, editable=ed)
            if not re.search(r"(?i)\b(?:when|whenever|before|if the user|triggers?)\b|使う|使用|とき|時に|場合|依頼|頼まれ|「", desc + wtu):
                self.add("info", "S-DESC-TRIGGER", name, "description に「いつ使うか」の手がかりがない",
                         "「〜と頼まれたとき」「〜の場合に使う」を1文入れる", file=f, line=1, editable=ed)
            if re.search(r"<[A-Za-z/][^>]*>", desc):
                self.add("info", "S-DESC-XML", name, "description に <タグ> がある（claude.ai では不可、Claude Code では &lt; 表示）", file=f, editable=ed)
        if not dmi:
            info["listing_tokens"] = est_tokens(name + ": " + (desc + " " + wtu)[:1536]) + 8

        # frontmatter キー
        keys = set(fm.keys())
        unknown = sorted(keys - CC_KEYS)
        if unknown:
            self.add("info", "S-FM-UNKNOWN", name, "Claude Code が無視するキー: %s" % ", ".join(unknown), "綴りを確認、不要なら削除", file=f, line=1, editable=ed)
        cc_only = sorted(keys - CLAUDEAI_KEYS - set(unknown))
        if cc_only and sk["scope"] != "インストール済みプラグイン":
            self.add("info", "S-FM-PORTABLE", name, "claude.ai にアップロードするとエラーになるキー: %s" % ", ".join(cc_only),
                     "claude.ai でも使うなら外す（Claude Code 専用なら問題なし）", file=f, line=1, editable=ed)

        # 本文サイズ
        bl, bt = info["body_lines"], info["body_tokens"]
        if bl > 500:
            self.add("warn", "S-BODY-LINES", name, "本文 %d 行（公式推奨は500行以内）" % bl,
                     "詳細を references/*.md に移し、SKILL.md には「いつ読むか」付きリンクだけ残す", file=f, editable=ed, saves=max(0, bt - 2500))
        if bt > 5000:
            self.add("warn", "S-BODY-TOKENS", name, "本文 推定%dトークン。要約(compact)後は先頭5,000トークンしか残らない" % bt,
                     "重要な指示を冒頭に。残りは references/ へ", file=f, editable=ed, saves=max(0, bt - 3000))
        elif bt > 2500 and not any(d.glob("*/*.md")):
            self.add("info", "S-BODY-SPLIT", name, "本文 推定%dトークンで補助ファイルなし" % bt,
                     "場面別の詳細を references/ に分けると呼び出し時のコストが下がる", file=f, editable=ed, saves=bt // 3)

        # 強調語の多用
        caps = len(re.findall(r"\b(?:MUST|NEVER|ALWAYS|CRITICAL|IMPORTANT)\b", body)) + body.count("絶対に")
        if caps >= 6 and caps * 20 > max(bl, 1):
            self.add("info", "S-PRESSURE", name, "強調語（MUST/NEVER/絶対に 等）が%d回。現行モデルは過剰反応しやすい" % caps,
                     "本当に必要な制約だけ理由付きで普通の口調に", file=f, editable=ed)

        # !`cmd` 注入
        for i, ln in enumerate(text.splitlines(), 1):
            for m in re.finditer(r"(?:^|\s)!`([^`]+)`", ln):
                if "|| true" not in m.group(1) and "||true" not in m.group(1):
                    self.add("warn", "S-INJECT-FAIL", name, "!`%s` が失敗するとスキル全体が中断する" % m.group(1)[:40],
                             "末尾に || true を付ける", file=f, line=i, editable=ed)

        # リンク切れ・案内されていない補助ファイル
        mentioned = set()
        for i, ln in enumerate(text.splitlines(), 1):
            for m in re.finditer(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", ln):
                tgt = m.group(1)
                if re.match(r"^(?:https?:|mailto:|\$\{|/)", tgt):
                    continue
                mentioned.add(os.path.normpath(tgt))
                if not (d / tgt).exists():
                    self.add("error", "S-LINK-BROKEN", name, "リンク先がない: %s" % tgt, "パスを直すかファイルを作る", file=f, line=i, editable=ed)
            for m in re.finditer(r"(?<![\w/.-])((?:references|scripts|assets|templates|knowledge|rules)/[\w./-]+\.\w+)", ln):
                tgt = m.group(1)
                mentioned.add(os.path.normpath(tgt))
                if "*" not in tgt and not (d / tgt).exists():
                    self.add("warn", "S-PATH-MISSING", name, "本文で参照しているファイルがない: %s" % tgt, file=f, line=i, editable=ed)
        for ref in sorted(d.glob("references/*.md")):
            rel = os.path.normpath(str(ref.relative_to(d)))
            if rel not in mentioned and ref.name not in text:
                self.add("info", "S-REF-ORPHAN", name, "SKILL.md から案内されていない参照ファイル: %s（読まれない）" % rel,
                         "いつ読むかを SKILL.md に1行書くか、不要なら削除", file=ref, editable=ed)

        # パターン照合（SKILL.md と補助ファイル）
        ign = load_ignore(d)
        self.scan_text(name, f, text, "text", ign, "SKILL.md", ed)
        n = 0
        for p in sorted(d.rglob("*")):
            if n >= 200:
                break
            if not p.is_file() or p == f or any(x in SKIP_DIRS for x in p.parts):
                continue
            ext = p.suffix.lower()
            kind = "code" if ext in CODE_EXT else "text" if ext in TEXT_EXT else "data" if ext in DATA_EXT else None
            if kind is None:
                continue
            t = read_text(p)
            if t is None:
                continue
            n += 1
            rel = str(p.relative_to(d))
            self.scan_text(name, p, t, kind, ign, rel, ed)
            if kind == "text" and est_tokens(t) > 10000 and not re.search(r"(?m)^#{1,3} ", t):
                self.add("info", "S-REF-NOTOC", name, "%s が大きい（推定%dトークン）のに見出しがない" % (rel, est_tokens(t)),
                         "見出しを付け、SKILL.md に grep で探す語を書く", file=p, editable=ed)
        return info

    def check_overlap(self, infos):
        def grams(s):
            s = re.sub(r"[\s\W_]+", "", s.lower())
            return {s[i:i + 3] for i in range(max(0, len(s) - 2))}
        items = [(x, grams(x["desc"])) for x in infos if x["desc"] and x["model_invocable"]]
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, ga = items[i]
                b, gb = items[j]
                if not ga or not gb:
                    continue
                sim = len(ga & gb) / float(len(ga | gb))
                if sim >= 0.40:
                    self.add("warn", "S-OVERLAP", "%s ↔ %s" % (a["name"], b["name"]),
                             "description がよく似ている（類似度 %.0f%%）。どちらが呼ばれるか不安定になる" % (sim * 100),
                             "統合するか、使い分けの条件を両方に書く", saves=min(a["listing_tokens"], b["listing_tokens"]),
                             editable=a["editable"] or b["editable"])

    # CLAUDE.md
    def check_claude_md(self, project):
        cands = [HOME / ".claude" / "CLAUDE.md"]
        if project:
            cands += [Path(project) / "CLAUDE.md", Path(project) / ".claude" / "CLAUDE.md", Path(project) / "CLAUDE.local.md"]
        out = []
        for p in cands:
            t = read_text(p) if p.is_file() else None
            if t is None:
                continue
            n = len(t.splitlines())
            out.append({"file": short(p), "lines": n, "tokens": est_tokens(t)})
            if n > 200:
                self.add("warn", "C-CLAUDEMD-LONG", "CLAUDE.md", "%s が %d 行（公式推奨は200行以内。毎回全部読み込まれる）" % (short(p), n),
                         "手順・場面別の内容はスキルへ移す", file=p, saves=est_tokens(t) // 2)
            self.scan_text("CLAUDE.md", p, t, "text")
        return out

    # settings（必要なキーだけ読む）
    def check_settings(self, project):
        files = [HOME / ".claude" / "settings.json"]
        if project:
            files += [Path(project) / ".claude" / "settings.json", Path(project) / ".claude" / "settings.local.json"]
        summary = {}
        for p in files:
            s = load_json(p, None)
            if not isinstance(s, dict):
                continue
            env = s.get("env") or {}
            v = str(env.get("ENABLE_TOOL_SEARCH", "")).lower()
            if v == "false":
                self.add("warn", "CC-TOOL-SEARCH-OFF", "設定", "%s で ENABLE_TOOL_SEARCH=false（MCPツール定義を全部先読み）" % short(p),  # skill-care:ignore
                         "削除するか auto にする", file=p)
            for k in ("skillOverrides", "skillListingBudgetFraction", "skillListingMaxDescChars"):
                if k in s:
                    summary[k] = s[k]
        return summary

    # MCP
    def check_mcp(self, project):
        sources = []
        cj = load_json(HOME / ".claude.json", None)
        if isinstance(cj, dict):
            if isinstance(cj.get("mcpServers"), dict):
                sources.append(("ユーザー(~/.claude.json)", HOME / ".claude.json", cj["mcpServers"]))
            if project and isinstance(cj.get("projects"), dict):
                pr = cj["projects"].get(str(Path(project).resolve())) or {}
                if isinstance(pr.get("mcpServers"), dict):
                    sources.append(("ローカル(~/.claude.json)", HOME / ".claude.json", pr["mcpServers"]))
        if project:
            for p in [Path(project) / ".mcp.json"] + [x.parent.parent / ".mcp.json" for x in _walk(project, "plugin.json") if x.parent.name == ".claude-plugin"]:
                j = load_json(p, None)
                if isinstance(j, dict):
                    sources.append(("プロジェクト(%s)" % short(p), p, j.get("mcpServers", j)))
        for p in (HOME / "Library/Application Support/Claude/claude_desktop_config.json",
                  Path(os.environ.get("APPDATA", str(HOME / "AppData/Roaming"))) / "Claude" / "claude_desktop_config.json",
                  HOME / ".config/Claude/claude_desktop_config.json"):
            j = load_json(p, None)
            if isinstance(j, dict) and isinstance(j.get("mcpServers"), dict):
                sources.append(("Claude Desktop", p, j["mcpServers"]))

        servers = []
        secret_key = re.compile(r"(?i)(key|token|secret|password|passwd|pat|auth|credential|cookie)")
        secret_val = re.compile(r"^(?:sk-|ghp_|github_pat_|xox[abpr]-|AKIA|AIza|ntn_|secret_|eyJ)")
        for label, path, cfg in sources:
            if not isinstance(cfg, dict):
                continue
            for name, sv in cfg.items():
                if not isinstance(sv, dict):
                    continue
                typ = str(sv.get("type") or ("http" if sv.get("url") else "stdio"))
                servers.append({"name": name, "where": label, "type": typ})
                tgt = "MCP:%s" % name
                if typ == "sse":
                    self.add("warn", "M-SSE", tgt, "SSE 接続は非推奨（%s）" % label, "サーバーが対応していれば \"type\": \"http\" に", file=path)
                url = str(sv.get("url") or "")
                if url.startswith("http://") and not re.match(r"http://(?:localhost|127\.0\.0\.1|\[::1\])", url):
                    self.add("warn", "M-PLAIN-HTTP", tgt, "暗号化されていない http:// で接続している", "https:// にする", file=path)
                if re.search(r"(?i)[?&](?:api_?key|token|access_token|key)=", url) and "${" not in url:
                    self.add("error", "M-SECRET-URL", tgt, "URL にキーを直書きしている（値は表示しない）", "ヘッダー + ${VAR} に移す", file=path)
                for bag in ("env", "headers"):
                    for k, v in (sv.get(bag) or {}).items():
                        v = str(v)
                        if "${" in v or not v:
                            if re.search(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", v):
                                var = re.search(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", v).group(1)
                                if var not in os.environ and label != "Claude Desktop":
                                    self.add("info", "M-ENV-UNSET", tgt, "%s.%s が参照する ${%s} がこの環境で未設定（文字列のまま送られる）" % (bag, k, var),
                                             "${%s:-既定値} にするか環境変数を設定" % var, file=path)
                            continue
                        if secret_val.match(v) or (secret_key.search(k) and len(v) >= 12 and not re.match(r"^(?:true|false|\d+)$", v)):
                            self.add("error", "M-SECRET-INLINE", tgt, "%s.%s に秘密情報を直書きしている（値は表示しない）" % (bag, k),
                                     "${%s} 形式で環境変数から渡す。漏れた可能性があればキーを再発行" % k.upper(), file=path)
                cmd = str(sv.get("command") or "")
                args = [str(a) for a in (sv.get("args") or [])]
                if cmd:
                    exe = Path(cmd).name
                    if not (Path(cmd).is_absolute() and Path(cmd).exists()) and shutil.which(cmd) is None and label != "Claude Desktop":
                        self.add("warn", "M-CMD-MISSING", tgt, "起動コマンド「%s」がこの環境に見つからない（接続エラーの原因）" % exe,
                                 "インストールするか、絶対パスを指定", file=path)
                    pkg = None
                    if exe in ("npx", "bunx", "pnpx") or (exe in ("pnpm", "yarn") and args[:1] == ["dlx"]):
                        rest = [a for a in args if a != "dlx"]
                        i = 0
                        while i < len(rest) and rest[i].startswith("-"):
                            i += 2 if rest[i] in ("-p", "--package") else 1
                        pkg = rest[i] if i < len(rest) else None
                        pinned = bool(pkg and re.search(r".@[\^~]?\d", pkg)) and not (pkg or "").endswith("@latest")
                    elif exe == "uvx":
                        rest = [a for a in args if not a.startswith("-")]
                        pkg = rest[0] if rest else None
                        pinned = bool(pkg and re.search(r"(?:==|@)\d", pkg))
                    if pkg and not pinned:
                        self.add("info", "M-UNPINNED", tgt, "パッケージ「%s」のバージョン未固定（勝手に更新されて壊れることがある）" % pkg.split("@latest")[0],
                                 "動作確認できた版を @1.2.3 のように固定し、点検時に更新を確認", file=path)
                if sv.get("alwaysLoad") is True:
                    self.add("info", "M-ALWAYS-LOAD", tgt, "alwaysLoad: true（ツール定義を常に先読み＝常時コスト）", "本当に毎回使うサーバーだけに", file=path)
        return servers

    # 失敗ログ
    def check_errors(self, state, min_count=3):
        groups = analyze_errors(state, self.rules)
        for g in groups:
            if g["count"] >= min_count:
                self.add("warn", "E-RECUR", "%s%s" % (g["tool"], " (%s)" % g["mcp_server"] if g.get("mcp_server") else ""),
                         "同じ失敗が %d 回: %s" % (g["count"], g["signature"][:90]), g.get("hint", "原因を特定してスキルに対策を書く"),
                         source="sig:%s" % g["sig_id"])
        return groups


# ───────────────────────── 失敗ログ解析 ─────────────────────────
def signature(err):
    s = (err or "").strip().splitlines()[0] if (err or "").strip() else "(空のエラー)"
    s = re.sub(r"(?:[A-Za-z]:)?[/\\][^\s'\"`:]+", "<path>", s)
    s = re.sub(r"\"[^\"]{0,200}\"|'[^']{0,200}'|`[^`]{0,200}`", "<s>", s)
    s = re.sub(r"\b[0-9a-f]{8,}\b", "<h>", s)
    s = re.sub(r"\d+", "<n>", s)
    return re.sub(r"\s+", " ", s)[:140]


def analyze_errors(state, rules, limit=5000, since=None):
    if not ERRLOG.is_file():
        return []
    try:
        lines = ERRLOG.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except Exception:
        return []
    acked = (state or {}).get("acked", {})
    hints = []
    for h in rules.get("error_hints", []):
        try:
            hints.append((re.compile(h["regex"]), h["hint"]))
        except re.error:
            pass
    groups = {}
    for ln in lines:
        try:
            e = json.loads(ln)
        except Exception:
            continue
        sig = signature(e.get("error", ""))
        tool = e.get("tool", "?")
        sid = hashlib.sha1((tool + "|" + sig).encode()).hexdigest()[:8]
        ack = parse_iso(acked.get(sid)) if acked.get(sid) else None
        ts = parse_iso(e.get("ts"))
        if (ack and ts and ts <= ack) or (since and ts and ts <= since):
            continue
        g = groups.setdefault(sid, {"sig_id": sid, "tool": tool, "mcp_server": e.get("mcp_server"), "signature": sig,
                                    "count": 0, "first": e.get("ts"), "last": e.get("ts"), "example": "", "projects": set()})
        g["count"] += 1
        g["last"] = e.get("ts")
        g["example"] = (e.get("input") or "")[:160]
        if e.get("project"):
            g["projects"].add(e["project"])
        if "hint" not in g:
            for rx, hint in hints:
                if rx.search(e.get("error", "")):
                    g["hint"] = hint
                    break
    out = sorted(groups.values(), key=lambda g: -g["count"])
    for g in out:
        g["projects"] = sorted(g["projects"])
    return out


# ───────────────────────── レポート ─────────────────────────
def build(args):
    rules = load_rules()
    a = Audit(rules)
    state = load_json(STATE_FILE, {}) or {}
    project = Path(args.project).resolve() if args.project else None
    result = {"generated_at": now_iso(), "project": short(project) if project else None}
    if not args.errors_only:
        skills = discover_skills(project, args.paths, args.include_builtin)
        infos = [i for i in (a.check_skill(s) for s in skills) if i]
        a.check_overlap(infos)
        result["skills"] = infos
        result["claude_md"] = a.check_claude_md(project)
        result["settings"] = a.check_settings(project)
        result["mcp"] = [] if args.no_mcp else a.check_mcp(project)
        lt = sum(i["listing_tokens"] for i in infos)
        result["listing_tokens"] = lt
        result["skill_body_tokens"] = sum(i["body_tokens"] for i in infos)
        if lt > 10000:
            a.add("warn", "L-BUDGET", "スキル一覧", "一覧の推定 %d トークン：1Mコンテキストでも予算(1%%≈10,000)超え。使用頻度の低いスキルから説明文が省かれる" % lt,
                  "使わないスキルを skillOverrides で name-only/off に、手動専用は disable-model-invocation: true", saves=lt - 10000)
        elif lt > 2000:
            a.add("info", "L-BUDGET", "スキル一覧", "一覧の推定 %d トークン：200Kコンテキストのモデルでは予算(≈2,000)超え" % lt,
                  "/skill-doctor で使っていないスキルを確認し整理")
    result["errors"] = a.check_errors(state, args.min_count)
    age = None
    ca = parse_iso(rules.get("checked_at", "") + "T00:00:00+00:00") if rules.get("checked_at") else None
    if ca:
        age = (dt.datetime.now(dt.timezone.utc) - ca).days
        if age > 30:
            a.add("warn", "R-STALE", "点検ルール", "点検ルールの最終確認から %d 日。最新の仕様変更を取り込めていない可能性" % age, "/skill-care refresh")
    result["rules_checked_at"] = rules.get("checked_at")
    result["rules_age_days"] = age
    result["watch"] = rules.get("watch", [])
    fs = sorted(a.findings, key=lambda x: (SEV_ORDER[x["severity"]], -x["saves_tokens"], x["target"]))
    result["findings"] = fs
    result["counts"] = {k: sum(1 for f in fs if f["severity"] == k) for k in SEV_ORDER}
    last = state.get("last_audit")
    result["last_audit"] = last
    return result


def to_markdown(r, max_items=40):
    out = []
    c = r["counts"]
    out.append("# skill-care 点検レポート（%s）" % r["generated_at"][:16].replace("T", " "))
    out.append("")
    out.append("🔴要修正 %d / 🟡推奨 %d / ⚪参考 %d　｜　点検ルール確認日: %s　｜　前回点検: %s" % (
        c["error"], c["warn"], c["info"], r.get("rules_checked_at") or "?", (r.get("last_audit") or "なし")[:10]))
    if "skills" in r:
        out.append("")
        out.append("- スキル %d 件 / 一覧の常時コスト 推定 %d トークン / 本文合計 推定 %d トークン（呼び出し時のみ）" % (
            len(r["skills"]), r["listing_tokens"], r["skill_body_tokens"]))
        if r.get("claude_md"):
            out.append("- CLAUDE.md: " + ", ".join("%s %d行" % (x["file"], x["lines"]) for x in r["claude_md"]))
        if r.get("mcp"):
            out.append("- MCP サーバー: " + ", ".join("%s(%s)" % (s["name"], s["type"]) for s in r["mcp"]))
        if r.get("settings"):
            out.append("- スキル関連設定: " + ", ".join(sorted(r["settings"].keys())))
    out.append("")
    out.append("## 指摘（重要度・削減効果の順）")
    if not r["findings"]:
        out.append("指摘なし ✅")
    for i, f in enumerate(r["findings"][:max_items], 1):
        loc = (" `%s%s`" % (f["file"], ":%d" % f["line"] if f["line"] else "")) if f["file"] else ""
        save = "（約%dトークン削減）" % f["saves_tokens"] if f["saves_tokens"] else ""
        ro = "" if f["editable"] else "［ここでは編集不可］"
        out.append("%d. %s [%s] **%s** — %s%s%s%s" % (i, SEV_ICON[f["severity"]], f["id"], f["target"], f["message"], save, ro, loc))
        if f["fix"]:
            out.append("   - 対策: %s" % f["fix"])
    if len(r["findings"]) > max_items:
        out.append("…ほか %d 件（--json で全件）" % (len(r["findings"]) - max_items))
    if r.get("skills"):
        out.append("")
        out.append("## スキル一覧")
        out.append("| スキル | 場所 | 説明文字数 | 一覧コスト | 本文(行/推定tok) |")
        out.append("|---|---|---:|---:|---:|")
        for s in sorted(r["skills"], key=lambda x: -x["listing_tokens"]):
            out.append("| %s%s | %s | %d | %d | %d / %d |" % (
                s["name"], "" if s["model_invocable"] else "（手動専用）", s["scope"], s["desc_chars"], s["listing_tokens"], s["body_lines"], s["body_tokens"]))
    if r.get("errors"):
        out.append("")
        out.append("## 失敗ログ（未対処のもの・回数順）")
        for g in r["errors"][:10]:
            out.append("- `%s` %s ×%d（最終 %s）: %s" % (g["sig_id"], g["tool"], g["count"], (g["last"] or "")[:10], g["signature"][:100]))
            if g.get("hint"):
                out.append("  - 見立て: %s" % g["hint"])
    return "\n".join(out)


# ───────────────────────── 補助コマンド ─────────────────────────
def do_backup(files):
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = DATA_DIR / "backups" / ts
    manifest = {}
    for f in files:
        src = Path(f).expanduser().resolve()
        if not src.exists():
            print("見つからない: %s" % f, file=sys.stderr)
            continue
        rel = hashlib.sha1(str(src).encode()).hexdigest()[:10] + "_" + src.name
        if src.is_dir():
            shutil.copytree(src, dest / rel)
        else:
            (dest).mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
        manifest[rel] = str(src)
    if manifest:
        save_json(dest / "manifest.json", manifest)
        print(str(dest))
    # 古いバックアップは20個まで
    bdir = DATA_DIR / "backups"
    olds = sorted(p for p in bdir.iterdir() if p.is_dir()) if bdir.is_dir() else []
    for p in olds[:-20]:
        shutil.rmtree(p, ignore_errors=True)


def do_restore(bdir):
    bdir = Path(bdir).expanduser()
    man = load_json(bdir / "manifest.json", None)
    if not man:
        sys.exit("manifest.json がない: %s" % bdir)
    for rel, orig in man.items():
        src = bdir / rel
        if src.is_dir():
            shutil.rmtree(orig, ignore_errors=True)
            shutil.copytree(src, orig)
        else:
            shutil.copy2(src, orig)
        print("復元: %s" % orig)


def do_ack(ids):
    st = load_json(STATE_FILE, {}) or {}
    st.setdefault("acked", {})
    for i in ids:
        st["acked"][i] = now_iso()
    save_json(STATE_FILE, st)
    print("対処済みにしました: %s" % ", ".join(ids))


def check_rules():
    rules = load_rules()
    bad = 0
    samples = {
        "MODEL-RETIRED": ("model='claude-3-5-sonnet-20241022'", "claude-sonnet-4-6"),  # skill-care:ignore
        "MODEL-DEPRECATED": ("claude-sonnet-4-5", "claude-sonnet-4-6"),  # skill-care:ignore
        "MODEL-DATE-SUFFIX": ("claude-opus-5-5-20260401", "claude-opus-5-5"),  # skill-care:ignore
        "MODEL-OLD-GEN": ("claude-opus-4-8", "claude-opus-5-5"),  # skill-care:ignore
    }
    for p in rules.get("patterns", []):
        try:
            rx = re.compile(p["regex"])
        except re.error as e:
            print("NG %s: %s" % (p.get("id"), e))
            bad += 1
            continue
        for k in ("id", "severity", "regex", "message"):
            if k not in p:
                print("NG %s: %s がない" % (p.get("id"), k))
                bad += 1
        if p.get("severity") not in SEV_ORDER:
            print("NG %s: severity は error/warn/info" % p.get("id"))
            bad += 1
        s = samples.get(p["id"])
        if s and (not rx.search(s[0]) or rx.search(s[1])):
            print("NG %s: サンプル判定が想定外" % p["id"])
            bad += 1
    for h in rules.get("error_hints", []):
        try:
            re.compile(h["regex"])
        except re.error as e:
            print("NG hint %s: %s" % (h.get("id"), e))
            bad += 1
    print("OK: patterns %d / hints %d" % (len(rules.get("patterns", [])), len(rules.get("error_hints", []))) if not bad else "NG %d 件" % bad)
    return bad


def main():
    ap = argparse.ArgumentParser(description="skill-care 点検")
    ap.add_argument("paths", nargs="*", help="追加で点検するスキルのパス")
    ap.add_argument("--project", default=os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--record", action="store_true", help="点検日時と結果を記録（リマインド用）")
    ap.add_argument("--note", default="", help="--record と併用: 履歴に残すメモ")
    ap.add_argument("--errors-only", action="store_true")
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--no-mcp", action="store_true")
    ap.add_argument("--include-builtin", action="store_true", help="Anthropic 製スキル/プラグインも点検")
    ap.add_argument("--min-count", type=int, default=3)
    ap.add_argument("--max-items", type=int, default=40)
    ap.add_argument("--backup", nargs="+", metavar="FILE")
    ap.add_argument("--restore", metavar="BACKUP_DIR")
    ap.add_argument("--ack", nargs="+", metavar="SIG_ID")
    ap.add_argument("--check-rules", action="store_true")
    args = ap.parse_args()

    if args.backup:
        return do_backup(args.backup)
    if args.restore:
        return do_restore(args.restore)
    if args.ack:
        return do_ack(args.ack)
    if args.check_rules:
        sys.exit(1 if check_rules() else 0)

    r = build(args)
    if args.record:
        st = load_json(STATE_FILE, {}) or {}
        st["last_audit"] = r["generated_at"]
        st["last_counts"] = r["counts"]
        save_json(STATE_FILE, st)
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": r["generated_at"], "counts": r["counts"], "listing_tokens": r.get("listing_tokens"),
                                 "note": args.note[:300]}, ensure_ascii=False) + "\n")
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1, default=list))
    elif args.brief:
        c = r["counts"]
        print("skill-care: 🔴%d 🟡%d ⚪%d / 一覧コスト推定%sトークン / 未対処の繰り返しエラー%d種" % (
            c["error"], c["warn"], c["info"], r.get("listing_tokens", "-"),
            sum(1 for g in r["errors"] if g["count"] >= args.min_count)))
    else:
        print(to_markdown(r, args.max_items))


if __name__ == "__main__":
    main()
