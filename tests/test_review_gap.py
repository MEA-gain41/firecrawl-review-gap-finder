"""Offline tests. No key, no credits, no network: python -m unittest discover tests"""
import argparse
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import review_gap as g  # noqa: E402

NOW_MS = 1797359926369  # Dec 2026


def make_args(**k):
    base = dict(type="plumber", town="Bryan OH", category=None, any_category=False, under=100, min_score=3,
                leader=None, my_name="Pat", my_business="Pat's Reviews", my_address="1 Main St", lat=None,
                lon=None, radius_km=30, pages=1, trend_all=False, no_site_check=False, fresh=False)
    base.update(k)
    return argparse.Namespace(**base)


def biz(fid, reviews, cats=("Plumber",), rating=5, website=None, name=None):
    return {"feature_id": fid, "name": name or "Biz " + fid, "categories": list(cats), "review_count": reviews,
            "rating": rating, "website": website, "business_status": "operational"}


TREND = {"months": [{"month": "2026-01", "review_count": 1}], "summary": {"owner_response_rate": 0}}


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def put(self, path, obj):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            json.dump(obj, f)

    def score(self, results, trends=(), sites=None, **k):
        self.put("search.json", {"observed_at_ms": NOW_MS, "results": results})
        for fid in trends:
            self.put("trends/%s.json" % fid, TREND)
        for fid, links in (sites or {}).items():
            self.put("sites/%s.json" % fid, {"status": 200, "links": links})
        leader, rows = g.score(self.dir, make_args(**k))
        return leader, {r["name"]: r for r in rows}


class Categories(unittest.TestCase):
    def test_everyday_words_match_google_categories(self):
        for kind, cat in [("roofer", "Roofing contractor"), ("roofers", "Roofing contractor"),
                          ("landscaping", "Landscaper"), ("salons", "Hair salon"),
                          ("heating and cooling", "HVAC contractor"), ("HVAC", "Heating contractor"),
                          ("heating & cooling company", "HVAC contractor"), ("plumbing", "Plumber"),
                          ("handyman", "Handyman/Handywoman/Handyperson"), ("tree service", "Tree service"),
                          ("dentists", "Dental clinic"), ("auto repair", "Auto repair shop"),
                          ("house cleaning", "House cleaning service")]:
            self.assertTrue(g.category_matches(cat, kind), (kind, cat))

    def test_types_not_in_the_list_still_match(self):
        for kind, cat in [("locksmiths", "Locksmith"), ("photographer", "Photography service"),
                          ("bakeries", "Bakery"), ("junk removal", "Junk removal service")]:
            self.assertTrue(g.category_matches(cat, kind), (kind, cat))

    def test_unrelated_and_supply_stores_do_not_match(self):
        for kind, cat in [("plumber", "Plumbing supply store"), ("roofer", "Roofing supply store"),
                          ("roofer", "General contractor"), ("tree service", "Lawn care service"),
                          ("locksmith", "Locksmith supply store"), ("barber", "Barbecue restaurant")]:
            self.assertFalse(g.category_matches(cat, kind), (kind, cat))

    def test_listing_with_no_category_goes_by_name(self):
        rows = [biz("a", None, cats=(), name="Oak Tree Service Llc"), biz("b", None, cats=(), name="Corner Cafe")]
        kept = g.filter_businesses(rows, make_args(type="tree service"))
        self.assertEqual([b["feature_id"] for b in kept], ["a"])


class Scoring(Folder):
    def test_no_website_beats_a_plain_website(self):
        _, r = self.score([biz("lead", 400), biz("none", 6), biz("plain", 6, website="https://x.com")],
                          trends=["none", "plain"], sites={"plain": ["https://x.com/about"]})
        self.assertGreater(r["Biz none"]["score"], r["Biz plain"]["score"])

    def test_zero_reviews_is_not_below_one_old_review(self):
        _, r = self.score([biz("lead", 400), biz("zero", None, rating=None), biz("one", 1)], trends=["one"])
        self.assertGreaterEqual(r["Biz zero"]["score"], r["Biz one"]["score"])
        self.assertIn("no reviews yet", r["Biz zero"]["why"])

    def test_leader_can_be_chosen(self):
        rows = [biz("a", 400, name="Big Lawn Co"), biz("b", 90, name="Real Plumber"), biz("c", 6)]
        leader, r = self.score(rows, leader="real plumber")
        self.assertEqual(leader["name"], "Real Plumber")
        self.assertEqual(r["Biz c"]["leader_reviews"], 90)
        with self.assertRaises(SystemExit):
            self.score(rows, leader="nobody")

    def test_nothing_matching_says_what_google_calls_them(self):
        with self.assertRaises(SystemExit) as e:
            self.score([biz("a", 4, cats=["Bakery"])])
        self.assertIn("Bakery", str(e.exception))


class Links(unittest.TestCase):
    def test_booking(self):
        for l in ["https://x.com/book-online", "https://x.com/schedule", "https://calendly.com/pat",
                  "https://x.com/#appointment", "https://book.x.com/", "https://clienthub.getjobber.com/abc"]:
            self.assertTrue(g.is_booking(l), l)
        for l in ["https://x.com/bookkeeping", "https://facebook.com/x", "https://x.com/books", "tel:4195550100",
                  "https://x.com/blog/how-to-schedule-your-tree-trimming", "https://[bad"]:
            self.assertFalse(g.is_booking(l), l)

    def test_social(self):
        self.assertTrue(g.is_social("https://www.facebook.com/pats"))
        self.assertFalse(g.is_social("https://www.facebook.com/sharer/sharer.php?u=x"))
        self.assertFalse(g.is_social("https://notfacebook.com/pats"))


class Emails(Folder):
    def test_group_names(self):
        for kind, want in [("handyman", "handymen"), ("HVAC", "heating and cooling companies"), ("bakery", "bakeries"),
                           ("locksmith", "locksmiths"), ("junk removal", "junk removal businesses")]:
            self.assertEqual(g.group_name(kind), want)

    def test_town_names(self):
        for town, want in [("Angola IN", "Angola"), ("Bryan, Ohio", "Bryan"), ("Bryan Ohio", "Bryan"),
                           ("Bryan OH 43506", "Bryan"), ("Charleston West Virginia", "Charleston"),
                           ("Port Washington", "Port Washington"), ("New York", "New York"), ("Ohio City", "Ohio City")]:
            self.assertEqual(g.town_name(town), want)

    def test_email_has_sender_address_opt_out_and_a_kind_opening(self):
        _, r = self.score([biz("lead", 400), biz("x", 6, name="Example Plumbing LLC")], trends=["x"])
        e = r["Example Plumbing LLC"]["outreach"]
        for part in ("Hi Example Plumbing team,", "clearly like your work", "January 2026", "1 Main St", "no thanks", "Pat's Reviews"):
            self.assertIn(part, e)

    def test_email_with_no_reviews_or_a_low_rating(self):
        _, r = self.score([biz("lead", 400), biz("zero", None, rating=None), biz("low", 9, rating=3.1)], trends=["low"])
        self.assertIn("didn't see any reviews yet", r["Biz zero"]["outreach"])
        self.assertNotIn("3.1", r["Biz low"]["outreach"])
        self.assertNotIn("clearly like", r["Biz low"]["outreach"])


class Spreadsheet(Folder):
    def test_odd_names_cannot_run_as_formulas(self):
        for bad in ('=HYPERLINK("http://x.com")', "+cmd", "-2+3+cmd", "@SUM(A1)", " =1+1", "\t=1+1"):
            self.assertEqual(g.cell(bad), "'" + bad)
        for fine in ("Pat's Plumbing", "A-1 Plumbing", "(555) 010-0001", "+1 555-010-0001", "", 12, 4.5, None):
            self.assertEqual(g.cell(fine), fine)

    def test_the_saved_file_uses_the_safe_version(self):
        leader, r = self.score([biz("lead", 400), biz("x", 6, name="=1+1")])
        g.write(self.dir, leader, list(r.values()), make_args(), None)
        with open(os.path.join(self.dir, "prospects.csv"), encoding="utf-8-sig", newline="") as f:
            self.assertEqual(next(csv.DictReader(f))["name"], "'=1+1")

    def test_missing_website_is_only_claimed_for_the_google_listing(self):
        _, r = self.score([biz("lead", 400), biz("x", 6)])
        self.assertIn("no website listed on Google", r["Biz x"]["why"])


class Runs(Folder):
    """A pretend Firecrawl that can be told to fail."""

    def run_fetch(self, results, fail=(), **k):
        self.calls = []

        def post(key, body):
            if "url" in body:
                kind = "site"
            else:
                kind = body["alexandria"][0]["capability"].split("/")[1]
            self.calls.append(kind)
            if kind in fail:
                raise g.CallFailed("pretend failure", fatal=fail[kind] if isinstance(fail, dict) else False)
            if kind == "site":
                return {"data": {"links": ["https://x.com/book"], "metadata": {"statusCode": 200, "creditsUsed": 1}}}
            if kind == "search":
                item = {"data": {"results": results, "observed_at_ms": NOW_MS, "has_more": False}}
                return {"data": {"alexandria": [item]}, "receipt": {"creditsUsed": 10}}
            n = len(body["alexandria"])
            return {"data": {"alexandria": [{"data": TREND}] * n}, "receipt": {"creditsUsed": 5 * n}}

        with mock.patch.object(g, "_post", post), mock.patch.dict(os.environ, {"FIRECRAWL_API_KEY": "x"}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            spent = g.fetch(make_args(**k), self.dir)
        self.said = out.getvalue()
        return spent

    ROWS = [biz("lead", 400), biz("a", 6, website="https://a.com"), biz("b", 9), biz("zero", None, rating=None)]

    def test_full_run_and_free_repeat(self):
        self.assertEqual(self.run_fetch(self.ROWS)["total"], 21)  # 10 + 2 trends (zero reviews skipped) + 1 site
        self.assertEqual(self.run_fetch(self.ROWS)["total"], 21)
        self.assertEqual(self.calls, [])
        self.run_fetch(self.ROWS, fresh=True)
        self.assertEqual(self.calls, ["search", "rating_trend", "site"])

    def test_failed_review_check_keeps_going_then_only_that_is_retried(self):
        self.run_fetch(self.ROWS, fail=["rating_trend"])
        self.assertEqual(self.calls, ["search", "rating_trend", "site"])
        self.assertIn("didn't finish", self.said)
        _, rows = g.score(self.dir, make_args())
        self.assertIn("couldn't check", [r["newest_review"] for r in rows])
        self.assertEqual(self.run_fetch(self.ROWS)["total"], 21)
        self.assertEqual(self.calls, ["rating_trend"])

    def test_blocked_website_is_retried(self):
        self.run_fetch(self.ROWS, fail=["site"])
        self.run_fetch(self.ROWS)
        self.assertEqual(self.calls, ["site"])

    def test_out_of_credits_stops_paid_checks_but_not_the_run(self):
        many = [biz("lead", 400)] + [biz("b%d" % i, 5) for i in range(45)]
        self.run_fetch(many, fail={"rating_trend": True})
        self.assertEqual(self.calls, ["search", "rating_trend"])

    def test_failed_search_says_so_and_saves_nothing(self):
        with self.assertRaises(SystemExit) as e:
            self.run_fetch(self.ROWS, fail=["search"])
        self.assertIn("Nothing was saved", str(e.exception))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "search.json")))

    def test_a_different_town_is_searched_again(self):
        self.run_fetch(self.ROWS)
        self.run_fetch(self.ROWS, town="Angola IN")
        self.assertIn("search", self.calls)


class Sample(unittest.TestCase):
    def test_published_sample_matches_the_code(self):
        root = os.path.dirname(HERE)
        sample = os.path.join(root, "examples", "sample-town")
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()), mock.patch.object(
                sys, "argv", ["review_gap.py", "score", "--data", os.path.join(sample, "raw"), "--type", "plumber",
                              "--town", "Sample Town OH", "--out", t]):
            g.main()
            for name in ("report.md", "prospects.csv"):
                with open(os.path.join(t, name), encoding="utf-8") as a, open(os.path.join(sample, name), encoding="utf-8") as b:
                    self.assertEqual(a.read(), b.read(), name)


if __name__ == "__main__":
    unittest.main()
