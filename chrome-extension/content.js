(() => {
  const COMMISSION = 0.85; // 手数料10% + プロモ5%
  const DANGER_RULES = [
    { label: "オークション", level: "bad", words: ["オークション", "現在価格", "終了予定", "入札"] },
    { label: "着払い注意", level: "bad", words: ["着払い"] },
    { label: "状態リスク", level: "bad", words: ["傷や汚れあり", "全体的に状態が悪い", "ジャンク", "破損", "破れ", "加水分解", "剥げ", "欠品"] },
    { label: "要写真確認", level: "warn", words: ["シミ", "汚れ", "補修", "リペア", "穴", "毛玉", "色褪せ"] },
    { label: "滞留の可能性", level: "warn", words: ["半年以上前"] }
  ];

  function detectPrice() {
    const el = document.querySelector('[data-testid="price"]');
    const raw = el ? el.innerText : "";
    const m = (raw || "").match(/[\d,]+/);
    if (m) return parseInt(m[0].replace(/,/g, ""), 10);
    const bodyMatch = document.body.innerText.match(/[¥￥]\s*([\d,]{3,7})/);
    return bodyMatch ? parseInt(bodyMatch[1].replace(/,/g, ""), 10) : 0;
  }

  function detectWarnings() {
    const text = (document.body.innerText || "").slice(0, 18000);
    const hits = [];
    for (const rule of DANGER_RULES) {
      const matched = rule.words.filter((w) => text.includes(w));
      if (matched.length) {
        hits.push({ label: `${rule.label}: ${matched[0]}`, level: rule.level });
      }
    }
    return hits;
  }

  function createPanel() {
    if (document.getElementById("ms-sedori-panel")) return;
    const panel = document.createElement("div");
    panel.id = "ms-sedori-panel";
    panel.innerHTML = `
      <div id="ms-sedori-head">
        <strong>せどり判定パネル</strong>
        <button id="ms-sedori-toggle" title="折りたたむ">−</button>
      </div>
      <div id="ms-sedori-body">
        <div class="ms-row">
          <label class="ms-field">仕入価格(円)
            <input type="number" id="ms-buy" step="100" value="0">
          </label>
          <label class="ms-field">想定売値(円)
            <input type="number" id="ms-resale" step="100" value="10000">
          </label>
        </div>
        <div class="ms-row">
          <label class="ms-field">送料目安
            <select id="ms-ship">
              <option value="750" selected>750円</option>
              <option value="850">850円</option>
            </select>
          </label>
          <label class="ms-field">目標利益
            <input type="number" id="ms-min" step="100" value="3000">
          </label>
        </div>
        <div class="ms-metrics" id="ms-metrics"></div>
        <div class="ms-badges" id="ms-badges"></div>
        <div class="ms-actions">
          <button class="ms-btn sec" id="ms-rescan" type="button">再読込</button>
          <button class="ms-btn" id="ms-copy" type="button">カードJSONコピー</button>
        </div>
      </div>
    `;
    document.body.appendChild(panel);

    const buyEl = panel.querySelector("#ms-buy");
    const resaleEl = panel.querySelector("#ms-resale");
    const shipEl = panel.querySelector("#ms-ship");
    const minEl = panel.querySelector("#ms-min");
    const metricsEl = panel.querySelector("#ms-metrics");
    const badgesEl = panel.querySelector("#ms-badges");
    const toggleBtn = panel.querySelector("#ms-sedori-toggle");

    panel.querySelector("#ms-sedori-head").addEventListener("click", () => {
      panel.classList.toggle("collapsed");
      toggleBtn.textContent = panel.classList.contains("collapsed") ? "+" : "−";
    });

    function render() {
      const buy = Number(buyEl.value) || 0;
      const resale = Number(resaleEl.value) || 0;
      const ship = Number(shipEl.value) || 750;
      const min = Number(minEl.value) || 3000;
      const net = Math.floor(resale * COMMISSION);
      const profit = net - buy - ship;
      const maxBuy = net - ship - min;
      const cls = profit >= min ? "ms-good" : profit >= min - 1000 ? "ms-warn" : "ms-bad";
      const verdict = profit >= min ? "買い圏" : profit >= min - 1000 ? "要交渉" : "見送り";

      metricsEl.innerHTML = `
        <span>想定利益</span><span class="ms-val ${cls}">¥${profit.toLocaleString()}</span>
        <span>目標上限</span><span class="ms-val">¥${maxBuy.toLocaleString()}以下</span>
        <span>判定</span><span class="ms-val ${cls}">${verdict}</span>
      `;
    }

    function scan() {
      const p = detectPrice();
      if (p > 0) buyEl.value = String(p);
      const hits = detectWarnings();
      if (p >= 5000) hits.unshift({ label: "5,000円以上", level: "warn" });
      if (!hits.length) {
        badgesEl.innerHTML = '<span class="ms-badge ok">危険ワードなし</span>';
      } else {
        badgesEl.innerHTML = hits
          .map((h) => `<span class="ms-badge ${h.level === "warn" ? "warn" : ""}">${h.label}</span>`)
          .join("");
      }
      render();
    }

    [buyEl, resaleEl, shipEl, minEl].forEach((el) => el.addEventListener("input", render));
    panel.querySelector("#ms-rescan").addEventListener("click", scan);
    panel.querySelector("#ms-copy").addEventListener("click", () => {
      const h1 = document.querySelector("h1");
      const img = document.querySelector('meta[property="og:image"]');
      const payload = {
        title: (h1 ? h1.innerText : document.title).trim(),
        url: location.href.split("?")[0],
        image: img ? img.content : "",
        buy: Number(buyEl.value) || 0,
        resale: Number(resaleEl.value) || 0,
        shipping: Number(shipEl.value) || 750,
        status: "判断待ち",
        note: ""
      };
      navigator.clipboard.writeText(JSON.stringify(payload, null, 2)).then(() => {
        const btn = panel.querySelector("#ms-copy");
        const old = btn.textContent;
        btn.textContent = "コピー完了";
        setTimeout(() => (btn.textContent = old), 1400);
      });
    });

    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      chrome.storage.local.get(["resale", "ship", "min"], (v) => {
        if (v.resale) resaleEl.value = v.resale;
        if (v.ship) shipEl.value = v.ship;
        if (v.min) minEl.value = v.min;
        scan();
      });
      [resaleEl, shipEl, minEl].forEach((el) => {
        el.addEventListener("change", () => {
          chrome.storage.local.set({
            resale: resaleEl.value,
            ship: shipEl.value,
            min: minEl.value
          });
        });
      });
    } else {
      scan();
    }
  }

  let lastUrl = location.href;
  setTimeout(createPanel, 1200);
  setInterval(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      const old = document.getElementById("ms-sedori-panel");
      if (old) old.remove();
      setTimeout(createPanel, 1200);
    }
  }, 1500);
})();
