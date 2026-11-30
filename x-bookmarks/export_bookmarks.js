// X（旧Twitter）のブックマークを JSON ファイルに書き出すスクリプト
//
// 使い方（PCのブラウザ: Chrome / Edge / Safari など）
//   1. https://x.com/i/bookmarks を開く（ログインしたまま）
//   2. F12（Mac は ⌘+⌥+I）で開発者ツールを開き「Console（コンソール）」タブを選ぶ
//   3. このファイルの中身を全部コピーして貼り付け、Enter
//      ※ 初回は「allow pasting」と入力するよう求められることがあります
//   4. 自動で下までスクロールしながら集め、終わると x-bookmarks-日付.json がダウンロードされます
//
// 自分の画面に表示されている内容を読み取るだけで、X に何かを送信・変更することはありません。

(async () => {
  const MAX_IDLE_ROUNDS = 6;   // 新しいポストが見つからない状態が何回続いたら終了するか
  const WAIT_MS = 1500;        // スクロールごとの待ち時間
  const MAX_ITEMS = 2000;      // 念のための上限

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const items = new Map();

  const collect = () => {
    document.querySelectorAll('article[data-testid="tweet"]').forEach((article) => {
      const timeEl = article.querySelector("time");
      const link = timeEl && timeEl.closest("a");
      const href = link ? link.href : "";
      const m = href.match(/\/([^/]+)\/status\/(\d+)/);
      if (!m) return;
      const id = m[2];
      if (items.has(id)) return;

      const textEl = article.querySelector('[data-testid="tweetText"]');
      const userEl = article.querySelector('[data-testid="User-Name"]');
      const userLines = userEl ? userEl.innerText.split("\n").filter(Boolean) : [];
      const links = textEl
        ? [...textEl.querySelectorAll("a")]
            .map((a) => ({ text: a.innerText.trim(), href: a.href }))
            .filter((l) => l.href && !l.href.includes("/hashtag/"))
        : [];
      const card = article.querySelector('[data-testid="card.wrapper"] a');
      if (card) links.push({ text: card.innerText.trim().slice(0, 200), href: card.href });
      const media = [...article.querySelectorAll('img[src*="pbs.twimg.com/media"]')].map((img) => img.src);

      items.set(id, {
        id,
        url: `https://x.com/${m[1]}/status/${id}`,
        author_name: userLines[0] || "",
        author_handle: m[1],
        created_at: timeEl ? timeEl.getAttribute("datetime") : "",
        text: textEl ? textEl.innerText : "",
        links,
        media,
        truncated: !!article.querySelector('[data-testid="tweet-text-show-more-link"]'),
      });
    });
  };

  console.log("📥 ブックマークの収集を開始します…（タブはこのまま開いておいてください）");
  let idle = 0;
  while (idle < MAX_IDLE_ROUNDS && items.size < MAX_ITEMS) {
    const before = items.size;
    collect();
    window.scrollBy(0, window.innerHeight * 0.9);
    await sleep(WAIT_MS);
    collect();
    idle = items.size === before ? idle + 1 : 0;
    console.log(`  …${items.size} 件`);
  }

  const today = new Date().toISOString().slice(0, 10);
  const data = {
    source: "x-bookmarks-export",
    exported_at: new Date().toISOString(),
    count: items.size,
    items: [...items.values()],
  };
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `x-bookmarks-${today}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  console.log(`✅ ${items.size} 件を書き出しました: x-bookmarks-${today}.json`);
})();
