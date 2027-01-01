/* アプリ・ウィジェット共通の計算と表示の道具。
   watcher.py と同じ式を使う: 手取り = 売値 × 0.85（整数計算・切り捨て） */
(function (global) {
  "use strict";

  const MIN_PROFIT = 3000;
  const SHIPPING = 750;

  /** 全角数字・カンマ・「円」が混ざっていても整数にする。負の数は扱わない。 */
  function toInt(value, fallback = 0) {
    if (value === null || value === undefined || typeof value === "boolean") return fallback;
    if (typeof value === "number") return Number.isFinite(value) ? Math.max(0, Math.trunc(value)) : fallback;
    const half = String(value).replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0));
    const digits = half.replace(/[^\d]/g, "");
    if (!digits) return fallback;
    const n = parseInt(digits.slice(0, 9), 10); // 10億円以上は想定しない
    return Number.isFinite(n) ? n : fallback;
  }

  const net = (resale) => Math.floor((resale * 85) / 100);
  const profit = (resale, buy, shipping) => net(resale) - buy - shipping;
  const maxBuy = (resale, shipping, minProfit) => net(resale) - shipping - minProfit;

  /** 利益 minProfit を残すのに必要な最低売値。 */
  function needResale(buy, shipping, minProfit) {
    const need = buy + shipping + minProfit;
    if (need <= 0) return 0;
    let r = Math.ceil((need * 100) / 85);
    while (net(r) < need) r += 1;
    while (r > 0 && net(r - 1) >= need) r -= 1;
    return r;
  }

  const yen = (n) => `${Math.round(Number(n) || 0).toLocaleString("ja-JP")}円`;
  const signedYen = (n) => (n < 0 ? `−${yen(-n)}` : yen(n));

  function safeUrl(value, hosts) {
    try {
      const u = new URL(String(value || ""));
      if (u.protocol !== "https:") return "";
      if (!hosts.some((h) => u.hostname === h || u.hostname.endsWith(`.${h}`))) return "";
      return u.href;
    } catch (e) {
      return "";
    }
  }
  const itemUrl = (v) => safeUrl(v, ["jp.mercari.com"]);
  const imageUrl = (v) => safeUrl(v, ["static.mercdn.net"]);
  const searchUrl = (v) => {
    const u = itemUrl(v);
    return u && new URL(u).pathname === "/search" ? u : "";
  };

  /** DOM を組み立てる。文字は必ず textContent で入れるので、データに HTML が混ざっても安全。 */
  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, val] of Object.entries(attrs || {})) {
      if (val === null || val === undefined || val === false) continue;
      if (key === "class") node.className = val;
      else if (key === "text") node.textContent = val;
      else if (key.startsWith("on") && typeof val === "function") node.addEventListener(key.slice(2), val);
      else if (key === "dataset") Object.assign(node.dataset, val);
      else node.setAttribute(key, val === true ? "" : String(val));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const timeFmt = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  function when(iso) {
    const d = new Date(iso || "");
    return Number.isNaN(d.getTime()) ? "" : timeFmt.format(d);
  }
  function ago(iso, now = Date.now()) {
    const d = new Date(iso || "");
    if (Number.isNaN(d.getTime())) return "";
    const min = Math.floor((now - d.getTime()) / 60000);
    if (min < 1) return "たった今";
    if (min < 60) return `${min}分前`;
    const h = Math.floor(min / 60);
    if (h < 24) return `${h}時間前`;
    return `${Math.floor(h / 24)}日前`;
  }

  async function getJSON(path) {
    const res = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
    return res.json();
  }

  /** cards.json（新旧どちらの形式でも）を、計算済みの一覧にする。 */
  // checks: 新着チェックが商品ページで確かめた最新の状態（status.json の cards）。{ m123: { price, state, checked_at } }
  function normalizeCards(data, source = "data", checks = {}) {
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
    const minProfit = toInt(data && data.min_profit, MIN_PROFIT);
    return list
      .filter((c) => c && typeof c === "object" && itemUrl(c.url))
      .map((c) => {
        const listedPrice = toInt(c.price !== undefined ? c.price : c.buy);
        const m = String(c.url).match(/\/item\/(m\d+)/);
        const check = (m && checks && typeof checks === "object" && checks[m[1]]) || {};
        const live = check.state === "on_sale" && check.price !== null && check.price !== undefined;
        const price = live ? toInt(check.price) : listedPrice;
        const gone = c.state === "sold" || ["sold", "gone", "auction"].includes(check.state);
        const resale = toInt(c.resale);
        const shipping = toInt(c.shipping, SHIPPING);
        const p = profit(resale, price, shipping);
        return {
          id: String(c.id || c.url),
          title: String(c.title || "名前なし"),
          size: String(c.size || ""),
          url: itemUrl(c.url),
          image: imageUrl(c.image),
          price, resale, shipping, minProfit,
          profit: p,
          maxBuy: maxBuy(resale, shipping, minProfit),
          short: Math.max(0, minProfit - p),
          state: gone ? "sold" : (p >= minProfit ? "ok" : "wait"),
          listedPrice,
          checkedAt: String(check.checked_at || ""),
          listed: String(c.listed || ""),
          reason: String(c.reason || c.note || ""),
          refs: (Array.isArray(c.sold_refs) ? c.sold_refs : [])
            .filter((r) => r && itemUrl(r.url))
            .map((r) => ({ url: itemUrl(r.url), price: toInt(r.price), note: String(r.note || "") })),
          source,
        };
      })
      .sort((a, b) => (a.state === "sold") - (b.state === "sold") || b.profit - a.profit);
  }

  global.Sedori = {
    MIN_PROFIT, SHIPPING, toInt, net, profit, maxBuy, needResale, yen, signedYen,
    itemUrl, imageUrl, searchUrl, el, when, ago, getJSON, normalizeCards,
  };
})(window);
