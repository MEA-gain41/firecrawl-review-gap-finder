#!/usr/bin/env python3
"""review-gap: find local businesses with weak Google reviews, using one Firecrawl key.

Two ways to run it:

  1. Fetch and score (needs FIRECRAWL_API_KEY):
       python3 review_gap.py run --type plumber --town "Bryan OH" --lat 41.4748 --lon -84.5525

  2. Score data you already saved (no key, no credits):
       python3 review_gap.py score --data examples/sample-town/raw --type plumber --town "Sample Town OH"

Standard library only. Python 3.8+.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

API = "https://api.firecrawl.dev/v2/scrape"

SOCIAL_HOSTS = ("facebook.com", "fb.com", "instagram.com")
BOOKING_HOSTS = (
    "calendly.com", "housecallpro.com", "servicetitan.com", "getjobber.com", "jobber.com",
    "acuityscheduling.com", "setmore.com", "vagaro.com", "booksy.com",
)
# Whole words in a link, so "bookkeeping" and "facebook" don't count as booking.
BOOKING_WORDS = {
    "book", "booking", "bookings", "booknow", "bookonline", "schedule", "scheduling", "schedulenow",
    "scheduleonline", "scheduleservice", "appointment", "appointments", "bookappointment",
}

# What people type -> the categories Google Maps really uses, and what to call the group in a message.
# Anything not listed falls back to matching on word stems (see category_matches).
TYPES = [
    (("plumber", "plumbing"), ("plumber",), "plumbers"),
    (("roofer", "roofing", "roof repair"), ("roofing contractor", "roofer"), "roofers"),
    (("electrician", "electrical"), ("electrician",), "electricians"),
    (("hvac", "heating and cooling", "heating and air", "heating and air conditioning", "air conditioning",
      "ac repair", "furnace repair", "heating"),
     ("hvac contractor", "heating contractor", "air conditioning contractor", "air conditioning repair service",
      "furnace repair service"), "heating and cooling companies"),
    (("landscaper", "landscaping", "landscape"), ("landscaper", "landscape designer"), "landscapers"),
    (("lawn care", "lawn mowing", "lawn"), ("lawn care service",), "lawn care companies"),
    (("tree service", "tree", "tree removal", "tree trimming", "arborist"),
     ("tree service", "arborist service"), "tree services"),
    (("handyman", "handymen", "handyperson"), ("handyman", "handyperson"), "handymen"),
    (("salon", "hair salon", "beauty salon", "hairdresser", "hair stylist"),
     ("hair salon", "beauty salon", "hairdresser"), "salons"),
    (("barber", "barber shop", "barbershop"), ("barber shop",), "barber shops"),
    (("nail salon", "nail", "nails"), ("nail salon",), "nail salons"),
    (("dentist", "dental", "dental office"), ("dentist", "dental clinic"), "dentists"),
    (("chiropractor", "chiropractic"), ("chiropractor",), "chiropractors"),
    (("house cleaning", "house cleaner", "home cleaning", "maid", "cleaning", "cleaner"),
     ("house cleaning service", "cleaning service"), "cleaning companies"),
    (("carpet cleaning", "carpet cleaner"), ("carpet cleaning service",), "carpet cleaners"),
    (("pressure washing", "power washing"), ("pressure washing service",), "pressure washing companies"),
    (("painter", "painting", "house painter"), ("painter", "painting"), "painters"),
    (("auto repair", "mechanic", "car repair", "auto shop"), ("auto repair shop", "mechanic"), "auto repair shops"),
    (("towing", "tow truck"), ("towing service",), "towing companies"),
    (("pest control", "exterminator"), ("pest control service",), "pest control companies"),
    (("concrete",), ("concrete contractor",), "concrete contractors"),
    (("fence", "fencing"), ("fence contractor",), "fence companies"),
    (("vet", "veterinarian", "animal hospital"), ("veterinarian", "animal hospital"), "vets"),
    (("groomer", "pet groomer", "dog groomer", "pet grooming", "dog grooming"), ("pet groomer",), "pet groomers"),
    (("massage", "massage therapist"), ("massage therapist", "massage spa"), "massage therapists"),
    (("mover", "moving"), ("mover", "moving company", "moving and storage service"), "movers"),
    (("general contractor", "contractor", "remodeler", "remodeling"),
     ("general contractor", "remodeler"), "contractors"),
]
FILLER = {"service", "services", "company", "companies", "contractor", "contractors", "shop", "shops",
          "business", "businesses", "and", "the", "near", "me", "local"}
SUPPLY_WORDS = {"supply", "supplier", "store", "wholesaler", "manufacturer", "school"}

STATES = """AL Alabama;AK Alaska;AZ Arizona;AR Arkansas;CA California;CO Colorado;CT Connecticut;DE Delaware;
DC;FL Florida;GA Georgia;HI Hawaii;ID Idaho;IL Illinois;IN Indiana;IA Iowa;KS Kansas;KY Kentucky;LA Louisiana;
ME Maine;MD Maryland;MA Massachusetts;MI Michigan;MN Minnesota;MS Mississippi;MO Missouri;MT Montana;
NE Nebraska;NV Nevada;NH New Hampshire;NJ New Jersey;NM New Mexico;NY New York;NC North Carolina;
ND North Dakota;OH Ohio;OK Oklahoma;OR Oregon;PA Pennsylvania;RI Rhode Island;SC South Carolina;
SD South Dakota;TN Tennessee;TX Texas;UT Utah;VT Vermont;VA Virginia;WA;WV West Virginia;WI Wisconsin;WY Wyoming"""
# "Washington" is left out as a full name: Port Washington and New Washington are towns.
STATE_NAMES = sorted((n for part in STATES.replace("\n", "").split(";") for n in part.split(" ", 1)),
                     key=len, reverse=True)

RESUME_HOURS = 24

# Credit prices from Firecrawl's catalogue (Dec 2026). Used for estimates only;
# the API's own receipt is what gets reported after a real run.
COST = {"search": 10, "rating_trend": 5, "site": 1}


# ---------------------------------------------------------------- fetching

class CallFailed(Exception):
    """One Firecrawl call did not work. `fatal` means later calls will fail too (bad key, no credits)."""

    def __init__(self, msg, fatal=False):
        super().__init__(msg)
        self.fatal = fatal


def _post(key, body):
    req = urllib.request.Request(
        API, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        msg = "Firecrawl error %s: %s" % (e.code, e.read().decode(errors="replace")[:300])
        raise CallFailed(msg, fatal=e.code in (401, 402, 403))
    except (OSError, ValueError) as e:  # timeout, dropped connection, unreadable reply
        raise CallFailed("Could not reach Firecrawl: %s" % e)
    if not isinstance(resp, dict):
        raise CallFailed("Firecrawl sent a reply this tool can't read.")
    return resp


def _alexandria(key, calls):
    """Run catalogue calls. Returns (items, credits or None)."""
    resp = _post(key, {"alexandria": calls})
    items = (resp.get("data") or {}).get("alexandria")
    if not isinstance(items, list) or not items:
        raise CallFailed("Firecrawl sent no results: %s" % str(resp.get("error") or resp)[:300])
    return items, (resp.get("receipt") or {}).get("creditsUsed")


def save(path, obj):
    # Write to a side file first, so a run that gets cut off never leaves half a file behind.
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(path + ".tmp", path)


def _request(args):
    return {"type": args.type, "town": args.town, "lat": args.lat, "lon": args.lon,
            "radius_km": args.radius_km, "pages": args.pages}


def _can_resume(prev, args, now):
    if args.fresh or not prev or prev.get("request") != _request(args):
        return False
    age_h = (now.timestamp() - prev.get("saved_at", 0)) / 3600
    return 0 <= age_h < RESUME_HOURS


def _search(key, args, spent):
    opts = {"query": "%s %s" % (args.type, args.town), "include_opening_hours": False, "country": "us"}
    if args.lat is not None and args.lon is not None:
        opts.update(latitude=args.lat, longitude=args.lon, radius_km=args.radius_km)
    found, observed, complete = {}, None, True
    for page in range(args.pages):
        try:
            items, used = _alexandria(key, [{"provider": "firecrawl-maps", "capability": "businesses/search", "options": dict(opts)}])
            if items[0].get("error") or not items[0].get("data"):
                raise CallFailed("Search failed: %s" % items[0].get("error"))
        except CallFailed as e:
            if page == 0:
                sys.exit("%s\nNothing was saved. Run the same command to try again." % e)
            print("Page %d of the search didn't load, carrying on with %d businesses. (%s)" % (page + 1, len(found), str(e)[:120]))
            complete = False
            break
        spent["search"] += COST["search"] if used is None else used
        data = items[0]["data"]
        observed = data.get("observed_at_ms") or observed
        for b in data.get("results") or []:
            found.setdefault(b.get("feature_id"), b)
        if not data.get("has_more") or not data.get("next_cursor"):
            break
        opts["cursor"] = data["next_cursor"]
    return {"query": opts["query"], "observed_at_ms": observed, "results": list(found.values())}, complete


def fetch(args, outdir):
    """Collect the data. Every answer is saved as it arrives, so running the same command again
    within a day picks up where it stopped instead of paying twice."""
    key = os.environ.get("FIRECRAWL_API_KEY")
    if not key:
        sys.exit("Set FIRECRAWL_API_KEY first (free key at firecrawl.dev).")
    trends, sites = os.path.join(outdir, "trends"), os.path.join(outdir, "sites")
    os.makedirs(trends, exist_ok=True)
    os.makedirs(sites, exist_ok=True)
    search_path, credits_path = os.path.join(outdir, "search.json"), os.path.join(outdir, "credits.json")
    spent = {"search": 0, "rating_trend": 0, "site_checks": 0}

    def save_credits():
        spent["total"] = sum(v for k, v in spent.items() if k != "total")
        save(credits_path, spent)

    # 1. Maps search: 10 credits per page of up to 20 businesses.
    now = dt.datetime.now(dt.timezone.utc)
    search = load(search_path)
    if _can_resume(search, args, now):
        print("Picking up the run saved in %s (use --fresh to start over)." % outdir)
        spent.update(load(credits_path) or {})
    else:
        search, complete = _search(key, args, spent)
        for b in search["results"]:  # drop answers from an older run so they can't mix in
            for folder in (trends, sites):
                old = os.path.join(folder, safe(b["feature_id"]) + ".json")
                if os.path.exists(old) and (args.fresh or now.timestamp() - os.path.getmtime(old) > RESUME_HOURS * 3600):
                    os.remove(old)
        if complete:  # a half-loaded search is searched again next time
            search.update(request=_request(args), saved_at=now.timestamp())
        save(search_path, search)
        save_credits()

    biz = filter_businesses(search["results"], args)
    if not biz:
        return spent
    leader = pick_leader(biz, args)
    targets = [b for b in biz if b is not leader and (args.trend_all or (b.get("review_count") or 0) < args.under)]
    problems = 0

    # 2. Rating trend: 5 credits each, batched 20 per request. No reviews means nothing to look up.
    todo = [b for b in targets if b.get("review_count")
            and not os.path.exists(os.path.join(trends, safe(b["feature_id"]) + ".json"))]
    for i in range(0, len(todo), 20):
        chunk = todo[i:i + 20]
        try:
            items, used = _alexandria(key, [
                {"provider": "firecrawl-maps", "capability": "businesses/rating_trend",
                 "options": {"feature_id": b["feature_id"]}} for b in chunk])
        except CallFailed as e:
            problems += len(chunk)
            print("Couldn't check review dates for %d businesses, carrying on. (%s)" % (len(chunk), str(e)[:200]))
            if e.fatal:
                problems += len(todo) - i - len(chunk)
                break
            continue
        spent["rating_trend"] += COST["rating_trend"] * len(chunk) if used is None else used
        for n, b in enumerate(chunk):
            data = items[n].get("data") if n < len(items) else None
            if data:
                save(os.path.join(trends, safe(b["feature_id"]) + ".json"), data)
            else:
                problems += 1
                print("Couldn't check %s's review dates, carrying on." % b["name"])
        save_credits()

    # 3. Website check: 1 credit per homepage (social links + online booking).
    for b in [] if args.no_site_check else targets:
        path = os.path.join(sites, safe(b["feature_id"]) + ".json")
        done = load(path)
        if not b.get("website") or (done and not done.get("failed")):
            continue
        try:
            d = _post(key, {"url": b["website"], "formats": ["links"], "onlyMainContent": False}).get("data") or {}
            meta = d.get("metadata") or {}
            spent["site_checks"] += meta.get("creditsUsed", COST["site"])
            site = {"status": meta.get("statusCode"), "links": d.get("links") or []}
        except CallFailed as e:
            problems += 1
            print("Couldn't check %s's website, carrying on. (%s)" % (b["name"], str(e)[:120]))
            if e.fatal:
                break
            site = {"status": None, "links": [], "failed": True}
        save(path, site)
        save_credits()

    save_credits()
    if problems:
        print("Some checks didn't finish. Run the same command within a day to retry only those.")
    return spent


# ---------------------------------------------------------------- scoring

def safe(fid):
    return fid.replace(":", "_")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower().replace("&", " and "))


def singular(w):
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def lookup_type(kind):
    """Find the TYPES row for what the user typed, allowing plurals and words like "service"."""
    w = words(kind)
    for t in (w, [singular(x) for x in w]):
        for names, cats, group in TYPES:
            if " ".join(t) in names:
                return cats, group
    core = [singular(x) for x in w if x not in FILLER]
    for names, cats, group in TYPES if core else []:
        if any(core == [x for x in n.split() if x not in FILLER] for n in names):
            return cats, group
    return None, None


def stem(w):
    w = singular(w)
    for end in ("ing", "er", "ist", "ian"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[:-len(end)]
    return w


def category_matches(category, kind):
    cat = words(category)
    known, _ = lookup_type(kind)
    if known:
        return any(re.search(r"\b%s\b" % re.escape(k), " ".join(cat)) for k in known)
    want = [w for w in words(kind) if w not in FILLER] or words(kind)
    if SUPPLY_WORDS & set(cat) and not SUPPLY_WORDS & set(want):
        return False  # a plumbing supply store is not a plumber
    return bool(want) and all(any(c.startswith(stem(w)) for c in cat) for w in want)


def filter_businesses(results, args):
    out = []
    for b in results:
        if b.get("business_status") not in (None, "operational"):
            continue
        cats = b.get("categories") or []
        if args.any_category:
            keep = True
        elif args.category:
            keep = args.category.lower() in " | ".join(cats).lower()
        else:
            # Brand-new listings can have no category yet, so go by the name.
            keep = any(category_matches(c, args.type) for c in cats or [b.get("name") or ""])
        if keep:
            out.append(b)
    return out


def pick_leader(biz, args):
    if args.leader:
        hits = [b for b in biz if args.leader.lower() in b["name"].lower()]
        if len(hits) != 1:
            sys.exit('--leader "%s" matched %d businesses. Use a name from this list: %s' % (
                args.leader, len(hits), "; ".join(b["name"] for b in biz)))
        return hits[0]
    return max(biz, key=lambda b: b.get("review_count") or 0)


def months_ago(month, now):
    y, m = (int(x) for x in month.split("-"))
    return (now.year - y) * 12 + (now.month - m)


def is_social(link):
    u = _split(link)
    return bool(u) and _on_host(u, SOCIAL_HOSTS) and "sharer" not in u.path  # share buttons aren't their page


def is_booking(link):
    u = _split(link)
    if not u or u.scheme not in ("", "http", "https") or _on_host(u, SOCIAL_HOSTS):
        return False
    if _on_host(u, BOOKING_HOSTS):
        return True
    for part in [(u.hostname or "").split(".")[0]] + u.path.split("/") + [u.fragment]:
        w = words(part)
        if len(w) <= 4 and BOOKING_WORDS & set(w):  # longer ones are blog titles, not booking pages
            return True
    return False


def _split(link):
    try:
        u = urlsplit(link.lower())
        u.hostname
        return u
    except ValueError:
        return None


def _on_host(u, hosts):
    h = u.hostname or ""
    return any(h == x or h.endswith("." + x) for x in hosts)


def site_signals(site):
    if site is None:
        return None, None, "not checked"
    links = site.get("links") or []
    if site.get("failed") or (site.get("status") and site["status"] >= 400 and not links):
        return None, None, "couldn't check"
    return any(is_social(l) for l in links), any(is_booking(l) for l in links), "homepage links checked"


def score(datadir, args):
    search = load(os.path.join(datadir, "search.json"))
    if not search:
        sys.exit("No search.json in %s" % datadir)
    ms_now = search.get("observed_at_ms")
    now = dt.datetime.fromtimestamp(ms_now / 1000, dt.timezone.utc) if ms_now else dt.datetime.now(dt.timezone.utc)
    biz = filter_businesses(search["results"], args)
    if not biz:
        seen = sorted({c for b in search["results"] for c in b.get("categories") or []})
        sys.exit("Google found %d businesses, but none are listed as %s.\n%s" % (
            len(search["results"]), args.category or args.type,
            "Google calls them: %s.\nRun it again with --category and one of those names, or --any-category to keep them all."
            % ", ".join(seen) if seen else "Try a different word for the business type."))
    leader = pick_leader(biz, args)
    lead_n = leader.get("review_count") or 0

    rows = []
    for b in biz:
        if b is leader:
            continue
        n = b.get("review_count") or 0
        rating = b.get("rating")
        trend = load(os.path.join(datadir, "trends", safe(b["feature_id"]) + ".json"))
        site = load(os.path.join(datadir, "sites", safe(b["feature_id"]) + ".json"))
        r = {
            "name": b["name"], "phone": b.get("phone") or "", "website": b.get("website") or "",
            "address": b.get("address") or "", "rating": rating, "reviews": n,
            "leader": leader["name"], "leader_reviews": lead_n,
            "gap": max(lead_n - n, 0), "maps_url": b.get("maps_url") or "",
        }
        pts, reasons = 0, []
        if n < args.under:
            pts += 2; reasons.append("under %d reviews" % args.under)
        if lead_n and n < lead_n * 0.25:
            pts += 2; reasons.append("less than a quarter of the leader's reviews")
        if rating is not None and rating < 4.3:
            pts += 1; reasons.append("rating below 4.3")

        r["newest_review"] = r["reviews_90d"] = r["reply_rate"] = ""
        r["stale"] = False
        if n == 0:
            # Nothing is weaker than no reviews at all, so this counts as both no recent review and no replies.
            r["newest_review"] = "none yet"
            pts += 4; reasons.append("no reviews yet")
        elif trend and trend.get("months"):
            ms = sorted(trend["months"], key=lambda m: m["month"], reverse=True)
            newest = ms[0]["month"]
            r["newest_review"] = newest
            r["reviews_90d"] = sum(m["review_count"] for m in ms if months_ago(m["month"], now) <= 2)
            rate = (trend.get("summary") or {}).get("owner_response_rate")
            r["reply_rate"] = round(rate * 100) if rate is not None else ""
            if months_ago(newest, now) >= 3:
                r["stale"] = True
                pts += 2; reasons.append("no new review in 3+ months")
            elif r["reviews_90d"] < 3:
                pts += 1; reasons.append("fewer than 3 reviews in 90 days")
            if rate is not None and rate < 0.5:
                pts += 2; reasons.append("owner answers under half of reviews")
        elif n < args.under:
            r["newest_review"] = "couldn't check"

        if not b.get("website"):
            r["social"] = r["booking"] = "no site listed"
            # Worth more than a website missing both links below: there is nowhere to send people at all.
            pts += 3; reasons.append("no website listed on Google")
        else:
            social, booking, note = site_signals(site)
            r["social"] = {True: "yes", False: "no", None: note}[social]
            r["booking"] = {True: "yes", False: "no", None: note}[booking]
            if social is False:
                pts += 1; reasons.append("no Facebook or Instagram link")
            if booking is False:
                pts += 1; reasons.append("no online booking link")

        r["score"] = pts
        r["why"] = "; ".join(reasons)
        r["outreach"] = outreach(r, args)
        rows.append(r)
    rows.sort(key=lambda r: (-r["score"], r["reviews"]))
    return leader, rows


def month_name(m, fmt="%b %Y"):
    if not re.match(r"\d{4}-\d{2}$", m or ""):
        return m or ""
    y, mo = m.split("-")
    return dt.date(int(y), int(mo), 1).strftime(fmt)


def town_name(town):
    """"Angola IN" -> "Angola". Only a state at the end is removed, and never the whole name."""
    t = re.sub(r"\s+\d{5}(-\d{4})?$", "", town.split(",")[0].strip())
    for s in STATE_NAMES:
        if t.lower().endswith(" " + s.lower()):
            return t[:-len(s)].strip()
    return t


def group_name(kind):
    """What to call these businesses in a sentence: "handyman" -> "handymen"."""
    _, group = lookup_type(kind)
    if group:
        return group
    t = kind.strip()
    low = t.lower()
    if t.isupper() or low.endswith(("ing", "care", "repair", "removal", "control", "service")):
        return (t if t.isupper() else low) + " businesses"
    if low.endswith("man"):
        return low[:-3] + "men"
    if low.endswith("s") and not low.endswith("ss"):
        return low
    if re.search(r"[^aeiou]y$", low):
        return low[:-1] + "ies"
    return low + ("es" if low.endswith(("ss", "x", "ch", "sh")) else "s")


def friendly_name(name):
    """Drop "LLC" and anything after a dash, the way a person would write it."""
    n = re.split(r"\s+[-|]\s+", name)[0]
    n = re.sub(r"[\s,]+(llc|l\.l\.c\.?|inc|ltd|corp)\b\.?$", "", n, flags=re.I)
    return n.strip(" ./,") or name


def outreach(r, args):
    """A first email to edit. Opens with something kind and true, then the gap, then an offer."""
    n, rating, group = r["reviews"], r["rating"], group_name(args.type)
    facts = []
    if n == 0:
        facts.append("I looked you up on Google Maps and didn't see any reviews yet, so people comparing %s don't have much to go on." % group)
    elif rating is not None and rating >= 4.5:
        if n == 1:
            facts.append("Your one Google review is a good one, at %g stars." % rating)
        else:
            facts.append("Your customers clearly like your work: you're at %g stars with %d Google reviews." % (rating, n))
    else:
        facts.append("I saw you have %d Google review%s." % (n, "" if n == 1 else "s"))
    if n and r["stale"]:
        facts.append("The newest one I can see is from %s." % month_name(r["newest_review"], "%B %Y"))
    elif n and r["reviews_90d"] != "" and r["reviews_90d"] < 3:
        facts.append("I only see %d from the last three months." % r["reviews_90d"])
    if n and r["reply_rate"] == 0:
        facts.append("I didn't see any replies from you yet, and that's an easy one to fix.")
    elif n and r["reply_rate"] != "" and r["reply_rate"] < 50:
        facts.append("About %d%% of your recent reviews have a reply from you." % r["reply_rate"])
    if r["leader_reviews"] >= max(10, 2 * n):
        facts.append("%s has %d, so they can look like the busier choice to someone comparing the two of you." % (
            friendly_name(r["leader"]), r["leader_reviews"]))
    return "\n\n".join([
        "Hi %s team," % friendly_name(r["name"]),
        "I'm %s with %s. I help %s around %s get more Google reviews from the customers they already have." % (
            args.my_name, args.my_business, group, town_name(args.town)),
        " ".join(facts),
        "Would it help if I sent you a short, free report showing how your Google profile compares and what I'd fix first?",
        "%s\n%s\n%s" % (args.my_name, args.my_business, args.my_address),
        'If you\'d rather not hear from me, just reply "no thanks" and I won\'t email again.',
    ])


# ---------------------------------------------------------------- output

FIELDS = ["score", "name", "reviews", "rating", "leader", "leader_reviews", "gap", "newest_review",
          "reviews_90d", "reply_rate", "social", "booking", "phone", "website", "address", "why", "outreach", "maps_url"]


def cell(value):
    """Make a value safe for a spreadsheet. Excel and Sheets run text that starts with = + - or @ as a
    formula, and business names are typed in by strangers. A leading ' makes it plain text."""
    if not isinstance(value, str) or re.match(r"\+?[\d\s().-]+$", value):  # numbers and phone numbers are fine
        return value
    return "'" + value if value.lstrip()[:1] in ("=", "+", "-", "@") or value[:1] in ("\t", "\r", "\n") else value


def write(outdir, leader, rows, args, spent):
    with open(os.path.join(outdir, "prospects.csv"), "w", newline="", encoding="utf-8-sig") as f:  # -sig so Excel reads accents
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: cell(r.get(k, "")) for k in FIELDS})
    lines = ["# Review-gap prospects: %s in %s" % (args.type, args.town), "",
             "Leader: **%s** with %d reviews." % (leader["name"], leader.get("review_count") or 0), "",
             "%s Google lists them as: %s. If they aren't a fair comparison, run it again with `--leader \"Name\"`." % (
                 "You picked this leader." if args.leader else "That's the most reviews in this search, not proof they're the biggest in town.",
                 ", ".join(leader.get("categories") or []) or "no category"), ""]
    if spent:
        lines += ["Credits used: %s" % spent.get("total"), ""]
    lines += ["| Score | Business | Reviews | Rating | Newest review | Owner replies | Social | Booking |",
              "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        rr = "%s%%" % r["reply_rate"] if r["reply_rate"] != "" else ""
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["score"], r["name"], r["reviews"], "" if r["rating"] is None else r["rating"], month_name(r["newest_review"]), rr, r["social"], r["booking"]))
    lines += ["", "## First emails", "",
              "Drafts to edit, not to send as they are. Fill in anything in [brackets], check each fact, and only offer the report if you'll make it.", ""]
    for r in rows:
        if r["score"] >= args.min_score:
            lines += ["**%s** (%s)" % (r["name"], r["why"] or "no flags"), ""]
            lines += ["> " + l + "  " if l else ">" for l in r["outreach"].split("\n")] + [""]
    with open(os.path.join(outdir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("run", "score", "estimate"):
        s = sub.add_parser(name)
        s.add_argument("--type", required=True, help="business type, e.g. plumber, dentist, roofer")
        s.add_argument("--town", required=True, help='town and state, e.g. "Bryan OH"')
        s.add_argument("--category", help="exact Google category to keep (default: worked out from --type)")
        s.add_argument("--any-category", action="store_true", help="keep every result, skip the category filter")
        s.add_argument("--under", type=int, default=100, help="review count that counts as low (default 100)")
        s.add_argument("--min-score", type=int, default=3, help="lowest score that gets a first email in report.md")
        s.add_argument("--out", default="out", help="folder for results")
        s.add_argument("--leader", help="compare everyone to this business instead of the one with the most reviews")
        s.add_argument("--my-name", default="[your name]", help="your name, for the first emails")
        s.add_argument("--my-business", default="[your business]", help="your business name, for the first emails")
        s.add_argument("--my-address", default="[your mailing address]", help="your mailing address, for the first emails")
        if name in ("run", "estimate"):
            s.add_argument("--lat", type=float)
            s.add_argument("--lon", type=float)
            s.add_argument("--radius-km", type=float, default=30)
            s.add_argument("--pages", type=int, default=1, help="Maps pages of 20 to read (10 credits each)")
            s.add_argument("--trend-all", action="store_true", help="also check businesses at or over --under")
            s.add_argument("--no-site-check", action="store_true", help="skip the 1-credit website check")
            s.add_argument("--fresh", action="store_true", help="start over instead of picking up a run from the last day")
        if name == "score":
            s.add_argument("--data", required=True, help="folder holding search.json, trends/, sites/")
    a = p.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows consoles can't print every business name

    if a.cmd == "estimate":
        n = 20 * a.pages
        hi = COST["search"] * a.pages + n * (COST["rating_trend"] + (0 if a.no_site_check else COST["site"]))
        print("Worst case for %d page(s): about %d credits (only low-review businesses get the paid checks, so most runs cost less)." % (a.pages, hi))
        return
    os.makedirs(a.out, exist_ok=True)
    spent = None
    if a.cmd == "run":
        spent = fetch(a, os.path.join(a.out, "raw"))
        datadir = os.path.join(a.out, "raw")
    else:
        datadir = a.data
        spent = load(os.path.join(datadir, "credits.json"))
    leader, rows = score(datadir, a)
    write(a.out, leader, rows, a, spent)
    print("Wrote %s/prospects.csv and %s/report.md (%d businesses)." % (a.out, a.out, len(rows)))
    if spent:
        print("Credits used: %s" % spent.get("total"))


if __name__ == "__main__":
    main()
