# সারকথা (Sarkotha), Android app

Short Bangla news briefs from many Bangladeshi portals. The app reads `news.json`, which the news pipeline in
this repo (`bd-news-brief`) publishes every 30 minutes (`FEED_URL` in `NewsRepository.kt`).

Features: one story per screen (photo on top, brief below; swipe up for the next story), categories and
newest/important sorting in the menu, photo credit, links to every
outlet that covered a story (opened inside the app), sharing, a refresh button, offline reading of the last
download, dark mode, and a notice when a newer app version is published. Since 0.0.5: আজকের খেলা (today's
matches on TV, from `ajker_khela` in news.json), search over the feed and `past.json` (briefs of the last 7 days,
downloaded only when searching), and an Internet Archive button under each story.

## What updates by itself, and what needs a new version

- News, sources, briefs, categories: change the news pipeline; the app shows it on the next refresh.
- The app's look or features: change files in this folder and raise the version in `app/build.gradle.kts`
  (versionCode +1 and a new versionName). Write what changed in `whats-new.txt`: it becomes the release
  text, and the app shows it when it tells users about the new version. GitHub builds the new APK.

## Build (no Android Studio needed)

Every change to this folder builds the APK on GitHub (Actions → Build app, about 5–8 minutes).
Download link of the newest version:

https://github.com/munim-sah75/bengali_news/releases/latest/download/sarkotha.apk

Open it on the phone, download and install (allow "Install unknown apps" for the browser once).
Each new version installs over the old one.

## Before the Play Store

- The APK is signed with a test key (`app/keystore/debug.keystore`). It is public, so make a private release
  key for the Play Store.
- Ask the news outlets for permission to show their photos.
- Raise `targetSdk` to what Google Play requires at that time.
