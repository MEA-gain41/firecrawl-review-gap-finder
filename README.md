# Review Gap Finder

Find local businesses whose Google reviews lag behind the top business in their town, and get a ranked prospect list with a first email drafted for each strong one.

![Sample report: a ranked table of plumbers and a drafted first email](examples/sample-town/screenshot.png)

Built for small-town review and reputation services. It runs on **one Firecrawl key** (the free plan works). No Apify account, no Google Cloud billing.

## Powered by Firecrawl Alexandria

The Google Maps data comes from [Firecrawl](https://www.firecrawl.dev) Alexandria, Firecrawl's library of ready-made data sources. This tool uses two of its Maps lookups and one regular Firecrawl scrape:

| What it needs | Firecrawl call |
|---|---|
| Businesses in a town | Alexandria `firecrawl-maps`, `businesses/search` |
| Review dates and owner replies | Alexandria `firecrawl-maps`, `businesses/rating_trend` |
| Social and booking links on a homepage | Scrape, `links` format |

This is an independent project, not made by Firecrawl.

## What it checks

For each business of the type you pick, in the town you pick:

- Review count against the leader, the business with the most reviews in the search ("you have 6, the leader has 409")
- Under 100 reviews
- No reviews at all
- Newest review date and reviews in the last 90 days
- How often the owner replies to reviews
- Rating below 4.3
- No website listed on Google (the business may still have one)
- Homepage links to Facebook or Instagram (room to turn 5-star reviews into posts)
- Homepage has an online booking link

Each signal adds points. The highest scores are the best prospects.

## Setup

1. Install Python 3.8 or newer. Nothing else to install.
2. Get a free API key at firecrawl.dev (1,000 credits a month, no card). Alexandria has to be turned on for your Firecrawl team.
3. Download this repo.

## Run it

Open a terminal in the folder you downloaded. These are the Mac and Linux commands; for Windows, see below.

Check the cost first:

```
python3 review_gap.py estimate --type plumber --town "Bryan OH"
```

Then run it:

```
export FIRECRAWL_API_KEY=fc-your-key
python3 review_gap.py run --type plumber --town "Bryan OH" --lat 41.4748 --lon -84.5525 --out out/bryan-plumbers
```

You get `out/bryan-plumbers/prospects.csv` (open it in Sheets or Excel) and `out/bryan-plumbers/report.md`.

### On Windows

Open the folder in PowerShell. Use `python` instead of `python3`, and set the key like this:

```powershell
python review_gap.py estimate --type plumber --town "Bryan OH"
$env:FIRECRAWL_API_KEY = "fc-your-key"
python review_gap.py run --type plumber --town "Bryan OH" --lat 41.4748 --lon -84.5525 --out out/bryan-plumbers
```

If Windows says Python was not found, install it from [python.org](https://www.python.org/downloads/) and open a new PowerShell window. The key only lasts until you close that window.

Useful options:

| Option | What it does |
|---|---|
| `--under 50` | Change what counts as "low reviews" (default 100) |
| `--pages 2` | Read 40 businesses instead of 20 (10 more credits) |
| `--no-site-check` | Skip the website check to save 1 credit per business |
| `--any-category` | Keep every result, not just ones Maps files under your type |
| `--radius-km 15` | Tighter search circle around `--lat`/`--lon` |
| `--category "Hair salon"` | Keep one exact Google category |
| `--leader "Business Name"` | Compare everyone to a business you pick |
| `--my-name`, `--my-business`, `--my-address` | Fill in your details on the draft emails |
| `--fresh` | Start over instead of picking up a run from the last day |

Type the business the way you'd say it. "Roofer", "salons" and "heating and cooling" are matched to the names Google uses, like "Roofing contractor". If nothing matches, the tool lists the names Google used so you can pick one.

### If a run stops partway

One blocked website or failed review check won't end the run. Those show "couldn't check". Run the same command within 24 hours and it retries only what's missing, without paying again for what it already saved.

## Use it as a Claude skill

Copy this folder into your skills folder (for Claude Code: `~/.claude/skills/review-gap-finder/`). Then ask Claude something like "find plumbers in Bryan, Ohio with weak reviews." `SKILL.md` tells Claude how to run it with your key, or with the Firecrawl MCP connector if you have that connected instead.

## Cost per run

| Step | Credits |
|---|---|
| Maps search, up to 20 businesses | 10 |
| Review trend, per business with 1 to 99 reviews | 5 |
| Website check, per business with a site | 1 |

Only low-review businesses get the paid checks. The sample run below cost **27 credits** (8 businesses found, 3 checked). Worst case for one page of 20 is about 130. On the free 1,000 credits a month that is roughly 7 to 35 towns, depending on how many low-review businesses each has. Unused credits don't roll over.

## Sample output

From a real run on plumbers in a small Ohio town, Dec 2026. Names and contact details are replaced. Full files are in `examples/sample-town/`.

| Score | Business | Reviews | Rating | Newest review | Owner replies | Social | Booking |
|---|---|---|---|---|---|---|---|
| 11 | Plumbing Co F | 6 | 5 | Jan 2026 | 0% | no site listed | no site listed |
| 10 | Plumbing Co C | 74 | 4.1 | Nov 2026 | 45% | no | no |
| 6 | Plumbing Co A | 59 | 4.4 | Jan 2025 | 92% | couldn't check | couldn't check |
| 0 | Plumbing Co D | 127 | 4.9 |  |  | not checked | not checked |

Leader: Plumbing Co B with 409 reviews.

Sample first email:

> Hi Plumbing Co F team,  
>
> I'm [your name] with [your business]. I help plumbers around Sample Town get more Google reviews from the customers they already have.  
>
> Your customers clearly like your work: you're at 5 stars with 6 Google reviews. The newest one I can see is from January 2026. I didn't see any replies from you yet, and that's an easy one to fix. Plumbing Co B has 409, so they can look like the busier choice to someone comparing the two of you.  
>
> Would it help if I sent you a short, free report showing how your Google profile compares and what I'd fix first?  
>
> [your name]  
> [your business]  
> [your mailing address]  
>
> If you'd rather not hear from me, just reply "no thanks" and I won't email again.  

Re-run the scoring on the sample with no key and no credits:

```
python3 review_gap.py score --data examples/sample-town/raw --type plumber --town "Sample Town OH" --out out/sample
```

## Tests

No key, credits or internet needed:

```
python3 -m unittest discover tests
```

## Limits

- The points are a judgment call about who needs review help. Nobody has measured whether a higher score means a likelier customer, so don't read much into small differences.
- The leader is only the business with the most reviews in your search. The report shows how Google lists them, so check that it's a fair comparison.
- The emails are drafts. Fill in anything in [brackets], check the facts, and only offer the free report if you'll make it.

- The review trend reads the newest 60 reviews per business.
- "Last 90 days" counts whole calendar months, so it's close, not exact.
- "No website listed on Google" means only that. Search for the business before you tell them they don't have one.
- Social and booking checks read homepage links only. Some sites block the check; those show "couldn't check".
- Data comes from public Maps listings. Be a good neighbor: contact businesses one at a time, follow CAN-SPAM and your state's calling rules, and don't spam.

## Ideas for later

Low-rating alerts, "temporarily closed" filter, contact-form check, multi-town batch runs.

## License

MIT
