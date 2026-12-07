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

/** Where new versions of the app are published (GitHub Releases of the same repo). */
const val RELEASES_API = "https://api.github.com/repos/munim-sah75/bengali_news/releases/latest"
const val APK_URL = "https://github.com/munim-sah75/bengali_news/releases/latest/download/sarkotha.apk"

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

    /** The newest published app version, like "0.0.2", or null if it cannot be checked right now. */
    suspend fun latestAppVersion(): String? = withContext(Dispatchers.IO) {
        try {
            val conn = URL(RELEASES_API).openConnection() as HttpURLConnection
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Accept", "application/vnd.github+json")
            conn.setRequestProperty("User-Agent", "Sarkotha-App")
            try {
                if (conn.responseCode != 200) return@withContext null
                val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                org.json.JSONObject(text).optString("tag_name", "").takeIf { it.isNotBlank() }
            } finally {
                conn.disconnect()
            }
        } catch (e: Exception) {
            null
        }
    }
}
