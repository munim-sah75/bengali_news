package com.munim.sarkotha

import org.json.JSONObject
import java.time.Instant

data class Category(val id: String, val name: String)

data class Source(val name: String, val url: String, val title: String)

data class Story(
    val id: String,
    val headline: String,
    val summary: String,
    val category: String,
    val categoryName: String,
    val coverage: Int,
    val publishedAt: Long, // when the news first came out
    val updatedAt: Long,   // latest report from any outlet
    val score: Double,     // importance ranking from the backend
    val imageUrl: String?,
    val imageCredit: String?,
    val sources: List<Source>,
)

data class Feed(
    val generatedAt: Long,
    val categories: List<Category>,
    val stories: List<Story>,
)

private fun parseTime(s: String?): Long =
    try {
        if (s.isNullOrBlank()) 0L else Instant.parse(s).toEpochMilli()
    } catch (e: Exception) {
        0L
    }

private fun JSONObject.str(key: String): String = if (isNull(key)) "" else optString(key, "")

/** Reads news.json made by the backend. Unknown or missing fields are skipped, never crash. */
fun parseFeed(json: String): Feed {
    val root = JSONObject(json)

    val categories = mutableListOf<Category>()
    root.optJSONArray("categories")?.let { arr ->
        for (i in 0 until arr.length()) {
            val c = arr.optJSONObject(i) ?: continue
            categories += Category(c.str("id"), c.str("name"))
        }
    }

    val stories = mutableListOf<Story>()
    root.optJSONArray("stories")?.let { arr ->
        for (i in 0 until arr.length()) {
            val s = arr.optJSONObject(i) ?: continue
            val sources = mutableListOf<Source>()
            s.optJSONArray("sources")?.let { sa ->
                for (j in 0 until sa.length()) {
                    val x = sa.optJSONObject(j) ?: continue
                    val url = x.str("url")
                    if (url.startsWith("http")) sources += Source(x.str("name"), url, x.str("title"))
                }
            }
            val image = s.optJSONObject("image")
            val imageUrl = image?.str("url")?.takeIf { it.startsWith("https://") }
            val headline = s.str("headline")
            if (headline.isBlank()) continue
            stories += Story(
                id = s.str("id"),
                headline = headline,
                summary = s.str("summary"),
                category = s.str("category"),
                categoryName = s.str("category_name"),
                coverage = s.optInt("coverage", 1),
                publishedAt = parseTime(s.str("published_at")),
                updatedAt = parseTime(s.str("updated_at")),
                score = s.optDouble("score", 0.0),
                imageUrl = imageUrl,
                imageCredit = image?.str("credit")?.takeIf { it.isNotBlank() },
                sources = sources,
            )
        }
    }
    return Feed(parseTime(root.str("generated_at")), categories, stories)
}
