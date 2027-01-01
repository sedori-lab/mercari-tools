#!/usr/bin/env python3
"""メルカリ新着チェック（閲覧と通知だけ）

- 購入・いいね・コメントなどの操作は一切しない。
- アクセス制限や CAPTCHA を見つけたら、回避せずにその場で止める。
- 結果は status.json（アプリ用）と widget.json（ウィジェット用）に書き出す。
- Discord / LINE の通知は、環境変数が設定されている場合だけ送る。

使い方:
  python watcher.py --once                 # 1回だけチェック
  python watcher.py --mock-file mock_items.json --dry-run   # サイトに接続せず動作確認
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
DEFAULT_WATCHLIST = HERE / "watchlist.json"
DEFAULT_SEEN = HERE / "seen_items.json"
DEFAULT_STATUS = HERE / "status.json"
DEFAULT_WIDGET = HERE / "widget.json"
DEFAULT_CARDS = HERE / "cards.json"
DEFAULT_ENV = HERE / ".env"

JST = timezone(timedelta(hours=9))
COMMISSION_FACTOR = 0.85  # 販売手数料などを引いた手取りの割合
DEFAULT_SHIPPING = 750
DEFAULT_MIN_PROFIT = 3000
RECENT_KEEP = 30
SEEN_KEEP_PER_RULE = 600
PAGE_TIMEOUT_MS = 30_000
RESULTS_TIMEOUT_MS = 45_000  # 混んでいると25秒以上かかることがある（2027-01-02 確認）

USD_MESSAGE = "価格がドル表示でした（海外のサーバーからは円の価格が読めません。家のPCで動かしてください）"
MARKET_INTERVAL_HOURS = 24  # 売り切れ相場は1日1回で十分（アクセスを増やしすぎない）
ALL_EMPTY_MESSAGE = "すべての検索が0件でした（検索結果を取れていない可能性があります）"
NO_RESULTS_TEXT = "出品された商品がありません"
BLOCK_PATTERNS = (
    "captcha",
    "verify you are human",
    "私はロボットではありません",
    "アクセスが集中",
    "access denied",
    "too many requests",
)
DEFAULT_EXCLUDE = ("キッズ", "レディース", "子供", "ジュニア", "ジャンク", "難あり", "訳あり")


class BlockedError(RuntimeError):
    """アクセス制限を検知した。以降のチェックはすべて止める。"""


class FetchError(RuntimeError):
    """1つの検索だけ失敗した。他の検索は続ける。"""


@dataclass
class Listing:
    item_id: str
    title: str
    price: int
    url: str
    image_url: str = ""
    is_auction: bool = False


@dataclass
class RuleResult:
    name: str
    url: str
    checked_at: str = ""
    found: int = 0
    new: int = 0
    matched: int = 0
    seeded: bool = False
    error: str = ""
    skipped: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------- 共通の計算

def now_jst() -> datetime:
    return datetime.now(JST).replace(microsecond=0)


def calc_net(resale: int) -> int:
    # 0.85 を小数で掛けると 6374.9999 のような誤差が出るので整数で計算する
    return resale * 85 // 100


def calc_profit(resale: int, buy: int, shipping: int) -> int:
    return calc_net(resale) - buy - shipping


def calc_max_buy(resale: int, shipping: int, min_profit: int) -> int:
    return calc_net(resale) - shipping - min_profit


def to_int(value: Any, default: int = 0) -> int:
    """全角数字・カンマ・「円」を含む値も整数にする。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).translate(str.maketrans("０１２３４５６７８９，", "0123456789,"))
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else default


# ---------------------------------------------------------------- 検索URL

def normalize_search_url(url: str) -> str:
    """キーワード中の「-語」を exclude_keyword に移す。

    メルカリは keyword に「-キッズ」を入れると 0 件になるため、
    除外語は必ず exclude_keyword パラメータで渡す。
    """
    parts = urlsplit(url)
    params = parse_qsl(parts.query, keep_blank_values=True)
    keyword_tokens: list[str] = []
    excludes: list[str] = []
    others: list[tuple[str, str]] = []
    for key, value in params:
        if key == "keyword":
            for token in value.split():
                if token.startswith("-") and len(token) > 1:
                    excludes.append(token[1:])
                else:
                    keyword_tokens.append(token)
        elif key == "exclude_keyword":
            excludes.extend(value.split())
        else:
            others.append((key, value))

    ordered: list[tuple[str, str]] = []
    if keyword_tokens:
        ordered.append(("keyword", " ".join(keyword_tokens)))
    unique_excludes = list(dict.fromkeys(e for e in excludes if e))
    if unique_excludes:
        ordered.append(("exclude_keyword", " ".join(unique_excludes)))
    ordered.extend(others)
    query = urlencode(ordered, quote_via=quote, safe="|,")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def sold_search_url(url: str) -> str:
    """見張る検索と同じ言葉・カテゴリで「売り切れ」を新しい順に見る URL（相場を確かめる用）。

    仕入れの上限（price_max）や送料の条件は外す。売れた値段は上限より高いのがふつうのため。
    """
    parts = urlsplit(normalize_search_url(url))
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
              if k not in ("status", "price_max", "price_min", "shipping_payer_id")]
    params.append(("status", "sold_out"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params, quote_via=quote, safe="|,"), ""))


def summarize_market(items: list[Listing], rule: dict[str, Any]) -> dict[str, Any]:
    """売り切れの価格から、中央値と真ん中半分の範囲を出す。商品名が条件に合うものだけを使う。"""
    prices = sorted(i.price for i in items if not i.is_auction and title_ok(i, rule)[0])
    if not prices:
        return {"count": 0}
    n = len(prices)
    mid = prices[n // 2] if n % 2 else (prices[n // 2 - 1] + prices[n // 2]) // 2
    return {
        "count": n,
        "median": mid,
        # 上下を同じ数だけ削って対称にする（件数が少なくても 安い方 ≦ 中央値 ≦ 高い方 になる）
        "low": prices[(n - 1) // 4],
        "high": prices[n - 1 - (n - 1) // 4],
    }


# ---------------------------------------------------------------- 一覧の解析

def parse_price(text: str) -> int | None:
    match = re.search(r"[¥￥]\s*([\d,]+)", text or "")
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


def listing_from_tile(row: dict[str, Any]) -> Listing | None:
    """検索結果の1マス分（ブラウザから取り出した値）を Listing にする。"""
    href = str(row.get("href") or "")
    match = re.search(r"/item/(m\d+)", href) or re.search(r"/shops/product/([A-Za-z0-9]+)", href)
    if not match:
        return None
    item_id = match.group(1)
    price_text = str(row.get("price") or "")
    price = parse_price(price_text)
    if price is None:
        return None
    title = str(row.get("name") or "").strip()
    if not title:
        title = re.sub(r"\s*のサムネイル\s*$", "", str(row.get("alt") or "")).strip()
    if href.startswith("http"):
        url = href.split("?")[0]
    elif "/shops/" in href:
        url = f"https://jp.mercari.com/shops/product/{item_id}"
    else:
        url = f"https://jp.mercari.com/item/{item_id}"
    return Listing(
        item_id=item_id,
        title=title or item_id,
        price=price,
        url=url,
        image_url=str(row.get("img") or "").split("?")[0],
        is_auction="現在" in price_text,
    )


def is_blocked_page(title: str, body_text: str, status_code: int | None = None) -> bool:
    if status_code in (403, 429):
        return True
    haystack = f"{title}\n{body_text[:4000]}".lower()
    return any(p in haystack for p in BLOCK_PATTERNS)


def fold(text: str) -> str:
    """比べるための表記ゆれ吸収: 全角/半角・大文字/小文字・空白の違いをなくす。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text)).lower())


def required_groups(rule: dict[str, Any]) -> list[list[str]]:
    """商品名に必ず含まれるべき言葉のグループ。各グループのどれか1つが入っていればよい。

    メルカリの検索は言葉がゆるく一致した商品（別ブランドのTシャツなど）も返すため、
    商品名でもう一度確かめる。watchlist.json の "require" で指定がなければ、
    検索キーワードの各単語をそのまま使う。
    """
    groups = rule.get("require")
    if groups is None:
        keyword = dict(parse_qsl(urlsplit(normalize_search_url(str(rule.get("url", "")))).query)).get("keyword", "")
        groups = [[w] for w in keyword.split() if w]
    out: list[list[str]] = []
    for g in groups:
        words = [g] if isinstance(g, str) else list(g)
        words = [fold(w) for w in words if str(w).strip()]
        if words:
            out.append(words)
    return out


def should_keep(item: Listing, rule: dict[str, Any]) -> tuple[bool, str]:
    max_price = to_int(rule.get("max_price"), 4999)
    if item.is_auction:
        return False, "オークション"
    if item.price > max_price:
        return False, "価格上限超え"
    return title_ok(item, rule)


# 子ども服のサイズ表記（80〜150）。「キッズ」と書かれていない出品もあるため数字でも外す。
# 「90s」「90年代」「1990」「100%」「ダウン90」は年代・素材の表記なので対象外にする。
KIDS_SIZE = re.compile(r"(?<![0-9.,¥￥])(?<!ダウン)(?<!down)(?:[89]0|1[0-5]0)(?:cm|センチ)?(?![0-9%s'’年.,])")


def title_ok(item: Listing, rule: dict[str, Any]) -> tuple[bool, str]:
    """除外ワードと必須ワードだけで判断する（価格は見ない）。"""
    title = fold(item.title)
    excludes = rule.get("exclude_keywords")
    if excludes is None:
        excludes = DEFAULT_EXCLUDE
    for word in excludes:
        if word and fold(word) in title:
            return False, "除外ワード"
    # 空白を残して調べる（「ダウン 150」はサイズ、「ダウン90」は羽毛の割合）
    if rule.get("exclude_kids_sizes", True) and KIDS_SIZE.search(unicodedata.normalize("NFKC", item.title or "").lower()):
        return False, "子どものサイズ"
    for group in required_groups(rule):
        if not any(w in title for w in group):
            return False, "商品名が条件と違う"
    return True, "OK"


# ---------------------------------------------------------------- ブラウザ取得

EXTRACT_JS = """
() => {
  const out = [];
  for (const cell of document.querySelectorAll('[data-testid="item-cell"]')) {
    const a = cell.querySelector('a[href]');
    if (!a) continue;
    const img = cell.querySelector('img');
    out.push({
      href: a.getAttribute('href') || '',
      name: (cell.querySelector('[data-testid="thumbnail-item-name"]') || {}).innerText || '',
      price: (cell.querySelector('[data-testid="item-tile-price"]') || {}).innerText || '',
      alt: img ? (img.getAttribute('alt') || '') : '',
      img: img ? (img.currentSrc || img.src || '') : ''
    });
  }
  return out;
}
"""

READY_JS = """
() => !!document.querySelector('[data-testid="item-cell"] [data-testid="thumbnail-item-name"]')
      || (document.body && document.body.innerText.includes('%s'))
""" % NO_RESULTS_TEXT


ITEM_GONE_TEXT = "該当する商品は削除されています"

ITEM_READY_JS = """
() => !!document.querySelector('[data-testid="item-detail-container"] [data-testid="price"]')
      || (document.body && document.body.innerText.includes('%s'))
""" % ITEM_GONE_TEXT

ITEM_EXTRACT_JS = """
() => {
  const box = document.querySelector('[data-testid="item-detail-container"]');
  const t = (el) => el ? el.textContent.replace(/\\s+/g, ' ').trim() : '';
  const q = (id) => box ? box.querySelector(`[data-testid="${id}"]`) : null;
  return {
    price: t(q('price')),
    button: t(q('checkout-button') || document.querySelector('[data-testid="checkout-button"]')),
  };
}
"""


def item_state_from_page(info: dict[str, Any]) -> dict[str, Any]:
    """商品ページから読んだ文字を {price, state} にする。state: on_sale / sold / auction / unknown"""
    price_text = str(info.get("price") or "")
    button = str(info.get("button") or "")
    if "$" in price_text:
        raise FetchError(USD_MESSAGE)
    if "入札" in button or "現在" in price_text:
        state = "auction"
    elif "売り切れ" in button:
        state = "sold"
    elif "購入手続き" in button:
        state = "on_sale"
    else:
        state = "unknown"
    return {"price": parse_price(price_text), "state": state}


def item_id_from_url(url: str) -> str:
    m = re.search(r"jp\.mercari\.com/item/(m\d+)", str(url or ""))
    return m.group(1) if m else ""


class MercariBrowser:
    """1回のチェックで1つのブラウザを使い回す。"""

    def __init__(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright が入っていません。次を実行してください:\n"
                "  python -m pip install playwright\n  python -m playwright install chromium"
            ) from exc
        self._pw = sync_playwright().start()
        try:
            self._browser = self._launch()
        except Exception:
            self._pw.stop()
            raise
        self._context = self._browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo")

    def _launch(self):
        """Playwright の Chromium を使う。入っていない Windows では、標準の Edge で代わりに動かす。

        WATCHER_BROWSER_CHANNEL=msedge / chrome を指定すると、最初からそのブラウザを使う。
        """
        channel = os.environ.get("WATCHER_BROWSER_CHANNEL", "").strip()
        if channel:
            return self._pw.chromium.launch(headless=True, channel=channel)
        try:
            return self._pw.chromium.launch(headless=True)
        except Exception as exc:
            if os.name != "nt" or "Executable doesn't exist" not in str(exc):
                raise
            print("  Playwright の Chromium が見つからないため、Edge で確認します")
            return self._pw.chromium.launch(headless=True, channel="msedge")

    def _debug(self, page, label: str, status: int | None, body: str) -> None:
        """WATCHER_DEBUG=1 のとき、実際に表示されたページの様子を残す（原因調べ用）。"""
        if not os.environ.get("WATCHER_DEBUG"):
            return
        self._debug_count = getattr(self, "_debug_count", 0) + 1
        print(f"  [DEBUG] {label} HTTP={status} URL={page.url}")
        print(f"  [DEBUG] title={page.title()!r}")
        print("  [DEBUG] body=" + re.sub(r"\s+", " ", body)[:600])
        out = HERE / "debug"
        out.mkdir(exist_ok=True)
        try:
            page.screenshot(path=str(out / f"{self._debug_count:02d}-{label}.png"), full_page=False)
        except Exception as exc:  # 画面の保存に失敗しても本体は止めない
            print(f"  [DEBUG] screenshot failed: {exc}")

    def fetch_item(self, url: str) -> dict[str, Any]:
        """商品ページを開いて、今の価格と販売状態だけを読む（ボタンには触らない）。"""
        page = self._context.new_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            status = response.status if response else None
            try:
                page.wait_for_function(ITEM_READY_JS, timeout=RESULTS_TIMEOUT_MS)
            except Exception:
                body = page.inner_text("body") if page.query_selector("body") else ""
                if is_blocked_page(page.title(), body, status):
                    raise BlockedError(f"アクセス制限を検知しました（HTTP {status}）")
                if status == 404 or ITEM_GONE_TEXT in body:
                    return {"price": None, "state": "gone"}
                raise FetchError(f"商品ページが {RESULTS_TIMEOUT_MS // 1000} 秒以内に表示されませんでした（HTTP {status}）")
            body = page.inner_text("body")
            if is_blocked_page(page.title(), body, status):
                raise BlockedError(f"アクセス制限を検知しました（HTTP {status}）")
            page.wait_for_timeout(500)
            info = page.evaluate(ITEM_EXTRACT_JS)
        finally:
            page.close()
        return item_state_from_page(info)

    def close(self) -> None:
        try:
            self._browser.close()
        finally:
            self._pw.stop()

    def _open(self, page, url: str) -> tuple[int | None, str]:
        """検索ページを開き、結果（または0件の表示）が出るまで待つ。"""
        response = page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
        status = response.status if response else None
        try:
            page.wait_for_function(READY_JS, timeout=RESULTS_TIMEOUT_MS)
        except Exception:
            title = page.title()
            body = page.inner_text("body") if page.query_selector("body") else ""
            if is_blocked_page(title, body, status):
                raise BlockedError(f"アクセス制限を検知しました（HTTP {status}）")
            self._debug(page, "timeout", status, body)
            raise FetchError(f"検索結果が {RESULTS_TIMEOUT_MS // 1000} 秒以内に表示されませんでした（HTTP {status}）")
        title = page.title()
        body = page.inner_text("body")
        if is_blocked_page(title, body, status):
            raise BlockedError(f"アクセス制限を検知しました（HTTP {status}）")
        return status, body

    def fetch(self, url: str, max_items: int = 30) -> list[Listing]:
        page = self._context.new_page()
        try:
            status, body = self._open(page, url)
            if NO_RESULTS_TEXT in body and not page.query_selector('[data-testid="item-cell"]'):
                # 読み込みの途中で一瞬「出品された商品がありません」が出ることがあるため、少し待って確かめ直す
                try:
                    page.wait_for_selector('[data-testid="item-cell"] [data-testid="thumbnail-item-name"]', timeout=6000)
                except Exception:
                    self._debug(page, "no-results", status, body)
                    return []
            page.wait_for_timeout(800)  # 画像や価格が入りきるまで少し待つ
            rows = page.evaluate(EXTRACT_JS)
            if rows and not any(listing_from_tile(r) for r in rows) and any("$" in str(r.get("price", "")) for r in rows):
                # 海外の回線（GitHub のサーバーは米国）から開くと価格が US$ で表示される。
                # 画面上の「国/地域を選択」で日本を選んでも円には戻らなかった（2027-01-02 確認）。
                # 為替で円に戻すと推測の数字になるため、計算せずに失敗として知らせる。
                self._debug(page, "usd", status, body)
                raise FetchError(USD_MESSAGE)
            if rows and not any(listing_from_tile(r) for r in rows):
                # マスはあるのに1件も読めない = ページの形が想定と違う。中身を残して調べられるようにする
                self._debug(page, "unparsed", status, body)
                if os.environ.get("WATCHER_DEBUG"):
                    for r in rows[:3]:
                        print(f"  [DEBUG] tile={json.dumps(r, ensure_ascii=False)[:300]}")
        finally:
            page.close()

        listings: list[Listing] = []
        seen_ids: set[str] = set()
        for row in rows:
            item = listing_from_tile(row)
            if item and item.item_id not in seen_ids:
                seen_ids.add(item.item_id)
                listings.append(item)
            if len(listings) >= max_items:
                break
        return listings


# ---------------------------------------------------------------- 保存データ

def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[WARN] {path.name} を読めませんでした: {exc}", file=sys.stderr)
        return default


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    # 改行は LF に固定（Windows でも GitHub 上と同じ形にして、無駄な差分を出さない）
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def load_seen(path: Path) -> dict[str, dict[str, str]]:
    """検索ごとに「見たことのある商品ID → 初めて見た日時」を持つ。"""
    data = read_json(path, {})
    if isinstance(data, dict) and isinstance(data.get("rules"), dict):
        return {str(k): dict(v) for k, v in data["rules"].items() if isinstance(v, dict)}
    return {}  # 旧形式（IDの配列）は使わない。初回扱いで記録し直す


def save_seen(path: Path, seen: dict[str, dict[str, str]]) -> None:
    trimmed = {}
    for rule, ids in seen.items():
        newest = sorted(ids.items(), key=lambda kv: kv[1])[-SEEN_KEEP_PER_RULE:]
        trimmed[rule] = dict(newest)
    write_json(path, {"version": 2, "rules": trimmed})


def load_cards(path: Path) -> dict[str, Any]:
    data = read_json(path, {})
    if isinstance(data, list):  # 旧形式
        return {"items": data}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------- 通知

def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "User-Agent": "mercari-tools-watcher/2.0"}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    with urllib.request.urlopen(request, timeout=15) as response:
        response.read()


def notify_text(entry: dict[str, Any]) -> str:
    lines = [f"【新着】{entry['rule']}", entry["title"], f"価格 {entry['price']:,}円"]
    if entry.get("resale"):
        lines.append(
            f"見込み売値 {entry['resale']:,}円 → 利益 {entry['profit']:,}円"
            f"（{entry['max_buy']:,}円以下なら利益{entry['min_profit']:,}円以上）"
        )
    lines.append(entry["url"])
    return "\n".join(lines)


def send_notifications(entry: dict[str, Any]) -> list[str]:
    """送れなかった通知先の説明を返す（空なら全部成功か、設定なし）。"""
    problems: list[str] = []
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if webhook:
        embed: dict[str, Any] = {
            "title": entry["title"][:240],
            "url": entry["url"],
            "description": f"{entry['rule']}\n価格 **{entry['price']:,}円**",
            "color": 0x2E7D4F if entry.get("profit", 0) >= entry.get("min_profit", DEFAULT_MIN_PROFIT) else 0x6B6B6B,
        }
        if entry.get("resale"):
            embed["description"] += (
                f"\n見込み売値 {entry['resale']:,}円 → 利益 **{entry['profit']:,}円**"
                f"\n{entry['max_buy']:,}円以下なら利益{entry['min_profit']:,}円以上"
            )
        if entry.get("image"):
            embed["thumbnail"] = {"url": entry["image"]}
        embed["footer"] = {"text": "購入前に商品ページで状態・サイズ・送料を確認してください"}
        try:
            post_json(webhook, {"embeds": [embed]})
        except (urllib.error.URLError, TimeoutError) as exc:
            problems.append(f"Discord: {exc}")

    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    user_id = os.environ.get("LINE_USER_ID", "").strip()
    if token and user_id:
        try:
            post_json(
                "https://api.line.me/v2/bot/message/push",
                {"to": user_id, "messages": [{"type": "text", "text": notify_text(entry)[:4900]}]},
                headers={"Authorization": f"Bearer {token}"},
            )
        except (urllib.error.URLError, TimeoutError) as exc:
            problems.append(f"LINE: {exc}")
    return problems


# ---------------------------------------------------------------- 1回分のチェック

def make_entry(item: Listing, rule: dict[str, Any], found_at: str) -> dict[str, Any]:
    resale = to_int(rule.get("target_resale"))
    shipping = to_int(rule.get("shipping_cost"), DEFAULT_SHIPPING)
    min_profit = to_int(rule.get("min_profit"), DEFAULT_MIN_PROFIT)
    entry: dict[str, Any] = {
        "id": item.item_id,
        "title": item.title,
        "price": item.price,
        "url": item.url,
        "image": item.image_url,
        "rule": str(rule.get("name", "")),
        "found_at": found_at,
        "shipping": shipping,
        "min_profit": min_profit,
    }
    if resale > 0:
        entry["resale"] = resale
        entry["profit"] = calc_profit(resale, item.price, shipping)
        entry["max_buy"] = calc_max_buy(resale, shipping, min_profit)
    return entry


SLEEP = time.sleep


def run_cycle(
    config: dict[str, Any],
    *,
    seen_path: Path,
    status_path: Path,
    widget_path: Path,
    cards_path: Path,
    dry_run: bool = False,
    mock_data: dict[str, list[Listing]] | None = None,
    fetcher: Any = None,
    item_fetcher: Any = None,
    check_market: bool = False,
) -> dict[str, Any]:
    """全部の検索を1回ずつ確認し、status（dict）を返す。

    item_fetcher があれば（実際の実行ではブラウザ）、cards.json の「値下げ待ち」候補の
    今の価格と販売状態も確かめ、仕入れの上限まで下がったら知らせる。
    """
    seen = load_seen(seen_path)
    previous = read_json(status_path, {})
    recent: list[dict[str, Any]] = list(previous.get("recent", [])) if isinstance(previous, dict) else []
    delay = max(5, to_int(config.get("delay_between_queries_seconds"), 12))
    rules = [r for r in config.get("items", []) if isinstance(r, dict) and r.get("enabled", True)]
    # 前に通知した出品も、今の除外条件で見直す（条件を直したあとに、古い誤通知がウィジェットに残らないように）
    rule_by_name = {str(r.get("name", "")): r for r in rules}
    recent = [
        e for e in recent
        if not isinstance(e, dict) or e.get("rule") not in rule_by_name
        or title_ok(Listing(str(e.get("id", "")), str(e.get("title", "")), 0, ""), rule_by_name[e["rule"]])[0]
    ]
    results: list[RuleResult] = []
    problems: list[str] = []
    blocked = ""

    cards = load_cards(cards_path)
    card_targets = [c for c in cards.get("items", []) if isinstance(c, dict)
                    and c.get("state") != "sold" and item_id_from_url(c.get("url", ""))]
    previous_cards = previous.get("cards", {}) if isinstance(previous, dict) else {}
    previous_market = previous.get("market", {}) if isinstance(previous, dict) and isinstance(previous.get("market"), dict) else {}
    market: dict[str, Any] = {}
    card_checks: dict[str, Any] = {}

    browser = None
    if mock_data is None and fetcher is None and (rules or card_targets):
        browser = MercariBrowser()
        fetcher = browser.fetch
        item_fetcher = browser.fetch_item
    requests_made = 0

    try:
        for index, rule in enumerate(rules):
            name = str(rule.get("name") or f"検索{index + 1}")
            url = normalize_search_url(str(rule.get("url", "")))
            result = RuleResult(name=name, url=url, checked_at=now_jst().isoformat())
            results.append(result)
            if blocked:
                result.error = "アクセス制限のため未確認"
                continue
            if fetcher is not None and mock_data is None and requests_made > 0:
                SLEEP(delay)  # 失敗した直後も含めて、必ず間隔をあける
            requests_made += 1
            print(f"[{now_jst():%H:%M:%S}] 確認中: {name}")
            try:
                found = mock_data.get(name, []) if mock_data is not None else fetcher(url)
            except BlockedError as exc:
                blocked = str(exc)
                result.error = blocked
                print(f"  [STOP] {blocked}", file=sys.stderr)
                continue
            except Exception as exc:  # 1つの検索の失敗で全体を止めない
                result.error = str(exc).splitlines()[0][:200]
                print(f"  [ERROR] {result.error}", file=sys.stderr)
                continue

            result.found = len(found)
            rule_seen = seen.get(name) or {}
            # 1件も覚えていない検索は初回として扱う。0件しか取れなかった回（取得の不調など）の後に
            # 今ある出品をすべて「新着」として一度に通知してしまうのを防ぐ。
            first_time = not rule_seen
            stamp = now_jst().isoformat()
            for item in found:
                if item.item_id in rule_seen:
                    continue
                rule_seen[item.item_id] = stamp
                result.new += 1
                if first_time:
                    continue  # 初回は今ある出品を記録するだけ（通知の洪水を防ぐ）
                keep, reason = should_keep(item, rule)
                if not keep:
                    result.skipped[reason] = result.skipped.get(reason, 0) + 1
                    continue
                entry = make_entry(item, rule, stamp)
                result.matched += 1
                recent.insert(0, entry)
                print(f"  [NEW] {item.price:,}円 {item.title} {item.url}")
                if not dry_run:
                    problems.extend(send_notifications(entry))
            result.seeded = first_time
            if rule_seen:
                seen[name] = rule_seen
            if first_time:
                print(f"  初回のため {result.new} 件を記録しました（通知はしません）")

        # 売り切れの相場を、1日1回だけ確かめる（想定売値が高すぎないかを数字で見るため）
        if check_market and fetcher is not None and not blocked:
            for rule in rules:
                name = str(rule.get("name", ""))
                before = previous_market.get(name, {}) if isinstance(previous_market.get(name), dict) else {}
                url = sold_search_url(str(rule.get("url", "")))
                try:
                    age = now_jst() - datetime.fromisoformat(str(before.get("checked_at")))
                    # 検索URLを変えたときは、前の相場は別の条件の数字なので調べ直す
                    if age < timedelta(hours=MARKET_INTERVAL_HOURS) and before.get("url") == url:
                        continue
                except (TypeError, ValueError):
                    pass
                if requests_made > 0:
                    SLEEP(delay)
                requests_made += 1
                print(f"[{now_jst():%H:%M:%S}] 相場を確認中: {name}")
                entry: dict[str, Any] = {"checked_at": now_jst().isoformat(), "url": url}
                try:
                    entry.update(summarize_market(fetcher(url), rule))
                except BlockedError as exc:
                    blocked = str(exc)
                    print(f"  [STOP] {blocked}", file=sys.stderr)
                    break
                except Exception as exc:
                    message = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
                    print(f"  [ERROR] {message}", file=sys.stderr)
                    # 失敗した回は前の相場を残し、確認日時も進めない（次の回にもう一度調べる）
                    if before.get("url") == url and before.get("count"):
                        market[name] = {**before, "error": message}
                    continue
                else:
                    if entry.get("count"):
                        print(f"  売り切れ {entry['count']}件 中央値 {entry['median']:,}円（{entry['low']:,}〜{entry['high']:,}円）")
                    else:
                        print("  条件に合う売り切れがありませんでした")
                market[name] = entry

        # 値下げ待ちの候補を見に行く（検索が止められた回は行かない）
        if item_fetcher is not None and not blocked:
            min_profit_all = to_int(cards.get("min_profit"), DEFAULT_MIN_PROFIT)
            for card in card_targets:
                item_id = item_id_from_url(card.get("url", ""))
                if requests_made > 0:
                    SLEEP(delay)
                requests_made += 1
                print(f"[{now_jst():%H:%M:%S}] 候補を確認中: {card.get('title', item_id)}")
                check: dict[str, Any] = {"checked_at": now_jst().isoformat()}
                try:
                    check.update(item_fetcher(f"https://jp.mercari.com/item/{item_id}"))
                except BlockedError as exc:
                    blocked = str(exc)
                    print(f"  [STOP] {blocked}", file=sys.stderr)
                    break
                except Exception as exc:
                    check["error"] = str(exc).splitlines()[0][:200]
                    print(f"  [ERROR] {check['error']}", file=sys.stderr)
                    card_checks[item_id] = check
                    continue
                card_checks[item_id] = check
                price = check.get("price")
                print(f"  {check.get('state')} {price if price is not None else '?'}円")
                if check.get("state") != "on_sale" or price is None:
                    continue
                resale = to_int(card.get("resale"))
                shipping = to_int(card.get("shipping"), DEFAULT_SHIPPING)
                min_profit = max(min_profit_all, DEFAULT_MIN_PROFIT)
                max_buy = calc_max_buy(resale, shipping, min_profit)
                before = previous_cards.get(item_id, {}) if isinstance(previous_cards, dict) else {}
                was_ok = before.get("state") == "on_sale" and before.get("price") is not None and to_int(before.get("price")) <= max_buy
                if resale > 0 and price <= max_buy and not was_ok:
                    entry = {
                        "id": item_id, "title": str(card.get("title", item_id)), "price": price,
                        "url": f"https://jp.mercari.com/item/{item_id}", "image": str(card.get("image", "")),
                        "rule": "値下げ待ちの候補", "found_at": check["checked_at"], "shipping": shipping,
                        "min_profit": min_profit, "resale": resale,
                        "profit": calc_profit(resale, price, shipping), "max_buy": max_buy,
                    }
                    recent.insert(0, entry)
                    print(f"  [値下げ] {price:,}円 → 利益 {entry['profit']:,}円 {entry['url']}")
                    if not dry_run:
                        problems.extend(send_notifications(entry))

    finally:
        if browser:
            browser.close()

    errors = [r for r in results if r.error]
    if blocked:
        message = f"止めました: {blocked}"
    elif errors and len(errors) == len(results):
        message = "すべての検索で取得に失敗しました"
    elif errors:
        message = f"{len(errors)}件の検索で取得に失敗しました"
    elif not results:
        message = "監視する検索がありません"
    elif len(results) >= 2 and all(r.found == 0 for r in results):
        # 広い検索がすべて0件になることはまずない。実際、GitHub のサーバーからは
        # 結果が空のページが返り、家のPCでは同じ検索で15件ずつ取れていた（2027-01-02 確認）。
        message = ALL_EMPTY_MESSAGE
    else:
        message = "正常"

    status = {
        "version": 2,
        "updated_at": now_jst().isoformat(),
        "ok": not errors and not blocked and message != ALL_EMPTY_MESSAGE,
        "message": message,
        "notify_problems": sorted(set(problems))[:5],
        "rules": [asdict(r) for r in results],
        "recent": recent[:RECENT_KEEP],
        "cards": {**(previous_cards if isinstance(previous_cards, dict) else {}), **card_checks},
        "market": {k: v for k, v in {**previous_market, **market}.items() if k in {str(r.get("name", "")) for r in rules}},
    }
    if not dry_run:
        save_seen(seen_path, seen)
        write_json(status_path, status)
        write_json(widget_path, build_widget(status, cards))
    else:
        print("[DRY-RUN] ファイルは書き換えていません")
    return status


def build_widget(status: dict[str, Any], cards: dict[str, Any]) -> dict[str, Any]:
    """スマホのウィジェットがそのまま表示できる小さな要約。"""
    min_profit = to_int(cards.get("min_profit"), DEFAULT_MIN_PROFIT)
    picks = []
    checks = status.get("cards", {}) if isinstance(status.get("cards"), dict) else {}
    for card in cards.get("items", []):
        if not isinstance(card, dict) or card.get("state") == "sold":
            continue
        price = to_int(card.get("price", card.get("buy")))
        check = checks.get(item_id_from_url(card.get("url", "")), {})
        if check.get("state") in ("sold", "gone", "auction"):
            continue  # 売り切れ・削除された候補はウィジェットに出さない
        if check.get("state") == "on_sale" and check.get("price") is not None:
            price = to_int(check.get("price"))  # 最新の価格で計算する
        resale = to_int(card.get("resale"))
        shipping = to_int(card.get("shipping"), DEFAULT_SHIPPING)
        picks.append({
            "title": card.get("title", ""),
            "price": price,
            "profit": calc_profit(resale, price, shipping),
            "max_buy": calc_max_buy(resale, shipping, min_profit),
            "url": card.get("url", ""),
            "image": card.get("image", ""),
        })
    picks.sort(key=lambda c: c["profit"], reverse=True)
    qualified = sum(1 for c in picks if c["profit"] >= min_profit)
    return {
        "version": 1,
        "updated_at": status.get("updated_at", ""),
        "check_ok": bool(status.get("ok")),
        "check_message": status.get("message", ""),
        "min_profit": min_profit,
        "candidates": {"qualified": qualified, "waiting": len(picks) - qualified, "top": picks[:3]},
        "recent": [
            {k: e.get(k) for k in ("title", "price", "profit", "url", "image", "found_at", "rule")}
            for e in status.get("recent", [])[:3]
        ],
    }


# ---------------------------------------------------------------- 入口

def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


def load_mock_items(path: Path) -> dict[str, list[Listing]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        name: [
            Listing(
                item_id=str(r["item_id"]),
                title=str(r["title"]),
                price=to_int(r["price"]),
                url=str(r["url"]),
                image_url=str(r.get("image_url", "")),
                is_auction=bool(r.get("is_auction", False)),
            )
            for r in rows
        ]
        for name, rows in data.items()
    }


def main(argv: list[str] | None = None) -> int:
    # 進み具合をすぐ表示する（Actions のログやタスクスケジューラでも途中経過が見えるように）。
    # Windows の標準の文字コードでは日本語の表示で落ちることがあるので UTF-8 にそろえる。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", line_buffering=True)
        except (AttributeError, ValueError):
            pass
    load_dotenv(DEFAULT_ENV)
    parser = argparse.ArgumentParser(description="メルカリ新着チェック（閲覧と通知だけ）")
    parser.add_argument("--watchlist", type=Path, default=DEFAULT_WATCHLIST)
    parser.add_argument("--seen", type=Path, default=DEFAULT_SEEN)
    parser.add_argument("--status", type=Path, default=DEFAULT_STATUS)
    parser.add_argument("--widget", type=Path, default=DEFAULT_WIDGET)
    parser.add_argument("--cards", type=Path, default=DEFAULT_CARDS)
    parser.add_argument("--once", action="store_true", help="1回だけ確認して終わる")
    parser.add_argument("--dry-run", action="store_true", help="通知もファイル更新もしない")
    parser.add_argument("--mock-file", type=Path, help="サイトに接続せず、このJSONを検索結果として使う")
    args = parser.parse_args(argv)

    if not args.watchlist.exists():
        print(f"[ERROR] 監視リストがありません: {args.watchlist}", file=sys.stderr)
        return 1
    config = read_json(args.watchlist, {})
    mock = load_mock_items(args.mock_file) if args.mock_file else None
    interval = max(600, to_int(config.get("poll_interval_seconds"), 1800))
    paths = dict(seen_path=args.seen, status_path=args.status, widget_path=args.widget, cards_path=args.cards)

    def one() -> int:
        status = run_cycle(config, dry_run=args.dry_run, mock_data=mock, check_market=mock is None, **paths)
        print(f"結果: {status['message']}")
        if status["message"].startswith("止めました"):
            return 2
        if status["message"] in ("すべての検索で取得に失敗しました", ALL_EMPTY_MESSAGE):
            return 1
        return 0

    try:
        if args.once or mock is not None:
            return one()
        print(f"{interval}秒ごとに確認します（Ctrl+C で終了）")
        while True:
            code = one()
            if code == 2:
                return code
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n終了しました")
        return 0
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
