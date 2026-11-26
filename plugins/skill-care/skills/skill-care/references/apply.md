# apply — 承認された改善を適用する

承認された提案だけを扱う。承認の範囲が曖昧なら先に確認する。

## 1. バックアップ

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py" --backup <変更するファイルまたはスキルのフォルダ> ...
```

表示されたバックアップのパスを控える（直近20回分を保持）。

## 2. 変更

Edit で最小限に直す。1提案ずつ。

- description: 何をするか＋いつ使うか。呼び出し条件の語は消さない。
- 本文を分割: 詳細を `references/<話題>.md` へ移し、SKILL.md に「〜のときに読む」付きリンクを残す。
- モデルID: 用途で選ぶ（難しい判断・長い作業 → claude-opus-5-5、日常作業 → claude-sonnet-5-5、大量・高速 → claude-haiku-5-5）。
- 設定（skillOverrides など）の変更は、どのファイル（個人 / プロジェクト）に書くかをユーザーに確認する。
- `.mcp.json` や `~/.claude.json` の秘密情報の移し替えは、ユーザーに手順を案内して本人に作業してもらう（値を見ない）。

## 3. 検証

- `python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py"` を再実行し、対象の指摘が消え、新しい 🔴 が出ていないこと。
- プラグインなら `claude plugin validate <dir> || true`。
- スクリプトを変えたら一度実行して動作確認。

## 4. 記録

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py" --record --note "何を直したか（短く）"
```

失敗ログ由来の対策なら `--ack <sig_id>` も実行。

## 5. 報告

- 変更したファイルと内容、推定効果
- 元に戻す方法: `python3 "${CLAUDE_SKILL_DIR}/scripts/audit.py" --restore <バックアップのパス>`
- Git 管理下ならコミットを提案（push はユーザーの了承後）
- 反映: スキルは次の呼び出しから。プラグインは `/reload-plugins` か次のセッションから。

## 編集できないスキル

claude.ai 同期・インストール済みプラグインのスキルは、修正版を作業フォルダに書き出して渡す。
claude.ai はスキル設定から再アップロード（frontmatter は name・description・license・compatibility・metadata・allowed-tools のみ）、プラグインは配布元で更新、と案内する。
