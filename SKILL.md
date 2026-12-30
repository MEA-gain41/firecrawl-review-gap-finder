---
name: review-gap-finder
description: Finds local service businesses (plumbers, roofers, dentists, salons and so on) in one town whose Google reviews lag behind the local leader, then writes a ranked prospect list with a first email drafted for each. Use when someone wants review-service, reputation or local-marketing leads for a town and business type. Runs on one Firecrawl key or the Firecrawl MCP connector.
---

# Review-gap finder

Input: a business type and a town (state included). Optional: latitude and longitude of the town, radius in km (default 30).

Output: `prospects.csv` and `report.md` in the output folder, ranked by score, with one draft first email per strong prospect.

## Before spending credits

1. Run `python3 review_gap.py estimate --type <type> --town "<town>"` and tell the user the worst-case credit cost. One Maps page (up to 20 businesses) is 10 credits, each low-review business adds 5 for its review trend (skipped when it has no reviews) and 1 for its website check.
2. Get their go-ahead if the estimate is more than they said they want to spend.

## Path A: the user has a Firecrawl API key

```
export FIRECRAWL_API_KEY=fc-...
python3 review_gap.py run --type plumber --town "Bryan OH" --lat 41.4748 --lon -84.5525 --out out/bryan-plumbers
```

On Windows (PowerShell), use `python` instead of `python3` in every command here, and set the key with `$env:FIRECRAWL_API_KEY = "fc-..."`.

Add `--my-name`, `--my-business` and `--my-address` if you know them, so the emails aren't left with [brackets].

The script prints the credits Firecrawl's receipt reported. If some checks fail, it carries on. Run the same command within 24 hours to retry only those; `--fresh` starts over.

Use everyday words for `--type` ("roofer", "salons"). If nothing matches, the script lists the categories Google used; run it again with `--category`.

## Path B: the Firecrawl MCP connector is connected (no key needed)

Make these calls with the connector, save each result's `data` object as JSON, then score offline.

1. `firecrawl-maps` / `businesses/search` with `query` "<type> <town>", `country` "us", `include_opening_hours` false, plus `latitude`, `longitude`, `radius_km` when known. Save as `<out>/raw/search.json`.
2. Pick the operational businesses whose Maps categories fit the type, allowing for Google's wording (a roofer is a "Roofing contractor"; skip supply stores). If a listing has no category, go by its name. The one with the most reviews is the leader. For every other business with 1 to 99 reviews, call `businesses/rating_trend` with its `feature_id` (batch up to 20 calls at once). Save each as `<out>/raw/trends/<feature_id with ":" replaced by "_">.json`.
3. For every business under 100 reviews that has a website, including those with none, scrape the homepage with `formats: ["links"]`. Save `{"status": <statusCode>, "links": [...]}` as `<out>/raw/sites/<same name>.json`.
4. Write the credits you saw into `<out>/raw/credits.json` as `{"search": n, "rating_trend": n, "site_checks": n, "total": n}`.
5. Run `python3 review_gap.py score --data <out>/raw --type <type> --town "<town>" --out <out>`.

## What the score means

| Signal | Points | Source |
|---|---|---|
| Under 100 reviews | 2 | Maps search |
| Under a quarter of the leader's reviews | 2 | Maps search |
| Rating below 4.3 | 1 | Maps search |
| No reviews at all (replaces the next three) | 4 | Maps search |
| No new review in 3+ months | 2 | Rating trend |
| Fewer than 3 reviews in the last 90 days | 1 | Rating trend |
| Owner answers under half of reviews | 2 | Rating trend |
| No website listed on Google (replaces the next two) | 3 | Maps search |
| No Facebook or Instagram link on the homepage | 1 | Website check |
| No online booking link on the homepage | 1 | Website check |

## Report back

Lead with the top three prospects and their numbers, then the credits used. Point to `report.md` for the draft emails, and say they need the user's details and a fact check before sending. Mention who the leader is and how Google lists them; if it isn't a fair comparison, offer to re-score with `--leader`. Say plainly which checks could not run (a site that blocked the check shows "couldn't check").

## Limits to state honestly

- The points are a judgment call, not a measured chance of winning the customer.
- The rating trend reads the newest 60 reviews, so very busy businesses show at most 60.
- "Reviews in the last 90 days" counts whole calendar months, so it is approximate.
- "No website listed on Google" only describes the listing. The business may have a site, so check before saying otherwise.
- The social and booking checks read homepage links only. A business can have a Facebook page it never links to.
- Review data comes from public Maps listings through Firecrawl. Do not contact anyone the user has not chosen to contact.
