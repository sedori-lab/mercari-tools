// せどり帳 判定パネル（メルカリ商品ページ用）
// 見るだけの拡張です。購入・いいね・コメントなどのボタンには一切触りません。
// ページの文字を読み、計算結果をページの右下に出すだけで、外部への送信もしません。
(() => {
  "use strict";

  const MIN_PROFIT = 3000;          // 基準利益。下げない前提なので入力欄は作らない
  const BUY_LIMIT = 4999;           // 仕入れ条件（5,000円未満）
  const SHIPPING_CHOICES = [750, 850];
  const ITEM_PATH = /^\/item\/(m\d+)/;
  const PANEL_ID = "sedori-cho-panel";

  /* ---------- 計算（アプリの lib.js と同じ式。小数は切り捨て） ---------- */
  const net = (resale) => Math.floor((resale * 85) / 100);
  const profit = (resale, buy, ship) => net(resale) - buy - ship;
  const maxBuy = (resale, ship) => net(resale) - ship - MIN_PROFIT;
  function needResale(buy, ship) {
    const target = buy + ship + MIN_PROFIT;
    let r = Math.ceil((target * 100) / 85);
    while (net(r) < target) r += 1;
    while (r > 0 && net(r - 1) >= target) r -= 1;
    return r;
  }
  function toInt(v) {
    const s = String(v == null ? "" : v)
      .replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
      .replace(/[^\d]/g, "")
      .slice(0, 9);
    return s ? parseInt(s, 10) : 0;
  }
  const yen = (n) => `${Math.trunc(n).toLocaleString("ja-JP")}円`;
  const signedYen = (n) => (n < 0 ? `−${yen(-n)}` : yen(n));

  /* ---------- 保存（chrome.storage が使えない環境でも動かす） ---------- */
  const storage = {
    get(keys) {
      return new Promise((resolve) => {
        try { chrome.storage.local.get(keys, (v) => resolve(v || {})); } catch (e) { resolve({}); }
      });
    },
    set(obj) { try { chrome.storage.local.set(obj); } catch (e) { /* 保存できなくても表示は続ける */ } },
  };

  /* ---------- ページから読む（商品の詳細欄の中だけを見る） ---------- */
  // 以前は本文全体を見ていたため、下の「関連商品」の文言で誤って警告が出ていた。
  const q = (root, id) => root.querySelector(`[data-testid="${id}"]`);
  const text = (node) => (node ? node.textContent.replace(/\s+/g, " ").trim() : "");

  function readItem(itemId) {
    const box = document.querySelector('[data-testid="item-detail-container"]');
    if (!box) return null;
    const name = text(q(box, "name")).replace(/^商品名\s*/, "");
    const priceText = text(q(box, "price"));
    const price = toInt(priceText);
    if (!name || !price) return null;

    const buttonText = text(q(box, "checkout-button") || document.querySelector('[data-testid="checkout-button"]'));
    let state = "unknown";
    if (/入札/.test(buttonText) || /現在/.test(priceText)) state = "auction";
    else if (/売り切れ/.test(buttonText)) state = "sold";
    else if (/購入手続き/.test(buttonText)) state = "on_sale";

    // 状態欄には説明文（例「細かな使用感・傷・汚れはあるが、目立たない」）も入るので、決まった名前だけを取り出す
    const rawCondition = text(q(box, "商品の状態")).replace(/^商品の状態\s*/, "");
    const condition = CONDITIONS.find((c) => rawCondition.startsWith(c)) || rawCondition;
    const payer = text(q(box, "配送料の負担")).replace(/^配送料の負担\s*/, "");
    const description = text(q(box, "description"));

    let age = "";
    for (const node of box.querySelectorAll("p, span, div")) {
      if (node.childElementCount) continue;
      const t = text(node);
      if (/^(\d+\s*(秒|分|時間|日|か月|ヶ月|年)前|半年以上前)$/.test(t)) { age = t; break; }
    }

    const og = document.querySelector('meta[property="og:image"]');
    const image = og && /^https:\/\/static\.mercdn\.net\//.test(og.content) ? og.content : "";
    return { id: itemId, url: `https://jp.mercari.com/item/${itemId}`, name, price, state, condition, payer, description, age, image };
  }

  // 「シミなし」「目立った汚れはありません」のような否定は警告にしない
  function mentions(body, word) {
    let from = 0;
    while (true) {
      const i = body.indexOf(word, from);
      if (i < 0) return false;
      const after = body.slice(i + word.length, i + word.length + 6);
      const before = body.slice(Math.max(0, i - 3), i);
      if (!/^(は|も)?(なし|無し|ない|無い|ありません|ございません)/.test(after) && !/目立った$/.test(before)) return true;
      from = i + word.length;
    }
  }

  const CONDITIONS = ["新品、未使用", "未使用に近い", "目立った傷や汚れなし", "やや傷や汚れあり", "傷や汚れあり", "全体的に状態が悪い"];
  const BAD_WORDS = ["ジャンク", "破れ", "破損", "加水分解", "ベタつき", "剥がれ", "欠品", "穴あき"];
  const CARE_WORDS = ["シミ", "汚れ", "補修", "リペア", "毛玉", "色褪せ", "日焼け", "ほつれ", "黄ばみ", "ダメージ"];
  const OFF_TARGET = ["キッズ", "レディース", "子供", "ジュニア"];
  const KIDS_SIZE = /(?<![0-9.,¥￥])(?<!ダウン)(?<!down)(?:[89]0|1[0-5]0)(?:cm|センチ)?(?![0-9%s'’年.,])/;

  function warningsFor(item) {
    const out = [];
    if (item.state === "sold") out.push(["bad", "売り切れです"]);
    if (item.state === "auction") out.push(["bad", "オークション形式です（対象外）"]);
    if (item.state === "unknown") out.push(["care", "販売中かどうか読み取れませんでした。ページで確認してください"]);
    if (item.price > BUY_LIMIT) out.push(["bad", `${yen(BUY_LIMIT)}を超えています（仕入れ条件外）`]);
    if (/着払い|購入者負担/.test(item.payer)) out.push(["bad", "送料が着払いです"]);
    if (/やや傷や汚れあり/.test(item.condition)) out.push(["care", `状態: ${item.condition}`]);
    else if (/傷や汚れあり|全体的に状態が悪い/.test(item.condition)) out.push(["bad", `状態: ${item.condition}`]);
    const title = item.name;
    const hitOff = OFF_TARGET.filter((w) => title.includes(w));
    if (hitOff.length) out.push(["care", `商品名に「${hitOff.join("・")}」`]);
    // 「キッズ」と書かずに子どものサイズ（80〜150）だけ書く出品がある（watcher.py の KIDS_SIZE と同じ条件）
    const kids = title.normalize("NFKC").toLowerCase().match(KIDS_SIZE);
    if (kids && !hitOff.length) out.push(["care", `商品名に「${kids[0]}」。子どものサイズかもしれません`]);
    const bad = BAD_WORDS.filter((w) => mentions(item.description, w));
    if (bad.length) out.push(["bad", `説明に「${bad.join("・")}」`]);
    const care = CARE_WORDS.filter((w) => mentions(item.description, w));
    if (care.length) out.push(["care", `説明に「${care.join("・")}」。写真で確認`]);
    if (/値下げ|値引き|お値段交渉|価格交渉/.test(item.description) && !/値下げ(不可|できません|はしません)|値引き(不可|できません)/.test(item.description)) {
      out.push(["info", "説明に値下げ・交渉OKの記載あり"]);
    }
    if (/半年以上前|\d+\s*年前/.test(item.age) || (/(\d+)\s*(か月|ヶ月)前/.test(item.age) && toInt(item.age) >= 3)) {
      out.push(["care", `出品から${item.age.replace(/前$/, "")}。値下げ交渉の余地あり`]);
    }
    return out;
  }

  /* ---------- 表示（Shadow DOM でメルカリ側の CSS と混ざらないようにする） ---------- */
  const CSS = `
:host { all: initial; }
* { box-sizing: border-box; }
.p { position: fixed; right: 16px; bottom: 16px; z-index: 2147483000; width: 300px; max-height: calc(100vh - 32px); overflow: auto;
  background: #fffdf8; color: #1d1c1a; border: 1px solid #dcd7cc; border-radius: 8px;
  font: 14px/1.5 system-ui, -apple-system, "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif; font-variant-numeric: tabular-nums; }
@media (prefers-color-scheme: dark) {
  .p { background: #211f1c; color: #eeebe4; border-color: #3a3732; }
  .muted, .foot { color: #a39e94 !important; } .good { color: #74c497 !important; } .short, .bad { color: #e7946a !important; }
  input, .seg button { background: #2a2824 !important; color: #eeebe4 !important; border-color: #3a3732 !important; }
  .seg button[aria-pressed="true"], .btn { background: #eeebe4 !important; color: #1d1c1a !important; }
  .btn.sub { background: transparent !important; color: #eeebe4 !important; border-color: #3a3732 !important; }
  .row { border-color: #3a3732 !important; }
}
.head { display: flex; align-items: center; gap: 8px; padding: 10px 12px; cursor: pointer; user-select: none; }
.head b { font-size: 14px; }
.state { font-size: 12px; color: #6b675f; }
.state.bad { color: #a2461f; font-weight: 600; }
.fold { margin-left: auto; border: 0; background: transparent; color: inherit; font: inherit; font-size: 13px; cursor: pointer; min-height: 32px; padding: 0 4px; text-decoration: underline; }
.body { padding: 0 12px 12px; }
.p.closed .body { display: none; }
.row { border-top: 1px solid #dcd7cc; padding-top: 10px; margin-top: 10px; }
.kv { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; align-items: baseline; }
.kv .v { font-weight: 600; text-align: right; }
.big { font-size: 22px; font-weight: 700; }
.muted { color: #6b675f; font-size: 12px; }
.good { color: #1e6b45; } .short, .bad { color: #a2461f; }
label { display: block; font-size: 12px; color: inherit; margin-bottom: 4px; }
input { width: 100%; height: 40px; padding: 0 10px; font: inherit; font-size: 16px; border: 1px solid #dcd7cc; border-radius: 8px; background: #fff; color: #1d1c1a; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.seg { display: flex; }
.seg button { flex: 1; height: 40px; font: inherit; border: 1px solid #dcd7cc; background: #fff; color: #1d1c1a; cursor: pointer; }
.seg button:first-child { border-radius: 8px 0 0 8px; } .seg button:last-child { border-radius: 0 8px 8px 0; border-left: 0; }
.seg button[aria-pressed="true"] { background: #1d1c1a; color: #fff; border-color: #1d1c1a; font-weight: 600; }
ul { list-style: none; margin: 0; padding: 0; }
li { padding: 3px 0 3px 12px; position: relative; font-size: 13px; }
li::before { content: ""; position: absolute; left: 0; top: 11px; width: 6px; height: 6px; border-radius: 1px; background: currentColor; }
li.care { color: inherit; } li.care::before { background: #8c6d1f; }
li.info { color: inherit; } li.info::before { background: #1e6b45; }
.acts { display: grid; grid-template-columns: 1fr auto; gap: 8px; margin-top: 12px; }
.btn { height: 40px; border: 1px solid #1d1c1a; border-radius: 8px; background: #1d1c1a; color: #fff; font: inherit; font-weight: 600; cursor: pointer; padding: 0 12px; }
.btn.sub { background: transparent; color: #1d1c1a; border-color: #dcd7cc; font-weight: 400; }
.foot { margin-top: 8px; font-size: 11px; color: #6b675f; }
button:focus-visible, input:focus-visible { outline: 2px solid #1d4f8a; outline-offset: 2px; }
`;

  function h(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) node.append(kid);
    return node;
  }

  const STATE_LABEL = { on_sale: "販売中", sold: "売り切れ", auction: "オークション", unknown: "状態不明" };

  let host = null;
  let root = null;
  let prefs = { ship: 750, closed: false };

  function removePanel() {
    if (host) host.remove();
    host = null;
    root = null;
  }

  async function renderPanel(item) {
    const saved = await storage.get(["ship", "closed", `resale:${item.id}`]);
    prefs.ship = SHIPPING_CHOICES.includes(Number(saved.ship)) ? Number(saved.ship) : 750;
    prefs.closed = Boolean(saved.closed);
    let resale = toInt(saved[`resale:${item.id}`]);

    if (!host) {
      host = document.createElement("div");
      host.id = PANEL_ID;
      root = host.attachShadow({ mode: "open" });
      document.documentElement.append(host);
    }

    const warnings = warningsFor(item);
    const stateBad = item.state !== "on_sale";
    const result = h("div", { class: "row", "aria-live": "polite" });
    const resaleInput = h("input", { id: "resale", inputmode: "numeric", autocomplete: "off", placeholder: "例 9000", value: resale ? String(resale) : "" });
    const seg = h("div", { class: "seg", role: "group", "aria-label": "送料" });
    const copyBtn = h("button", { class: "btn", type: "button" }, "候補にコピー");

    function drawResult() {
      const ship = prefs.ship;
      const kids = [];
      const need = needResale(item.price, ship);
      if (resale > 0) {
        const p = profit(resale, item.price, ship);
        const ok = p >= MIN_PROFIT;
        kids.push(h("div", { class: "kv" },
          h("span", {}, "利益"), h("span", { class: `v big ${ok ? "good" : "short"}` }, signedYen(p))));
        kids.push(h("div", { class: ok ? "good" : "short" }, ok
          ? `基準（${yen(MIN_PROFIT)}）をクリア`
          : `基準まであと${yen(MIN_PROFIT - p)}。${maxBuy(resale, ship) > 0 ? `${yen(maxBuy(resale, ship))}以下で買えればクリア` : "この売値では届きません"}`));
      } else {
        kids.push(h("div", { class: "muted" }, "見込み売値を入れると利益が出ます"));
      }
      kids.push(h("div", { class: "kv", style: "margin-top:6px" },
        h("span", {}, "必要な売値"), h("span", { class: "v" }, `${yen(need)}以上`)));
      result.replaceChildren(...kids);
      seg.replaceChildren(...SHIPPING_CHOICES.map((s) => h("button", {
        type: "button", "aria-pressed": String(s === ship),
        onclick: () => { prefs.ship = s; storage.set({ ship: s }); drawResult(); },
      }, yen(s))));
    }

    resaleInput.addEventListener("input", () => {
      resale = toInt(resaleInput.value);
      storage.set({ [`resale:${item.id}`]: resale || "" });
      drawResult();
    });

    copyBtn.addEventListener("click", async () => {
      const note = [item.condition && `状態: ${item.condition}`, item.age && `出品: ${item.age}`].filter(Boolean).join(" / ");
      const payload = { url: item.url, title: item.name, price: item.price, resale: resale || undefined, shipping: prefs.ship, image: item.image || undefined, note };
      const ok = await copyText(JSON.stringify(payload));
      copyBtn.textContent = ok ? "コピーしました" : "コピーできませんでした";
      setTimeout(() => { copyBtn.textContent = "候補にコピー"; }, 1600);
    });

    const panel = h("section", { class: `p${prefs.closed ? " closed" : ""}`, "aria-label": "せどり判定" },
      h("div", { class: "head", onclick: (e) => { if (e.target.closest(".fold")) return; toggle(); } },
        h("b", {}, "せどり判定"),
        h("span", { class: `state${stateBad ? " bad" : ""}` }, STATE_LABEL[item.state]),
        h("button", { class: "fold", type: "button", "aria-expanded": String(!prefs.closed), onclick: () => toggle() }, prefs.closed ? "開く" : "たたむ")),
      h("div", { class: "body" },
        h("div", { class: "kv" }, h("span", {}, "仕入（この商品）"), h("span", { class: "v" }, yen(item.price))),
        h("div", { class: "two", style: "margin-top:8px" },
          h("div", {}, h("label", { for: "resale" }, "見込み売値"), resaleInput),
          h("div", {}, h("label", {}, "送料"), seg)),
        result,
        warnings.length
          ? h("div", { class: "row" }, h("ul", {}, warnings.map(([lv, msg]) => h("li", { class: lv }, msg))))
          : h("div", { class: "row muted" }, "商品説明に気になる言葉はありませんでした。写真は必ず確認してください。"),
        h("div", { class: "acts" }, copyBtn, h("button", { class: "btn sub", type: "button", onclick: () => scan(true) }, "読み直す")),
        h("div", { class: "foot" }, `利益 = 売値×0.85 − 仕入 − 送料。基準 ${yen(MIN_PROFIT)}。「候補にコピー」した内容は、せどり帳アプリの「自分で追加」のURL欄に貼り付けます。`)));

    function toggle() {
      prefs.closed = !panel.classList.contains("closed");
      panel.classList.toggle("closed", prefs.closed);
      const b = panel.querySelector(".fold");
      b.textContent = prefs.closed ? "開く" : "たたむ";
      b.setAttribute("aria-expanded", String(!prefs.closed));
      storage.set({ closed: prefs.closed });
    }

    root.replaceChildren(h("style", {}, CSS), panel);
    drawResult();
  }

  async function copyText(s) {
    try { await navigator.clipboard.writeText(s); return true; } catch (e) { /* 下の方法を試す */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = s;
      ta.style.cssText = "position:fixed;left:-9999px;top:0";
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  /* ---------- ページの切り替えを見張る ---------- */
  // メルカリは画面を再読み込みせずに商品を切り替えるため、URL の変化を見て出し直す。
  let currentUrl = "";
  let scanToken = 0;
  let lastName = "";

  function scan(force) {
    const m = location.pathname.match(ITEM_PATH);
    if (!m) { removePanel(); lastName = ""; return; }
    const token = ++scanToken;
    const started = Date.now();
    const prevName = force ? "" : lastName;
    const tryRead = () => {
      if (token !== scanToken) return true;           // もっと新しい切り替えが始まった
      const item = readItem(m[1]);
      if (!item) return false;
      // 前の商品の表示が残っている間は待つ（最大3秒）
      if (prevName && item.name === prevName && Date.now() - started < 3000) return false;
      lastName = item.name;
      renderPanel(item);
      return true;
    };
    if (tryRead()) return;
    const obs = new MutationObserver(() => { if (tryRead()) { obs.disconnect(); clearTimeout(timer); } });
    obs.observe(document.body, { childList: true, subtree: true, characterData: true });
    const timer = setTimeout(() => { obs.disconnect(); if (token === scanToken) tryRead(); }, 15000);
  }

  function onUrlMaybeChanged() {
    if (location.href === currentUrl) return;
    currentUrl = location.href;
    scan(false);
  }

  if (window.navigation && typeof window.navigation.addEventListener === "function") {
    window.navigation.addEventListener("navigatesuccess", onUrlMaybeChanged);
  }
  window.addEventListener("popstate", onUrlMaybeChanged);
  // 念のため: <title> の変化でも確かめる（軽い比較だけ）
  const titleWatcher = new MutationObserver(onUrlMaybeChanged);
  titleWatcher.observe(document.head || document.documentElement, { childList: true, subtree: true, characterData: true });
  onUrlMaybeChanged();
})();
