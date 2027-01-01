"""watcher.py のテスト（サイトには接続しない）。

実行: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import watcher as w  # noqa: E402


def q(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


class CalcTest(unittest.TestCase):
    def test_profit_matches_known_cards(self):
        # 会話中で手計算した値と一致すること
        self.assertEqual(w.calc_profit(7500, 3500, 750), 2125)
        self.assertEqual(w.calc_profit(6800, 2500, 750), 2530)
        self.assertEqual(w.calc_profit(9400, 4999, 750), 2241)

    def test_max_buy(self):
        self.assertEqual(w.calc_max_buy(7500, 750, 3000), 2625)
        self.assertEqual(w.calc_max_buy(6800, 750, 3000), 2030)
        self.assertEqual(w.calc_max_buy(9400, 750, 3000), 4240)

    def test_to_int_handles_japanese_input(self):
        self.assertEqual(w.to_int("３，５００円"), 3500)
        self.assertEqual(w.to_int("¥4,999"), 4999)
        self.assertEqual(w.to_int(""), 0)
        self.assertEqual(w.to_int(None, 7), 7)
        self.assertEqual(w.to_int(True, 5), 5)


class UrlTest(unittest.TestCase):
    def test_minus_words_move_to_exclude_keyword(self):
        url = "https://jp.mercari.com/search?keyword=POLO+SPORT+%E3%83%80%E3%82%A6%E3%83%B3+-%E3%82%AD%E3%83%83%E3%82%BA+-%E9%A2%A8&status=on_sale"
        out = q(w.normalize_search_url(url))
        self.assertEqual(out["keyword"], ["POLO SPORT ダウン"])
        self.assertEqual(out["exclude_keyword"], ["キッズ 風"])
        self.assertEqual(out["status"], ["on_sale"])

    def test_existing_exclude_is_merged_without_duplicates(self):
        url = "https://jp.mercari.com/search?keyword=STUSSY%20-%E3%82%AD%E3%83%83%E3%82%BA&exclude_keyword=%E3%82%AD%E3%83%83%E3%82%BA%20%E5%AD%90%E4%BE%9B"
        out = q(w.normalize_search_url(url))
        self.assertEqual(out["exclude_keyword"], ["キッズ 子供"])

    def test_clean_url_keeps_all_params(self):
        url = "https://jp.mercari.com/search?keyword=STUSSY&status=sold_out%7Ctrading&item_condition_id=1,2,3"
        out = q(w.normalize_search_url(url))
        self.assertEqual(out["status"], ["sold_out|trading"])
        self.assertEqual(out["item_condition_id"], ["1,2,3"])
        self.assertNotIn("exclude_keyword", out)

    def test_watchlist_urls_have_no_minus_words(self):
        data = json.loads((Path(w.__file__).parent / "watchlist.json").read_text(encoding="utf-8"))
        for rule in data["items"]:
            kw = q(rule["url"]).get("keyword", [""])[0]
            self.assertFalse(any(t.startswith("-") for t in kw.split()), rule["name"])


class TileTest(unittest.TestCase):
    def test_normal_tile(self):
        item = w.listing_from_tile({
            "href": "/item/m28938620896",
            "name": "VISION STREET WEAR コーチジャケット XL",
            "price": "¥\n2,800",
            "img": "https://static.mercdn.net/thumb/item/webp/m28938620896_1.jpg?1798811765",
        })
        self.assertEqual(item.item_id, "m28938620896")
        self.assertEqual(item.price, 2800)
        self.assertFalse(item.is_auction)
        self.assertEqual(item.url, "https://jp.mercari.com/item/m28938620896")
        self.assertTrue(item.image_url.endswith("_1.jpg"))

    def test_auction_tile(self):
        item = w.listing_from_tile({"href": "/item/m47160888096", "name": "Stussy", "price": "現在 ¥\n4,500"})
        self.assertTrue(item.is_auction)
        keep, reason = w.should_keep(item, {"max_price": 4999})
        self.assertFalse(keep)
        self.assertEqual(reason, "オークション")

    def test_shops_tile_and_alt_fallback(self):
        item = w.listing_from_tile({"href": "/shops/product/2JbdZZv5jTuBpqbRw78BHo", "alt": "NIKE ACG スウェットのサムネイル", "price": "¥3,879"})
        self.assertEqual(item.url, "https://jp.mercari.com/shops/product/2JbdZZv5jTuBpqbRw78BHo")
        self.assertEqual(item.title, "NIKE ACG スウェット")

    def test_broken_tiles_are_ignored(self):
        self.assertIsNone(w.listing_from_tile({"href": "/user/profile/1", "price": "¥100"}))
        self.assertIsNone(w.listing_from_tile({"href": "/item/m1", "price": "売り切れ"}))


class FilterTest(unittest.TestCase):
    def test_default_excludes_apply_when_rule_has_none(self):
        item = w.Listing("m1", "POLO SPORT ダウン キッズ 140", 2900, "u")
        self.assertEqual(w.should_keep(item, {}), (False, "除外ワード"))

    # 2027-01-02 2:31 の実際の実行で「Polo Sport Ralph Lauren ダウンジャケット 140 青」（3,300円）を通知した。
    # 140 は子どものサイズだが「キッズ」と書かれていなかった。
    def test_kids_sizes_without_the_word_kids(self):
        rule = {"require": [["POLO SPORT"], ["ダウン"]]}
        for title in ["Polo Sport Ralph Lauren ダウンジャケット 140 青", "POLO SPORT ダウン 150cm", "POLO SPORT ダウン サイズ130", "POLO SPORT ダウン 100"]:
            self.assertEqual(w.title_ok(w.Listing("m1", title, 3300, "u"), rule), (False, "子どものサイズ"), title)
        # 年代・素材・羽毛の割合の数字は外さない
        for title in ["POLO SPORT ダウン 90s L", "90's POLO SPORT ダウン", "POLO SPORT 1990 ダウン M", "POLO SPORT ダウン90 フェザー10 XL",
                      "POLO SPORT ダウン 綿100%", "POLO SPORT ダウンジャケット L 80年代", "ＰＯＬＯ ＳＰＯＲＴ ダウン Ｌ"]:
            self.assertEqual(w.title_ok(w.Listing("m1", title, 3300, "u"), rule), (True, "OK"), title)
        self.assertTrue(w.title_ok(w.Listing("m1", "POLO SPORT ダウン 140", 3300, "u"), {**rule, "exclude_kids_sizes": False})[0])

    def test_old_false_notice_is_dropped_after_filter_fix(self):
        rule = {"name": "POLO SPORT ダウン", "url": "https://jp.mercari.com/search?keyword=POLO%20SPORT", "require": [["POLO SPORT"]]}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = dict(seen_path=d / "s.json", status_path=d / "st.json", widget_path=d / "w.json", cards_path=d / "c.json")
            old = [{"id": "m97453299960", "title": "Polo Sport Ralph Lauren ダウンジャケット 140 青", "rule": rule["name"], "price": 3300},
                   {"id": "m2", "title": "POLO SPORT ダウン L", "rule": rule["name"], "price": 3000},
                   {"id": "m3", "title": "何か 140", "rule": "値下げ待ちの候補", "price": 2000}]
            paths["status_path"].write_text(json.dumps({"recent": old}, ensure_ascii=False), encoding="utf-8")
            original, w.SLEEP = w.SLEEP, lambda s: None
            try:
                st = w.run_cycle({"items": [rule]}, fetcher=lambda url: [w.Listing("m2", "POLO SPORT ダウン L", 3000, "u")], **paths)
            finally:
                w.SLEEP = original
            self.assertEqual([e["id"] for e in st["recent"]], ["m2", "m3"])

    def test_price_limit(self):
        item = w.Listing("m1", "POLO SPORT ダウン", 6800, "u")
        self.assertEqual(w.should_keep(item, {"max_price": 4999}), (False, "価格上限超え"))

    # 2027-01-02 の実際の検索で「STUSSY コーチジャケット」に Levi's の Tシャツ（750円）が混ざっていた。
    # 売値7,500円で計算すると利益4,875円になり、誤って通知してしまうため、商品名でも確かめる。
    STUSSY = {
        "url": "https://jp.mercari.com/search?keyword=STUSSY%20%E3%82%B3%E3%83%BC%E3%83%81%E3%82%B8%E3%83%A3%E3%82%B1%E3%83%83%E3%83%88",
        "require": [["STUSSY", "ステューシー"], ["コーチ", "COACH"]],
    }

    def test_unrelated_brand_is_dropped(self):
        item = w.Listing("m36253317924", "Levi's リーバイス ロゴプリント Tシャツ ホワイト", 750, "u")
        self.assertEqual(w.should_keep(item, self.STUSSY), (False, "商品名が条件と違う"))
        item = w.Listing("m28938620896", "VISION STREET WEAR コーチジャケット グレンチェック XL", 2800, "u")
        self.assertEqual(w.should_keep(item, self.STUSSY), (False, "商品名が条件と違う"))

    def test_spelling_variants_match(self):
        for title in ["Stussy コーチジャケット S", "ｓｔｕｓｓｙ　ｺｰﾁｼﾞｬｹｯﾄ", "ステューシー COACH JACKET", "stussy coach jkt"]:
            self.assertEqual(w.should_keep(w.Listing("m1", title, 3000, "u"), self.STUSSY), (True, "OK"), title)

    def test_default_requirement_comes_from_keyword(self):
        rule = {"url": "https://jp.mercari.com/search?keyword=POLO%20SPORT%20%E3%83%80%E3%82%A6%E3%83%B3"}
        self.assertEqual(w.required_groups(rule), [["polo"], ["sport"], ["ダウン"]])
        self.assertEqual(w.should_keep(w.Listing("m1", "polo sport ダウンジャケット", 3000, "u"), rule), (True, "OK"))
        self.assertEqual(w.should_keep(w.Listing("m1", "ラルフローレン ダウン", 3000, "u"), rule), (False, "商品名が条件と違う"))

    def test_watchlist_rules_have_requirements(self):
        data = json.loads((Path(__file__).resolve().parents[1] / "watchlist.json").read_text(encoding="utf-8"))
        for rule in data["items"]:
            self.assertTrue(w.required_groups(rule), rule["name"])


class CurrencyTest(unittest.TestCase):
    def test_dollar_tiles_are_not_read_as_yen(self):
        # GitHub のサーバー（米国）から見た実際のマス（2027-01-02）。22.58 を 2258円 などと読まないこと
        row = {"href": "/item/m53514614707", "name": "90s POLOSPORT チェック柄 ネルシャツ サイズ170",
               "price": "US$\n22.58", "alt": "", "img": ""}
        self.assertIsNone(w.parse_price(row["price"]))
        self.assertIsNone(w.listing_from_tile(row))

    def test_yen_tile(self):
        row = {"href": "/item/m53514614707", "name": "x", "price": "¥\n3,500", "alt": "", "img": ""}
        self.assertEqual(w.listing_from_tile(row).price, 3500)


class BlockTest(unittest.TestCase):
    def test_status_codes(self):
        self.assertTrue(w.is_blocked_page("", "", 403))
        self.assertTrue(w.is_blocked_page("", "", 429))
        self.assertFalse(w.is_blocked_page("メルカリ", "商品一覧", 200))

    def test_captcha_text(self):
        self.assertTrue(w.is_blocked_page("Just a moment", "Please verify you are human", 200))


class CycleTest(unittest.TestCase):
    RULE = {
        "name": "POLO SPORT ダウン",
        "url": "https://jp.mercari.com/search?keyword=POLO%20SPORT%20%E3%83%80%E3%82%A6%E3%83%B3",
        "max_price": 4999,
        "target_resale": 14000,
        "shipping_cost": 850,
        "min_profit": 3000,
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.paths = dict(
            seen_path=d / "seen.json",
            status_path=d / "status.json",
            widget_path=d / "widget.json",
            cards_path=d / "cards.json",
        )
        self.paths["cards_path"].write_text(json.dumps({
            "min_profit": 3000,
            "items": [
                {"title": "A", "price": 2500, "resale": 6800, "shipping": 750, "url": "https://jp.mercari.com/item/m1"},
                {"title": "B", "price": 1000, "resale": 9000, "shipping": 750, "url": "https://jp.mercari.com/item/m2"},
                {"title": "C", "price": 1000, "resale": 9000, "shipping": 750, "state": "sold", "url": "x"},
            ],
        }, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, listings):
        return w.run_cycle({"items": [self.RULE]}, mock_data={self.RULE["name"]: listings}, **self.paths)

    def test_first_run_only_records(self):
        first = [w.Listing("m1", "90s POLO SPORT ダウン M", 4500, "https://jp.mercari.com/item/m1")]
        status = self.run_with(first)
        self.assertTrue(status["ok"])
        self.assertEqual(status["rules"][0]["matched"], 0)
        self.assertTrue(status["rules"][0]["seeded"])
        self.assertEqual(status["recent"], [])

    def test_second_run_notifies_only_new_good_items(self):
        self.run_with([w.Listing("m1", "古い出品", 4000, "u1")])
        status = self.run_with([
            w.Listing("m1", "古い出品", 4000, "u1"),
            w.Listing("m2", "90s POLO SPORT ダウン M", 4500, "https://jp.mercari.com/item/m2"),
            w.Listing("m3", "POLO SPORT ダウン L", 3200, "u3", is_auction=True),
            w.Listing("m4", "POLO SPORT ダウン キッズ", 2900, "u4"),
        ])
        rule = status["rules"][0]
        self.assertEqual(rule["new"], 3)
        self.assertEqual(rule["matched"], 1)
        self.assertEqual(rule["skipped"], {"オークション": 1, "除外ワード": 1})
        entry = status["recent"][0]
        self.assertEqual(entry["id"], "m2")
        self.assertEqual(entry["profit"], w.calc_profit(14000, 4500, 850))
        self.assertEqual(entry["max_buy"], w.calc_max_buy(14000, 850, 3000))
        # 3回目は同じ商品で再通知しない
        status = self.run_with([w.Listing("m2", "90s POLO SPORT ダウン M", 4500, "u2")])
        self.assertEqual(status["rules"][0]["matched"], 0)
        self.assertEqual(len(status["recent"]), 1)

    def test_files_are_written_and_widget_is_small(self):
        self.run_with([])
        saved = json.loads(self.paths["status_path"].read_text(encoding="utf-8"))
        self.assertEqual(saved["message"], "正常")
        widget = json.loads(self.paths["widget_path"].read_text(encoding="utf-8"))
        self.assertEqual(widget["candidates"]["qualified"], 1)  # B だけが 3,000円以上
        self.assertEqual(widget["candidates"]["waiting"], 1)    # A（C は売り切れなので除外）
        self.assertEqual(widget["candidates"]["top"][0]["title"], "B")
        self.assertLess(len(json.dumps(widget, ensure_ascii=False).encode()), 4000)

    def test_one_failed_search_does_not_stop_others(self):
        rules = [dict(self.RULE, name="壊れた検索"), dict(self.RULE, name="正常な検索")]

        calls = []

        def mixed(url):
            calls.append(url)
            if len(calls) == 1:
                raise w.FetchError("読み込み失敗")
            return []

        waits = []
        original, w.SLEEP = w.SLEEP, waits.append
        try:
            status = w.run_cycle({"items": rules, "delay_between_queries_seconds": 0}, fetcher=mixed, **self.paths)
        finally:
            w.SLEEP = original
        self.assertEqual(len(calls), 2)
        self.assertEqual(waits, [5])  # 失敗の後でも最低5秒あける
        self.assertFalse(status["ok"])
        self.assertEqual(status["message"], "1件の検索で取得に失敗しました")

    def test_empty_seen_record_counts_as_first_run(self):
        # クラウドで0件だった回の後、seen_items.json に {} が残っていた（2027-01-02）。
        # 次の回で今ある出品をすべて通知してしまわないこと
        self.paths["seen_path"].write_text(json.dumps({"version": 2, "rules": {self.RULE["name"]: {}}}), encoding="utf-8")
        status = self.run_with([w.Listing("m2", "90s POLO SPORT ダウン M", 4500, "u2")])
        self.assertTrue(status["rules"][0]["seeded"])
        self.assertEqual(status["rules"][0]["matched"], 0)

    def test_zero_results_are_not_saved_as_seen(self):
        self.run_with([])
        seen = json.loads(self.paths["seen_path"].read_text(encoding="utf-8"))
        self.assertNotIn(self.RULE["name"], seen["rules"])

    def test_all_empty_is_not_reported_as_normal(self):
        # GitHub のサーバーからは4つの検索がすべて0件になり、それでも「正常」と出ていた
        rules = [dict(self.RULE, name="1"), dict(self.RULE, name="2")]
        original, w.SLEEP = w.SLEEP, lambda s: None
        try:
            status = w.run_cycle({"items": rules}, fetcher=lambda url: [], **self.paths)
        finally:
            w.SLEEP = original
        self.assertFalse(status["ok"])
        self.assertEqual(status["message"], w.ALL_EMPTY_MESSAGE)
        widget = json.loads(self.paths["widget_path"].read_text(encoding="utf-8"))
        self.assertFalse(widget["check_ok"])

    def test_block_stops_remaining_searches(self):
        rules = [dict(self.RULE, name="1"), dict(self.RULE, name="2")]
        calls = []

        def blocked(url):
            calls.append(url)
            raise w.BlockedError("アクセス制限を検知しました（HTTP 403）")

        status = w.run_cycle({"items": rules}, fetcher=blocked, **self.paths)
        self.assertEqual(len(calls), 1)
        self.assertTrue(status["message"].startswith("止めました"))
        self.assertEqual(status["rules"][1]["error"], "アクセス制限のため未確認")

    def test_disabled_rule_is_skipped(self):
        status = w.run_cycle({"items": [dict(self.RULE, enabled=False)]}, mock_data={}, **self.paths)
        self.assertEqual(status["rules"], [])
        self.assertEqual(status["message"], "監視する検索がありません")

    def test_old_seen_format_is_accepted(self):
        self.paths["seen_path"].write_text("[]", encoding="utf-8")
        status = self.run_with([w.Listing("m9", "x", 1000, "u")])
        self.assertTrue(status["rules"][0]["seeded"])


class CardWatchTest(unittest.TestCase):
    """値下げ待ちの候補の見張り（商品ページを見るだけ）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.paths = dict(seen_path=d / "seen.json", status_path=d / "status.json",
                          widget_path=d / "widget.json", cards_path=d / "cards.json")
        # 実際の候補と同じ数字: 仕入2,500 売値6,800 送料750 → 上限 2,030円
        self.paths["cards_path"].write_text(json.dumps({"min_profit": 3000, "items": [
            {"title": "STUSSY 白コーチ", "price": 2500, "resale": 6800, "shipping": 750, "state": "wait",
             "url": "https://jp.mercari.com/item/m17632161253"},
            {"title": "売り切れ済み", "price": 1000, "resale": 9000, "shipping": 750, "state": "sold",
             "url": "https://jp.mercari.com/item/m1"},
        ]}, ensure_ascii=False), encoding="utf-8")
        self.sent = []
        self._orig = (w.send_notifications, w.SLEEP)
        w.send_notifications = lambda e: self.sent.append(e) or []
        w.SLEEP = lambda s: None

    def tearDown(self):
        w.send_notifications, w.SLEEP = self._orig
        self.tmp.cleanup()

    def run_once(self, page):
        calls = []

        def item_fetcher(url):
            calls.append(url)
            return dict(page)
        status = w.run_cycle({"items": []}, fetcher=lambda u: [], item_fetcher=item_fetcher, **self.paths)
        return status, calls

    def widget(self):
        return json.loads(self.paths["widget_path"].read_text(encoding="utf-8"))

    def test_sold_cards_are_not_visited(self):
        _, calls = self.run_once({"price": 2500, "state": "on_sale"})
        self.assertEqual(calls, ["https://jp.mercari.com/item/m17632161253"])

    def test_no_notice_while_above_limit(self):
        status, _ = self.run_once({"price": 2300, "state": "on_sale"})
        self.assertEqual(self.sent, [])
        top = self.widget()["candidates"]["top"][0]
        self.assertEqual((top["price"], top["profit"]), (2300, 2730))  # 最新の価格で計算
        self.assertEqual(status["cards"]["m17632161253"]["price"], 2300)

    def test_price_drop_notifies_once(self):
        self.run_once({"price": 2500, "state": "on_sale"})
        self.run_once({"price": 2030, "state": "on_sale"})   # ちょうど上限 → 利益 3,000円
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((self.sent[0]["profit"], self.sent[0]["rule"]), (3000, "値下げ待ちの候補"))
        self.run_once({"price": 2030, "state": "on_sale"})   # 同じ価格ではもう知らせない
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.widget()["candidates"]["qualified"], 1)

    def test_sold_out_card_leaves_widget(self):
        self.run_once({"price": 2500, "state": "sold"})
        self.assertEqual(self.sent, [])
        self.assertEqual(self.widget()["candidates"]["top"], [])

    def test_item_page_parsing(self):
        self.assertEqual(w.item_state_from_page({"price": "¥2,500", "button": "購入手続きへ"}), {"price": 2500, "state": "on_sale"})
        self.assertEqual(w.item_state_from_page({"price": "¥2,500", "button": "売り切れました"})["state"], "sold")
        self.assertEqual(w.item_state_from_page({"price": "現在 ¥3,200", "button": "入札する"})["state"], "auction")
        with self.assertRaises(w.FetchError):
            w.item_state_from_page({"price": "US$ 16.13", "button": "購入手続きへ"})


class MarketTest(unittest.TestCase):
    RULE = {
        "name": "STUSSY コーチジャケット",
        "url": "https://jp.mercari.com/search?keyword=STUSSY%20%E3%82%B3%E3%83%BC%E3%83%81%E3%82%B8%E3%83%A3%E3%82%B1%E3%83%83%E3%83%88"
               "&exclude_keyword=%E3%82%AD%E3%83%83%E3%82%BA&status=on_sale&price_max=4999&category_id=2&shipping_payer_id=2",
        "require": [["STUSSY"], ["コーチ"]],
    }

    def test_sold_url_drops_buy_limits(self):
        p = q(w.sold_search_url(self.RULE["url"]))
        self.assertEqual(p["status"], ["sold_out"])
        self.assertNotIn("price_max", p)
        self.assertNotIn("shipping_payer_id", p)
        self.assertEqual(p["category_id"], ["2"])
        self.assertEqual(p["exclude_keyword"], ["キッズ"])

    def test_summary_uses_only_matching_titles(self):
        items = [w.Listing(f"m{i}", "STUSSY コーチジャケット", price, "u") for i, price in enumerate([5000, 6800, 7200, 9000, 12000])]
        items.append(w.Listing("m9", "Levi's Tシャツ", 800, "u"))            # 関係ない商品は数えない
        items.append(w.Listing("m8", "STUSSY コーチジャケット", 100, "u", is_auction=True))
        self.assertEqual(w.summarize_market(items, self.RULE), {"count": 5, "median": 7200, "low": 6800, "high": 9000})
        self.assertEqual(w.summarize_market([], self.RULE), {"count": 0})
        # 件数が少なくても、中央値が幅の外に出ない
        for n in range(1, 30):
            got = w.summarize_market([w.Listing(f"m{i}", "STUSSY コーチ", 1000 + i * 137, "u") for i in range(n)], self.RULE)
            self.assertLessEqual(got["low"], got["median"], n)
            self.assertLessEqual(got["median"], got["high"], n)

    def test_market_checked_once_a_day(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = dict(seen_path=d / "s.json", status_path=d / "st.json", widget_path=d / "w.json", cards_path=d / "c.json")
            calls = []

            def fetcher(url):
                calls.append(url)
                return [w.Listing("m1", "STUSSY コーチ", 6000, "u"), w.Listing("m2", "STUSSY コーチ", 8000, "u")]
            original, w.SLEEP = w.SLEEP, lambda s: None
            try:
                st = w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                self.assertEqual(st["market"][self.RULE["name"]]["median"], 7000)
                self.assertEqual(len(calls), 2)          # 検索 + 相場
                st = w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                self.assertEqual(len(calls), 3)          # 2回目は相場を見に行かない
                self.assertEqual(st["market"][self.RULE["name"]]["median"], 7000)  # 前回の結果を残す
            finally:
                w.SLEEP = original

    def test_failed_market_check_keeps_old_numbers_and_retries(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = dict(seen_path=d / "s.json", status_path=d / "st.json", widget_path=d / "w.json", cards_path=d / "c.json")
            sold_calls = []
            fail = {"on": False}

            def fetcher(url):
                if "sold_out" in url:
                    sold_calls.append(url)
                    if fail["on"]:
                        raise w.FetchError("タイムアウト")
                return [w.Listing("m1", "STUSSY コーチ", 6000, "u"), w.Listing("m2", "STUSSY コーチ", 8000, "u")]
            original, w.SLEEP = w.SLEEP, lambda s: None
            try:
                w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                st = json.loads(paths["status_path"].read_text(encoding="utf-8"))
                old = "2020-01-01T00:00:00+09:00"
                st["market"][self.RULE["name"]]["checked_at"] = old   # 1日以上前にする
                paths["status_path"].write_text(json.dumps(st), encoding="utf-8")
                fail["on"] = True
                st = w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                kept = st["market"][self.RULE["name"]]
                self.assertEqual(kept["median"], 7000)      # 前の相場は消さない
                self.assertEqual(kept["checked_at"], old)   # 確認日時は進めない
                self.assertIn("error", kept)
                fail["on"] = False
                st = w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                self.assertEqual(len(sold_calls), 3)        # 次の回にもう一度調べる
                self.assertNotIn("error", st["market"][self.RULE["name"]])
            finally:
                w.SLEEP = original

    def test_changed_search_url_is_checked_again(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = dict(seen_path=d / "s.json", status_path=d / "st.json", widget_path=d / "w.json", cards_path=d / "c.json")
            sold_calls = []

            def fetcher(url):
                if "sold_out" in url:
                    sold_calls.append(url)
                return [w.Listing("m1", "STUSSY コーチ", 6000, "u")]
            original, w.SLEEP = w.SLEEP, lambda s: None
            try:
                w.run_cycle({"items": [self.RULE]}, fetcher=fetcher, check_market=True, **paths)
                changed = {**self.RULE, "url": self.RULE["url"] + "&item_condition_id=1"}
                w.run_cycle({"items": [changed]}, fetcher=fetcher, check_market=True, **paths)
                self.assertEqual(len(sold_calls), 2)
            finally:
                w.SLEEP = original


class MainTest(unittest.TestCase):
    def test_mock_dry_run_exit_code(self):
        root = Path(w.__file__).parent
        code = w.main(["--watchlist", str(root / "watchlist.json"), "--mock-file", str(root / "mock_items.json"), "--dry-run"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
