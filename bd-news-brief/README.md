# সংক্ষেপে খবর — news brief backend

This is the part that prepares the news for the Android app. Every hour it:

1. **Collects** new articles from Bangla news portals (listed in `config/sources.json`). It finds each
   portal's RSS feed or Google News sitemap automatically and respects each site's robots.txt.
2. **Groups** headlines about the same event from different portals into one story.
3. **AI editor (Gemini)** gives each story a category and an importance score (1–10), drops non-news
   (opinion, horoscope, recipes, galleries …) and merges reworded duplicates.
4. **AI briefs (Gemini)** writes a 2–4 sentence Bangla brief for each important story, in its own words.
5. **Publishes** `news.json` on GitHub Pages. It includes the photo (loaded from the outlet), the photo credit
   (`ছবি: প্রথম আলো`) and links to every outlet that covered the story. The Android app reads this file.

Everything runs on GitHub for free: Actions for the schedule and Pages for hosting.
The only possible cost is Gemini, which starts on the free tier.

## One-time setup (about 10 minutes, all in the browser)

1. **Create the repository.** On GitHub, click **New repository**. Name it `bd-news-brief`, choose **Public**
   (public repos get free Actions minutes), and create it.
2. **Upload the files.** Click **uploading an existing file**, then drag in everything from this folder
   (`pipeline`, `config`, `web`, `tests`, `.github`, `README.md`, `requirements.txt`, `.gitignore`), and commit.
   - If the `.github` folder doesn't upload (some systems hide folders starting with a dot), click
     **Add file → Create new file**, type the name `.github/workflows/update-news.yml`, paste in that file's
     contents, and commit.
3. **Get a Gemini API key.** Go to <https://aistudio.google.com>, then **Get API key → Create API key**.
   This is free and separate from any Gemini app subscription; no card is needed for the free tier.
4. **Save the key in the repo.** Go to **Settings → Secrets and variables → Actions → New repository secret**.
   Name it `GEMINI_API_KEY` and paste the key as the value.
5. **Turn on Pages.** Go to **Settings → Pages → Build and deployment → Source: GitHub Actions**.
6. **First run.** Go to **Actions → Update news → Run workflow**.
   - Optional first step: tick *Only check which news sources work*. The log then shows which portals were found.
   - Then run it normally. The first run takes a few minutes.
7. **See it.** Open `https://<your-username>.github.io/bd-news-brief/` to see the web preview. The data the app
   uses is at `.../news.json`, and `.../report.json` shows what happened in the last run.

After this it runs by itself every hour. The first run only looks back 12 hours and writes at most 36 briefs,
so the feed fills up over the next few runs.

## Settings you may want to change

| What | Where |
|---|---|
| Add or remove a portal | `config/sources.json` (only `id`, `name`, `homepage` are needed) |
| How often it runs | `cron` line in `.github/workflows/update-news.yml` |
| Which Gemini model | Repo **Settings → Variables → Actions**: add `GEMINI_MODEL`, e.g. `gemini-3.5-flash-lite` |
| How strict "important" is | `MIN_IMPORTANCE` in `pipeline/config.py` (default 5 of 10) |
| AI calls per run (cost cap) | `MAX_LLM_CALLS_PER_RUN` in `pipeline/config.py` (default 14) |

## Costs

- **GitHub:** free for a public repository.
- **Gemini:** the free tier is the default. Each run uses at most 14 calls (usually 2–5), so about 50–120 calls a
  day. That should fit the free tier for Flash-Lite models; check your project's live limits in AI Studio.
  If the quota runs out, the run stops early and the rest waits for the next hour. Nothing breaks.
  Note that Google may use free-tier inputs to improve its products. These inputs are public news, so that is
  normally fine. If you ever enable billing, each brief costs a tiny fraction of a cent on Flash-Lite.

## Test it without internet or a key

```
python tests/test_offline.py
```
This test uses sample Bangla feeds and a fake AI. It checks that duplicates become one story, that opinion,
horoscope and old items are dropped, that every story has a photo credit, and that a second run adds new
reports to existing stories without re-summarising.

## Publisher content

Briefs are written in the AI's own words and always link to the original article. Photos are loaded straight
from the outlet's server and are credited to the outlet. That is the usual approach for news aggregators. Before
a public Play Store launch, it is still wise to ask the main outlets for permission to show their photos. You can
also switch a portal off (`"enabled": false`) if it asks you to.
