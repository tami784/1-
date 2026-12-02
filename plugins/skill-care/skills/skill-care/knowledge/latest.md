# 最新知識（判断基準）

最終確認: 2026-11-26 / Claude Code 2.1.332 / 信頼度 A=公式 B=手元で確認 C=未確認

## スキル（A: code.claude.com/docs/en/skills）

- 一覧（name+description）は呼ばれなくても毎ターン読み込まれる。予算はコンテキストの約1%。超えると使用頻度の低いスキルから説明が省かれる（名前は残る）。
- 1スキルあたり description+when_to_use は1,536字で切り捨て（`skillListingMaxDescChars`）。予算は `skillListingBudgetFraction` で調整。
- `skillOverrides`: `on` / `name-only` / `user-invocable-only` / `off`。SKILL.md を触らずに止められる。プラグインのスキルには効かない。
- 本文は呼び出し後ずっとコンテキストに残る。SKILL.md は500行以内、詳細は別ファイルへ。スクリプトは実行されるだけで読み込まれない。
- 要約(compact)後は各スキル先頭5,000トークン（合計25,000）だけ再添付される → 重要な指示は冒頭に。
- `` !`cmd` `` の動的挿入は失敗するとスキル呼び出し全体が中断 → `|| true`。
- frontmatter（Claude Code）: name, description, when_to_use, argument-hint, arguments, disable-model-invocation, user-invocable, allowed-tools, disallowed-tools, model, effort, context(fork), agent, background, hooks, paths, shell, metadata, license, compatibility。
- claude.ai アップロード / Skills API で許可されるのは name, description, license, compatibility, metadata, allowed-tools のみ（他はエラー）。
- 置換変数: `${CLAUDE_SKILL_DIR}` `${CLAUDE_PROJECT_DIR}` `${CLAUDE_SESSION_ID}` `${CLAUDE_EFFORT}` `$ARGUMENTS`、プラグインは `${CLAUDE_PLUGIN_ROOT}` `${CLAUDE_PLUGIN_DATA}`。
- 置き場所: 個人 `~/.claude/skills/`、プロジェクト `.claude/skills/`、ネスト、プラグイン（`/プラグイン名:スキル名`）、claude.ai 同期。同名は 企業 > 個人 > プロジェクト。
- フォルダ名を `synced` にしない。`.claude/commands/` は旧方式（まだ動く）。

## 使用量の見える化（A）

- `/skill-doctor`（v2.1.252+）: スキルごとのコンテキストコストと使用回数。未使用スキル・最近使っていないプラグインを表示。`-p` ならテキスト出力。Remote Control 経由では使えない。
- `/doctor`: 未使用のスキル・MCP・プラグインとそのコスト。`/context`: 何が容量を使っているか。`/usage`: 使用量の内訳と改善案（`f` で一部自動修正）。
- `claude plugin details <名前>`: プラグインの構成と推定トークンコスト。`claude plugin validate [--strict] [--json]`。`claude plugin eval`: 評価ケースの実行。

## フック（A: code.claude.com/docs/en/hooks）

- 主なイベント: SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure, Stop, SubagentStop, PreCompact, PostCompact, SessionEnd ほか全34種。
- PostToolUseFailure: 実行を始めたツールが失敗したとき（MCP のエラー結果を含む）。実行前の拒否（権限・入力形式・不明なツール）では発火しない。入力に error, is_interrupt, duration_ms, mcp_server。
- `async: true` で非同期実行。`if` で条件指定（例 `"Bash(git *)"`）。種類: command / http / mcp_tool / prompt / agent。
- SessionStart の標準出力は Claude のコンテキストに入る（matcher: startup / resume / clear / compact / fork）。additionalContext 等は1万字まで。

## MCP（A: code.claude.com/docs/en/mcp）

- SSE は非推奨 → HTTP（`"type": "http"`、`streamable-http` も可）。
- ツール検索（遅延読み込み）が既定でオン。`ENABLE_TOOL_SEARCH=false` で全部先読み＝重い。`auto` / `auto:N` も可。
- `alwaysLoad: true` は常時コスト。出力上限 `MAX_MCP_OUTPUT_TOKENS`（既定25,000）。
- `.mcp.json` は `${VAR}` / `${VAR:-既定値}` で環境変数を参照。未設定だと文字列のまま。
- 使わないサーバーは `/mcp` で無効化。CLI で済むなら CLI の方が軽い。

## コスト削減（A: code.claude.com/docs/en/costs）

- CLAUDE.md は200行以内。手順はスキルへ。
- 無関係な作業の間は `/clear`。重い出力（テスト・ログ）はサブエージェントかフックで前処理。
- 思考量は `/effort` で調整。`MAX_THINKING_TOKENS` は固定予算モデルのみ有効。

## モデル（A: claude-api スキル、2026-11-03 時点）

- 現行: claude-opus-5-5（既定）, claude-sonnet-5-5, claude-haiku-5-5, claude-fable-5-2。日付サフィックスは付けない。
- 旧世代（動く）: claude-opus-5, claude-sonnet-5, claude-fable-5-1, claude-fable-5, claude-opus-4-8/4-7/4-6/4-5, claude-sonnet-4-6, claude-haiku-4-5。
- 非推奨: claude-sonnet-4-5（2026-11-30 引退）、claude-mythos-preview。
- 引退済み: claude-opus-4-1, claude-opus-4 / claude-sonnet-4, claude-3 系すべて, claude-2.x。
- API: `budget_tokens` は現行モデルで400 → `thinking: {type: "adaptive"}` + effort。temperature/top_p/top_k は API 2026-10-21 で400。

## 観察中（C: X・コミュニティ。ルールにはしない）

- v2.1.299 以降、20万トークン超のアイドル会話はキャッシュ切れ前に自動要約（/config の Idle compaction）。
- 重いスキルを `context: fork` にするとメインのキャッシュを汚さない（fork 自体は公式）。
- ccusage / context-mode などサードパーティ製の使用量可視化ツール。
