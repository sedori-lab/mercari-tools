// せどり帳ウィジェット（iPhone の「Scriptable」アプリ用）
//
// 使い方
//  1. App Store で「Scriptable」（無料）を入れる
//  2. Scriptable を開き、右上の「＋」で新しいスクリプトを作り、このファイルの中身を全部貼り付ける
//  3. ホーム画面を長押し →「＋」→ Scriptable → 小 / 中 / ロック画面 のどれかを置く
//  4. 置いたウィジェットを長押し →「ウィジェットを編集」→ Script にこのスクリプトを選ぶ
//  タップするとアプリ（せどり帳）が開きます。
//
// 読むのは公開中の widget.json だけです。メルカリには接続しません。

const BASE = "https://sedori-lab.github.io/mercari-tools/";
const DATA_URL = BASE + "widget.json";
const STALE_HOURS = 8; // これより古ければ「要確認」と出す

const C = {
  bg: Color.dynamic(new Color("#fffdf8"), new Color("#211f1c")),
  ink: Color.dynamic(new Color("#1d1c1a"), new Color("#eeebe4")),
  muted: Color.dynamic(new Color("#6b675f"), new Color("#a39e94")),
  good: Color.dynamic(new Color("#1e6b45"), new Color("#74c497")),
  short: Color.dynamic(new Color("#a2461f"), new Color("#e7946a")),
};

const yen = (n) => `${Math.trunc(Number(n) || 0).toLocaleString("ja-JP")}円`;

function ago(iso) {
  const t = new Date(iso).getTime();
  if (!t) return "";
  const min = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (min < 1) return "今";
  if (min < 60) return `${min}分前`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h}時間前`;
  return `${Math.floor(h / 24)}日前`;
}

async function loadData() {
  const fm = FileManager.local();
  const cache = fm.joinPath(fm.cacheDirectory(), "sedori-widget.json");
  try {
    const req = new Request(DATA_URL + "?t=" + Date.now());
    req.timeoutInterval = 15;
    const data = await req.loadJSON();
    fm.writeString(cache, JSON.stringify(data));
    return { data, offline: false };
  } catch (e) {
    // 電波が弱いときは前回の内容を出す
    if (fm.fileExists(cache)) return { data: JSON.parse(fm.readString(cache)), offline: true };
    return { data: null, offline: true };
  }
}

function text(stack, s, size, color, weight) {
  const t = stack.addText(String(s));
  t.font = weight === "bold" ? Font.boldSystemFont(size) : Font.systemFont(size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.7;
  return t;
}

async function build() {
  const family = config.widgetFamily || "medium";
  const { data, offline } = await loadData();
  const w = new ListWidget();
  w.backgroundColor = C.bg;
  w.url = BASE + "index.html#cards";
  w.refreshAfterDate = new Date(Date.now() + 30 * 60 * 1000);

  if (!data) {
    text(w, "せどり帳", 13, C.ink, "bold");
    w.addSpacer(4);
    text(w, "読み込めませんでした", 12, C.short);
    return w;
  }

  const c = data.candidates || { qualified: 0, waiting: 0, top: [] };
  const stale = !data.updated_at || Date.now() - new Date(data.updated_at).getTime() > STALE_HOURS * 3600 * 1000;
  const bad = !data.check_ok || stale;
  const when = data.updated_at ? `確認 ${ago(data.updated_at)}` : "未確認";
  const minProfit = data.min_profit || 3000;

  // ロック画面（長方形）: 1〜2行だけ
  if (family === "accessoryRectangular" || family === "accessoryInline") {
    text(w, `基準クリア ${c.qualified}件・待ち ${c.waiting}件`, 13, Color.white(), "bold");
    if (family === "accessoryRectangular") text(w, bad ? `${when}・要確認` : when, 11, Color.white());
    return w;
  }

  const head = w.addStack();
  head.centerAlignContent();
  text(head, "せどり帳", 12, C.ink, "bold");
  head.addSpacer();
  text(head, (bad ? `${when}・要確認` : when) + (offline ? "（前回）" : ""), 10, bad ? C.short : C.muted);

  w.addSpacer(6);
  const nums = w.addStack();
  const box = (label, value, color) => {
    const s = nums.addStack();
    s.layoutVertically();
    text(s, value, family === "small" ? 24 : 26, color, "bold");
    text(s, label, 10, C.muted);
  };
  box(`利益${yen(minProfit)}以上`, String(c.qualified), c.qualified ? C.good : C.ink);
  nums.addSpacer(family === "small" ? 12 : 20);
  box("値下げ待ち", String(c.waiting), C.ink);

  const top = (c.top || [])[0];
  if (top && family !== "small") {
    w.addSpacer(8);
    const row = w.addStack();
    row.centerAlignContent();
    if (top.image) {
      try {
        const img = await new Request(top.image).loadImage();
        const iv = row.addImage(img);
        iv.imageSize = new Size(40, 40);
        iv.cornerRadius = 6;
        row.addSpacer(8);
      } catch (e) { /* 画像が読めなくても文字は出す */ }
    }
    const col = row.addStack();
    col.layoutVertically();
    text(col, top.title, 12, C.ink, "bold");
    const gap = minProfit - Number(top.profit || 0);
    text(col, gap > 0 ? `${yen(top.price)}・あと${yen(gap)}（${yen(top.max_buy)}以下で達成）` : `${yen(top.price)}・利益 ${yen(top.profit)}`, 11, gap > 0 ? C.short : C.good);
  }

  const recent = (data.recent || [])[0];
  if (recent && family === "large") {
    w.addSpacer(8);
    text(w, `新着 ${ago(recent.found_at)}`, 10, C.muted);
    text(w, `${yen(recent.price)}　${recent.title}`, 12, C.ink);
  }
  w.addSpacer();
  return w;
}

const widget = await build();
if (config.runsInWidget) {
  Script.setWidget(widget);
} else {
  await widget.presentMedium();
}
Script.complete();
