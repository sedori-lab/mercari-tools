#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
メルカリ新着監視＆通知ボット（閲覧・通知専用）
- 購入・いいね・コメント等の操作は一切行いません。
- CAPTCHA / アクセス制限 / 429 を検知した場合は即停止して通知します（回避しません）。
- 通知先: Discord Webhook / LINE Messaging API（環境変数で設定）
- 初回テスト用に --dry-run / --mock-file を備えています。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_WATCHLIST = Path(__file__).with_name("watchlist.json")
DEFAULT_SEEN = Path(__file__).with_name("seen_items.json")
DEFAULT_ENV = Path(__file__).with_name(".env")
COMMISSION_FACTOR = 0.85  # 販売手数料10% + プロモーション5%


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception as exc:
        print(f"[WARN] .env読み込み失敗: {exc}", file=sys.stderr)

BLOCK_PATTERNS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "cloudflare",
    "verify you are human",
    "私はロボットではありません",
    "アクセスが集中",
    "一時的に利用でき",
)

AUCTION_PATTERNS = (
    "オークション",
    "現在価格",
    "現在 ¥",
    "入札",
    "終了予定",
)


@dataclass
class Listing:
    item_id: str
    title: str
    price: int
    url: str
    image_url: str = ""
    raw_text: str = ""


def parse_price(text: str) -> int | None:
    m = re.search(r"[¥￥]\s*([\d,]+)", text)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def calc_max_buy(target_resale: int, shipping_cost: int, min_profit: int) -> int:
    return int(target_resale * COMMISSION_FACTOR) - shipping_cost - min_profit


def calc_est_profit(target_resale: int, buy_price: int, shipping_cost: int) -> int:
    return int(target_resale * COMMISSION_FACTOR) - buy_price - shipping_cost


def load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return set(str(x) for x in data)
    except Exception as exc:
        print(f"[WARN] seenファイル読み込み失敗: {exc}", file=sys.stderr)
    return set()


def save_seen(path: Path, seen: set[str], max_keep: int = 5000) -> None:
    items = sorted(seen)[-max_keep:]
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def is_blocked_page(title: str, body_text: str, status_code: int | None = None) -> bool:
    if status_code in (403, 429, 503):
        return True
    haystack = f"{title}\n{body_text[:4000]}".lower()
    return any(p in haystack for p in BLOCK_PATTERNS)


def should_keep(item: Listing, rule: dict[str, Any]) -> tuple[bool, str]:
    max_price = int(rule.get("max_price", 4999))
    if item.price > max_price:
        return False, f"価格上限超え ({item.price} > {max_price})"

    combined = f"{item.title} {item.raw_text}"
    for kw in AUCTION_PATTERNS:
        if kw in combined:
            return False, f"オークション表記 ({kw})"

    for kw in rule.get("exclude_keywords", []):
        if kw and kw in combined:
            return False, f"除外ワード ({kw})"

    return True, "OK"


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "User-Agent": "mercari-alert-watcher/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def notify_discord(webhook_url: str, item: Listing, rule: dict[str, Any]) -> None:
    resale = int(rule.get("target_resale", 0) or 0)
    shipping = int(rule.get("shipping_cost", 750))
    min_profit = int(rule.get("min_profit", 3000))
    fields = [
        {"name": "仕入価格", "value": f"¥{item.price:,}", "inline": True},
    ]
    if resale > 0:
        max_buy = calc_max_buy(resale, shipping, min_profit)
        est_profit = calc_est_profit(resale, item.price, shipping)
        fields.append({"name": "想定売値", "value": f"¥{resale:,}", "inline": True})
        fields.append({"name": "想定利益", "value": f"¥{est_profit:,}", "inline": True})
        fields.append({"name": f"目標上限（利益¥{min_profit:,}）", "value": f"¥{max_buy:,}以下", "inline": False})

    embed: dict[str, Any] = {
        "title": item.title[:240],
        "url": item.url,
        "description": f"検索条件: **{rule.get('name', '無題')}**",
        "color": 0x22C55E if (resale > 0 and calc_est_profit(resale, item.price, shipping) >= min_profit) else 0x3B82F6,
        "fields": fields,
        "footer": {"text": "通知専用・購入前に商品ページで状態/サイズ/真贋を確認してください"},
    }
    if item.image_url:
        embed["thumbnail"] = {"url": item.image_url}

    post_json(webhook_url, {"embeds": [embed]})


def notify_line(channel_token: str, user_id: str, item: Listing, rule: dict[str, Any]) -> None:
    resale = int(rule.get("target_resale", 0) or 0)
    shipping = int(rule.get("shipping_cost", 750))
    min_profit = int(rule.get("min_profit", 3000))
    lines = [
        f"【新着】{rule.get('name', '')}",
        item.title,
        f"価格: ¥{item.price:,}",
    ]
    if resale > 0:
        est_profit = calc_est_profit(resale, item.price, shipping)
        max_buy = calc_max_buy(resale, shipping, min_profit)
        lines.append(f"想定売値: ¥{resale:,} / 想定利益: ¥{est_profit:,}")
        lines.append(f"目標仕入上限: ¥{max_buy:,}以下")
    lines.append(item.url)

    payload = {
        "to": user_id,
        "messages": [{"type": "text", "text": "\n".join(lines)[:4900]}],
    }
    post_json(
        "https://api.line.me/v2/bot/message/push",
        payload,
        headers={"Authorization": f"Bearer {channel_token}"},
    )


def notify_all(item: Listing, rule: dict[str, Any], dry_run: bool) -> None:
    resale = int(rule.get("target_resale", 0) or 0)
    shipping = int(rule.get("shipping_cost", 750))
    min_profit = int(rule.get("min_profit", 3000))
    extra = ""
    if resale > 0:
        est_profit = calc_est_profit(resale, item.price, shipping)
        max_buy = calc_max_buy(resale, shipping, min_profit)
        extra = f" | 想定売値 ¥{resale:,} | 想定利益 ¥{est_profit:,} | 上限 ¥{max_buy:,}"

    print(f"[NEW] ({rule.get('name', '')}) ¥{item.price:,} {item.title}{extra}\n      {item.url}")
    if dry_run:
        return

    discord_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if discord_url:
        try:
            notify_discord(discord_url, item, rule)
        except urllib.error.URLError as exc:
            print(f"[WARN] Discord通知失敗: {exc}", file=sys.stderr)

    line_token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    line_uid = os.environ.get("LINE_USER_ID", "").strip()
    if line_token and line_uid:
        try:
            notify_line(line_token, line_uid, item, rule)
        except urllib.error.URLError as exc:
            print(f"[WARN] LINE通知失敗: {exc}", file=sys.stderr)


def fetch_with_playwright(url: str, max_items: int = 20) -> list[Listing]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright が未インストールです。以下のコマンドを実行してください:\n"
            "  pip install playwright && playwright install chromium"
        ) from exc

    listings: list[Listing] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="ja-JP")
        page = context.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            status = resp.status if resp else None
            page.wait_for_timeout(3500)
            title = page.title()
            body_text = page.inner_text("body")
            if is_blocked_page(title, body_text, status):
                raise RuntimeError(f"アクセス制限/CAPTCHAを検知しました (HTTP {status})。監視を安全停止します。")

            raw_items = page.evaluate(
                """(maxItems) => {
                    const anchors = Array.from(document.querySelectorAll('a[href*="/item/m"]'));
                    const seen = new Set();
                    const out = [];
                    for (const a of anchors) {
                        const href = a.href || '';
                        const m = href.match(/\\/item\\/(m\\d+)/);
                        if (!m || seen.has(m[1])) continue;
                        seen.add(m[1]);
                        const text = (a.innerText || '').trim();
                        const img = a.querySelector('img');
                        const alt = img ? (img.getAttribute('alt') || '') : '';
                        const src = img ? (img.currentSrc || img.src || '') : '';
                        out.push({ id: m[1], url: `https://jp.mercari.com/item/${m[1]}`, text, alt, src });
                        if (out.length >= maxItems) break;
                    }
                    return out;
                }""",
                max_items,
            )
            for row in raw_items:
                price = parse_price(row["text"])
                if price is None:
                    continue
                item_title = row["alt"].strip() or row["text"].splitlines()[0].strip()
                item_title = re.sub(r"\s*のサムネイル\s*$", "", item_title)
                listings.append(
                    Listing(
                        item_id=row["id"],
                        title=item_title,
                        price=price,
                        url=row["url"],
                        image_url=row["src"],
                        raw_text=row["text"],
                    )
                )
        finally:
            browser.close()
    return listings


def load_mock_items(path: Path) -> dict[str, list[Listing]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[Listing]] = {}
    for rule_name, rows in data.items():
        out[rule_name] = [
            Listing(
                item_id=str(r["item_id"]),
                title=str(r["title"]),
                price=int(r["price"]),
                url=str(r["url"]),
                image_url=str(r.get("image_url", "")),
                raw_text=str(r.get("raw_text", "")),
            )
            for r in rows
        ]
    return out


def run_cycle(
    config: dict[str, Any],
    seen_path: Path,
    dry_run: bool,
    mock_data: dict[str, list[Listing]] | None = None,
) -> int:
    seen = load_seen(seen_path)
    delay = max(5, int(config.get("delay_between_queries_seconds", 12)))
    rules = config.get("items", [])
    notified = 0

    for idx, rule in enumerate(rules):
        name = rule.get("name", f"rule-{idx+1}")
        url = rule.get("url", "")
        print(f"[{datetime.now().strftime('%H:%M:%S')}] チェック中: {name}")

        if mock_data is not None:
            found = mock_data.get(name, [])
        else:
            found = fetch_with_playwright(url)

        for item in found:
            if item.item_id in seen:
                continue
            ok, reason = should_keep(item, rule)
            seen.add(item.item_id)
            if not ok:
                print(f"  [SKIP] {item.item_id} ¥{item.price:,} — {reason}")
                continue
            notify_all(item, rule, dry_run=dry_run)
            notified += 1

        if mock_data is None and idx < len(rules) - 1:
            time.sleep(delay)

    if not dry_run:
        save_seen(seen_path, seen)
    else:
        print(f"[DRY-RUN] seenファイルは更新していません（通知対象: {notified}件）")
    return notified


def main() -> int:
    load_dotenv(DEFAULT_ENV)
    parser = argparse.ArgumentParser(description="メルカリ新着監視＆Discord/LINE通知ボット（通知専用）")
    parser.add_argument("--watchlist", type=Path, default=DEFAULT_WATCHLIST, help="監視リストJSONのパス")
    parser.add_argument("--seen", type=Path, default=DEFAULT_SEEN, help="通知済みID保存ファイルのパス")
    parser.add_argument("--once", action="store_true", help="1回だけチェックして終了（タスクスケジューラ用）")
    parser.add_argument("--dry-run", action="store_true", help="通知送信・seen更新をせず標準出力のみ")
    parser.add_argument("--mock-file", type=Path, default=None, help="テスト用モックJSONを読み込んで動作確認")
    args = parser.parse_args()

    if not args.watchlist.exists():
        print(f"[ERROR] 監視リストが見つかりません: {args.watchlist}", file=sys.stderr)
        return 1

    config = json.loads(args.watchlist.read_text(encoding="utf-8"))
    mock_data = load_mock_items(args.mock_file) if args.mock_file else None
    interval = max(300, int(config.get("poll_interval_seconds", 900)))

    try:
        if args.once or mock_data is not None:
            run_cycle(config, args.seen, dry_run=args.dry_run, mock_data=mock_data)
            return 0

        print(f"監視開始（間隔: {interval}秒、Ctrl+C で停止）")
        while True:
            run_cycle(config, args.seen, dry_run=args.dry_run, mock_data=None)
            print(f"次回チェックまで {interval} 秒待機します...")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n停止しました。")
        return 0
    except RuntimeError as exc:
        print(f"[STOP] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
