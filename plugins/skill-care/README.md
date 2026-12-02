# skill-care — スキルの点検と自己改修

スキルを増やしていくと、説明文が長くなって毎ターンのコンテキストを圧迫したり、引退したモデル名・非推奨の接続方式など「古いやり方」が残って失敗の原因になったりします。
skill-care は、それを **点検 → 改善案 → 承認 → バックアップ → 適用 → 再点検** の流れで直し続けるための仕組みです。

## できること

| 仕組み | いつ動く | 内容 |
|---|---|---|
| 点検（audit） | 「スキルを点検して」と頼んだとき | スキル・CLAUDE.md・MCP設定・失敗ログを機械点検し、Claude が判断を加えて改善案を最大10件出す |
| 軽量化（slim） | 「軽くして」 | 一覧の常時コスト・本文サイズ・CLAUDE.md 行数を測り、削減効果の大きい順に提案 |
| 失敗の記録（errors） | ツールが失敗するたび自動 | 失敗を要約して記録（秘密情報は伏せ字）。同じ失敗が3回で原因と対策を提案 |
| 最新化（refresh） | 「最新情報を取り込んで」/ ルールが古くなったとき | 公式ドキュメント → 手元の CLI → X の順に調べ、出典付きで点検ルールを更新。X 由来の未確認情報は「観察中」に置く |
| リマインド | セッション開始時（必要なときだけ） | 前回点検から7日・繰り返す失敗・ルールが古い、のどれかで1行だけ知らせる（1日1回まで） |

承認なしにファイルを書き換えることはありません。設定ファイルの秘密情報は表示しません。

## 導入（Claude Code）

```bash
claude plugin marketplace add tami784/1-
claude plugin install skill-care@tami784-tools
```

セッション内なら `/plugin marketplace add tami784/1-` → `/plugin install skill-care@tami784-tools`。
必要なもの: `python3`（標準ライブラリのみ使用）。

## 使い方

話しかけるだけで使えます。

- 「スキルを点検して」 … audit
- 「スキルを軽くしたい」「トークン使用量を減らして」 … slim
- 「同じエラーが多い」 … errors
- 「最新のやり方を取り込んで」 … refresh

コマンドで呼ぶなら `/skill-care:skill-care audit`（`slim` / `errors` / `refresh`）。

あわせて Claude Code 標準の `/skill-doctor`（スキルごとのコストと使用回数）、`/context`、`/doctor` を使うと、「使っていない × 重い」スキルが分かります。

## claude.ai（Claude アプリ）で使う

`skills/skill-care` フォルダを zip にして、claude.ai のスキル設定からアップロードできます（frontmatter は claude.ai 互換にしてあります）。
ただしフック（失敗の自動記録・リマインド）は Claude Code でのみ動きます。

## 記録の保存先

`~/.claude/skill-care/`

- `errors.jsonl` 失敗ログ（512KB を超えたら直近1,000件だけ残す）
- `state.json` / `history.jsonl` 点検日時と結果
- `backups/` 変更前のバックアップ（直近20回分）
- `rules.local.json` / `knowledge.local.md` refresh で追加した個人用ルール

外部には何も送信しません。

## 構成

```
skills/skill-care/
  SKILL.md              入口（モード選択と守ること。約40行）
  references/           モード別の手順（必要なときだけ読まれる）
  knowledge/latest.md   判断基準にする最新知識（日付・出典付き）
  rules/rules.json      古い書き方の検出ルール（正規表現・出典・信頼度）
  scripts/audit.py      点検スクリプト
  scripts/errlog.py     失敗記録フック（PostToolUseFailure・非同期）
  scripts/nudge.py      リマインドフック（SessionStart）
hooks/hooks.json
tests/                  python3 -m unittest discover -s plugins/skill-care/tests
```

## 制限

- Edit の置換文字列不一致や権限拒否など、実行前に弾かれた操作はフックに記録されないことがあります。
- X はログインが必要で直接読めないことが多いため、検索結果と公式ページで裏付けを取ります。
- クラウドのセッションはコンテナが毎回作り直されるため、失敗ログが残りません（点検・最新化は使えます）。
