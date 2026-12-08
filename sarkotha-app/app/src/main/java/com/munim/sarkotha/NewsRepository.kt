package com.munim.sarkotha

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Where the backend publishes the news. */
const val FEED_URL = "https://munim-sah75.github.io/bengali_news/news.json"

/** Newest app version and its "what's new", published on the website with the news (no hourly limit). */
const val APP_INFO_URL = "https://munim-sah75.github.io/bengali_news/app.json"

/** Where new versions of the app are published (GitHub Releases of the same repo). */
const val RELEASES_API = "https://api.github.com/repos/munim-sah75/bengali_news/releases/latest"
const val APK_URL = "https://github.com/munim-sah75/bengali_news/releases/latest/download/sarkotha.apk"

/** Feedback goes to the owner's Google Form (answers appear under Responses in the form). */
const val FEEDBACK_FORM = "https://docs.google.com/forms/d/e/1FAIpQLSeSiZpWetFXmenARwjB1h0A4ojsmy180KQ14i6J1dkWvIyZkg/formResponse"
const val FORM_MESSAGE = "entry.1275882352"  // মতামত
const val FORM_CONTACT = "entry.1882468586"  // যোগাযোগ
const val FORM_APP_INFO = "entry.724314234"  // অ্যাপ তথ্য

/** "0.0.10" > "0.0.9": compares version numbers part by part. */
fun isNewer(remote: String, local: String): Boolean {
    val r = remote.trim().removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 }
    val l = local.trim().removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 }
    for (i in 0 until maxOf(r.size, l.size)) {
        val a = r.getOrElse(i) { 0 }
        val b = l.getOrElse(i) { 0 }
        if (a != b) return a > b
    }
    return false
}

class NewsRepository(context: Context) {

    private val cacheFile = File(context.filesDir, "news.json")

    /** Last downloaded news, so the app opens instantly and works offline. */
    fun cached(): Feed? =
        try {
            if (cacheFile.exists()) parseFeed(cacheFile.readText()) else null
        } catch (e: Exception) {
            null
        }

    suspend fun fetch(): Feed = withContext(Dispatchers.IO) {
        // the minute stamp skips stale CDN copies without hammering the server
        val url = URL("$FEED_URL?t=${System.currentTimeMillis() / 60_000}")
        val conn = url.openConnection() as HttpURLConnection
        conn.connectTimeout = 15_000
        conn.readTimeout = 20_000
        conn.setRequestProperty("Accept", "application/json")
        try {
            if (conn.responseCode != 200) throw IOException("HTTP ${conn.responseCode}")
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val feed = parseFeed(text)
            cacheFile.writeText(text)
            feed
        } finally {
            conn.disconnect()
        }
    }

    /** Sends feedback to the Google Form. True when it arrived. */
    suspend fun sendFeedback(message: String, contact: String, appInfo: String): Boolean = withContext(Dispatchers.IO) {
        try {
            fun enc(v: String) = java.net.URLEncoder.encode(v, "UTF-8")
            val body = "$FORM_MESSAGE=${enc(message)}&$FORM_CONTACT=${enc(contact)}&$FORM_APP_INFO=${enc(appInfo)}"
            val conn = URL(FEEDBACK_FORM).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.connectTimeout = 15_000
            conn.readTimeout = 15_000
            conn.setRequestProperty("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
            try {
                conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
                conn.responseCode in 200..299
            } finally {
                conn.disconnect()
            }
        } catch (e: Exception) {
            false
        }
    }

    /** The newest published app version ("0.0.4") and its "what's new" text, or null if it cannot be checked. */
    suspend fun latestRelease(): Pair<String, String>? = withContext(Dispatchers.IO) {
        fromWebsite() ?: fromGitHub()
    }

    /** app.json on the news website: {"version": "0.0.4", "notes": "..."}. */
    private fun fromWebsite(): Pair<String, String>? = try {
        val conn = URL(APP_INFO_URL).openConnection() as HttpURLConnection
        conn.connectTimeout = 10_000
        conn.readTimeout = 10_000
        conn.useCaches = false
        try {
            if (conn.responseCode != 200) {
                null
            } else {
                val info = org.json.JSONObject(conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
                val version = info.optString("version", "").removePrefix("v")
                if (version.isBlank()) null else version to info.optString("notes", "").trim()
            }
        } finally {
            conn.disconnect()
        }
    } catch (e: Exception) {
        null
    }

    /** GitHub's own release list (allows only 60 checks an hour per internet connection). */
    private fun fromGitHub(): Pair<String, String>? {
        return try {
            val conn = URL(RELEASES_API).openConnection() as HttpURLConnection
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Accept", "application/vnd.github+json")
            conn.setRequestProperty("User-Agent", "Sarkotha-App")
            try {
                if (conn.responseCode != 200) return null
                val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val release = org.json.JSONObject(text)
                val tag = release.optString("tag_name", "")
                // the release text is the app's whats-new.txt, then a "---" line and install help (not shown)
                val notes = release.optString("body", "").replace("\r", "").substringBefore("\n---").trim()
                if (tag.isBlank()) null else tag.removePrefix("v") to notes
            } finally {
                conn.disconnect()
            }
        } catch (e: Exception) {
            null
        }
    }
}
