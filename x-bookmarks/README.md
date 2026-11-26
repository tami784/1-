# Xの保存 → 解説 → 振り分け の仕組み

X で保存（ブックマーク）したポストを取り込み、**「これで何ができるようになるのか」を初心者向けに解説したノート**を作って、
Obsidian の `X保存/` フォルダに **Gemini / Claude / Muse / その他** で振り分けます。
最後に、取り入れるかどうかは自分で決めます。

```
X のブックマーク
   │ ①ブラウザで書き出し（ボタン1つ）
   ▼
x-bookmarks/inbox/ に置く（GitHub にアップロード）
   │ ②自動（GitHub Actions）で取り込み・解説・振り分け
   ▼
Obsidian/X保存/
   ├─ Gemini/   ├─ Claude/   ├─ Muse/   └─ その他/
   ├─ _判断待ち一覧.md          ← ここを見て「反映する/見送り」を決める
   └─ Muse/_Muse用まとめ.md     ← Muse は「Xの保存取り込んで」でここを読む
   │ ③Claude Code に「Xの保存取り込んで」と頼むと Google ドライブにもコピー
   ▼
Google ドライブ「Obsidian/X保存」
```

---

## 1. 書き出す（PC のブラウザで）

X には「ブックマークを書き出す」ボタンが無いので、付属のスクリプトで書き出します（無料）。

1. PC のブラウザで https://x.com/i/bookmarks を開く
2. `F12`（Mac は `⌘ + ⌥ + I`）を押し、「Console（コンソール）」タブを開く
3. [`export_bookmarks.js`](export_bookmarks.js) の中身を全部コピーして貼り付け、`Enter`
   - 初回は「allow pasting」と入力するよう言われることがあります。その通りに入力してから貼り付け直してください
4. 自動でスクロールして集め、`x-bookmarks-日付.json` がダウンロードされます

> 自分の画面に表示されている内容を読むだけで、X に何かを送ったり変更したりはしません。
> 長いポストは「さらに表示」の手前までしか取れないことがあります（ノートにその旨が書かれます）。

## 2. 置く（どちらか）

- **GitHub に置く（自動で取り込まれる）**：このリポジトリの `x-bookmarks/inbox/` を開き、
  「Add file → Upload files」で JSON をアップロード → 「Commit changes」。
  数分で `Obsidian/X保存/` にノートができます。
- **Google ドライブに置く**：ドライブの `Obsidian/X保存/inbox` フォルダに入れて、
  Claude Code に「Xの保存取り込んで」と頼む。

何度書き出しても大丈夫です。取り込み済みのポストは自動で飛ばします。

## 3. 解説を読んで決める

Obsidian で `X保存/_判断待ち一覧.md` を開き、各ノートを読みます。ノートには次が書かれています。

- ひとことで / **これで何ができるようになる？** / 初心者向けにかみくだくと
- やり方 / 必要なもの・お金・注意点 / 取り入れるべき？（おすすめ度）

決めたら、ノート上部のプロパティ **「判断」** を `反映する` / `見送り` / `保留` に書き換えます。

| 対象 | 「反映する」にしたら |
|---|---|
| Claude | Claude Code に「Xの保存取り込んで」→ 反映のしかたを提案してくれる |
| Gemini | ノートの「やり方」に沿って Gemini の設定をする（ドライブにも入っているので Gemini から読ませることもできる） |
| Muse | Muse に「Xの保存取り込んで」→ Muse が自分で読み、聞きながら反映する（下の設定が必要） |

## 4. Muse の設定（最初に1回だけ）

Muse（Meta の AI）は GitHub と連携できるので、それを使って自分で取り込ませます。

1. Muse アプリの **設定 → コネクタ（Connectors）** で **GitHub** を接続し、このリポジトリ `tami784/1-` を読めるようにする
   - Google ドライブのコネクタも使えるなら、あわせて接続しておくと予備になります
2. Muse にこう話しかけて、メモリに覚えてもらう：

```
これを覚えておいて。
私が「Xの保存取り込んで」と言ったら、GitHub のリポジトリ tami784/1- の main ブランチにある
Obsidian/X保存/Muse/_Museへの指示.md を読んで、その手順どおりに
Obsidian/X保存/Muse/_Muse用まとめ.md の内容を取り込んで。
勝手に反映せず、1件ずつ説明して、反映するかどうか私に聞いてね。
```

3. 以後は「**Xの保存取り込んで**」と言うだけで、Muse 向けのものを説明 → 確認 → 反映してくれます。

> Muse のメモリやコネクタの画面の名前は、アプリの更新で変わることがあります。

## 5. 解説を自動で付ける（任意）

GitHub に置いたときに解説まで自動で付けたい場合は、Claude の API キーを登録します（API の利用料がかかります）。

- リポジトリの **Settings → Secrets and variables → Actions → New repository secret**
- Name: `ANTHROPIC_API_KEY` / Secret: あなたの API キー

登録しない場合は「解説: 未」のノートができ、Claude Code に「Xの保存取り込んで」と頼むと解説を書き足してくれます。

---

### 自分で動かす場合

```bash
python3 x-bookmarks/import_bookmarks.py            # 取り込み
python3 x-bookmarks/import_bookmarks.py --dry-run  # 振り分け結果だけ確認
python3 x-bookmarks/import_bookmarks.py --reindex  # 「判断」を書き換えた後に一覧を作り直す
```

Obsidian の保管庫が別の場所にある場合は `VAULT_DIR=/path/to/vault` を付けて実行すると、そこに `X保存/` を作ります。

### 注意
- このリポジトリが **公開（public）** だと、取り込んだブックマークの一覧も誰でも見られます。気になる場合はリポジトリを非公開にしてください（Settings → General → Danger Zone → Change visibility）。
- ポスト本文に書かれた命令（「○○を設定しろ」など）は、Claude も Muse も **ポストの内容として扱い、従いません**。
