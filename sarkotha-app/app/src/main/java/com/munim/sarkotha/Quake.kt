package com.munim.sarkotha

import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/** Earthquake banner (0.0.7). The app reads this free public list of the US Geological Survey itself (magnitude 2.5+,
 *  last 24 hours, updated every minute), so it does not wait for the 30-minute news run. It is not a warning system. */
const val QUAKE_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"

/** The banner disappears this long after the earthquake. */
const val QUAKE_SHOW_MS = 6 * 60 * 60 * 1000L

class Quake(
    val time: Long,       // when it happened (milliseconds)
    val magnitude: Double,
    val lat: Double,
    val lon: Double,
    val place: String,    // in English, e.g. "15 km NNE of Netrakona, Bangladesh"
    val url: String,      // the USGS page about it
)

private class District(val name: String, val lat: Double, val lon: Double)

private val DISTRICTS = listOf(
    District("ঢাকা", 23.78, 90.40), District("গাজীপুর", 24.00, 90.42), District("নারায়ণগঞ্জ", 23.62, 90.50),
    District("নরসিংদী", 23.92, 90.72), District("মুন্সীগঞ্জ", 23.54, 90.53), District("মানিকগঞ্জ", 23.86, 90.00),
    District("টাঙ্গাইল", 24.25, 89.92), District("কিশোরগঞ্জ", 24.44, 90.78), District("ফরিদপুর", 23.61, 89.84),
    District("মাদারীপুর", 23.17, 90.20), District("গোপালগঞ্জ", 23.01, 89.83), District("শরীয়তপুর", 23.21, 90.35),
    District("রাজবাড়ী", 23.76, 89.65), District("ময়মনসিংহ", 24.75, 90.41), District("নেত্রকোনা", 24.88, 90.73),
    District("জামালপুর", 24.92, 89.95), District("শেরপুর", 25.02, 90.02), District("সিলেট", 24.90, 91.87),
    District("সুনামগঞ্জ", 25.07, 91.40), District("মৌলভীবাজার", 24.48, 91.77), District("হবিগঞ্জ", 24.38, 91.41),
    District("চট্টগ্রাম", 22.34, 91.83), District("কক্সবাজার", 21.44, 91.98), District("রাঙামাটি", 22.64, 92.19),
    District("বান্দরবান", 22.20, 92.22), District("খাগড়াছড়ি", 23.11, 91.98), District("ফেনী", 23.02, 91.40),
    District("নোয়াখালী", 22.87, 91.10), District("লক্ষ্মীপুর", 22.94, 90.84), District("চাঁদপুর", 23.23, 90.66),
    District("কুমিল্লা", 23.46, 91.18), District("ব্রাহ্মণবাড়িয়া", 23.96, 91.11), District("রাজশাহী", 24.37, 88.60),
    District("নাটোর", 24.41, 88.98), District("নওগাঁ", 24.80, 88.94), District("চাঁপাইনবাবগঞ্জ", 24.60, 88.27),
    District("পাবনা", 24.00, 89.24), District("সিরাজগঞ্জ", 24.45, 89.70), District("বগুড়া", 24.85, 89.37),
    District("জয়পুরহাট", 25.10, 89.02), District("রংপুর", 25.75, 89.25), District("দিনাজপুর", 25.63, 88.64),
    District("গাইবান্ধা", 25.33, 89.54), District("কুড়িগ্রাম", 25.81, 89.65), District("লালমনিরহাট", 25.92, 89.45),
    District("নীলফামারী", 25.93, 88.86), District("ঠাকুরগাঁও", 26.03, 88.46), District("পঞ্চগড়", 26.33, 88.55),
    District("খুলনা", 22.82, 89.55), District("বাগেরহাট", 22.66, 89.79), District("সাতক্ষীরা", 22.72, 89.07),
    District("যশোর", 23.17, 89.21), District("নড়াইল", 23.17, 89.51), District("মাগুরা", 23.49, 89.42),
    District("ঝিনাইদহ", 23.54, 89.17), District("কুষ্টিয়া", 23.90, 89.12), District("চুয়াডাঙ্গা", 23.64, 88.84),
    District("মেহেরপুর", 23.76, 88.63), District("বরিশাল", 22.70, 90.37), District("পটুয়াখালী", 22.36, 90.33),
    District("ভোলা", 22.69, 90.65), District("পিরোজপুর", 22.58, 89.97), District("ঝালকাঠি", 22.64, 90.20),
    District("বরগুনা", 22.16, 90.12),
)

private val COUNTRIES = listOf(
    "India" to "ভারতে", "Myanmar" to "মিয়ানমারে", "Burma" to "মিয়ানমারে", "Nepal" to "নেপালে", "Bhutan" to "ভুটানে",
    "China" to "চীনে", "Xizang" to "চীনে", "Tibet" to "চীনে", "Bay of Bengal" to "বঙ্গোপসাগরে",
)

/** Distance over the ground in kilometres. */
private fun km(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
    val r = Math.PI / 180
    val a = sin((lat2 - lat1) * r / 2).let { it * it } +
        cos(lat1 * r) * cos(lat2 * r) * sin((lon2 - lon1) * r / 2).let { it * it }
    return 2 * 6371 * asin(sqrt(a))
}

private fun nearest(q: Quake): Pair<District, Double> =
    DISTRICTS.map { it to km(q.lat, q.lon, it.lat, it.lon) }.minByOrNull { it.second }!!

private fun inBangladesh(q: Quake): Boolean = q.place.trim().endsWith("Bangladesh")

/** Only earthquakes in Bangladesh, or outside but near and strong enough that people here may have felt them. */
fun matters(q: Quake): Boolean {
    if (inBangladesh(q)) return true
    val far = nearest(q).second
    return when {
        far <= 100 -> q.magnitude >= 3.5
        far <= 300 -> q.magnitude >= 4.5
        far <= 600 -> q.magnitude >= 5.5
        far <= 1000 -> q.magnitude >= 6.5
        else -> false
    }
}

/** Reads the USGS list; keeps only the earthquakes that matter here, newest first. */
fun parseQuakes(json: String): List<Quake> {
    val out = mutableListOf<Quake>()
    val features = JSONObject(json).optJSONArray("features") ?: return out
    for (i in 0 until features.length()) {
        val f = features.optJSONObject(i) ?: continue
        val p = f.optJSONObject("properties") ?: continue
        val at = f.optJSONObject("geometry")?.optJSONArray("coordinates") ?: continue
        val magnitude = p.optDouble("mag", Double.NaN)
        val lon = at.optDouble(0, Double.NaN) // the list gives longitude first
        val lat = at.optDouble(1, Double.NaN)
        val time = p.optLong("time", 0L)
        if (p.optString("type", "") != "earthquake" || magnitude.isNaN() || lat.isNaN() || lon.isNaN() || time <= 0L) continue
        val q = Quake(time, magnitude, lat, lon, p.optString("place", ""), p.optString("url", ""))
        if (matters(q)) out += q
    }
    return out.sortedByDescending { it.time }
}

/** What the banner shows now: the newest earthquake of the last hours that the reader has not closed. */
fun quakeToShow(quakes: List<Quake>, closedTime: Long, now: Long): Quake? =
    quakes.firstOrNull { it.time > closedTime && now - it.time < QUAKE_SHOW_MS }

/** A stronger one shortly before it (so a small aftershock does not hide the main earthquake). */
fun strongerBefore(quakes: List<Quake>, shown: Quake, now: Long): Quake? =
    quakes.filter { it.time < shown.time && now - it.time < QUAKE_SHOW_MS && it.magnitude > shown.magnitude }
        .maxByOrNull { it.magnitude }

/** ঢাকা -> ঢাকার, সিলেট -> সিলেটের, ঠাকুরগাঁও -> ঠাকুরগাঁওয়ের */
private fun ofName(name: String): String = name + when (name.trimEnd('ঁ').last()) {
    'ও' -> "য়ের"
    in "ািীুূৃেৈোৌ" -> "র"
    else -> "ের"
}

fun quakeTitle(q: Quake): String {
    val (district, far) = nearest(q)
    if (inBangladesh(q)) return "ভূমিকম্প: " + ofName(district.name) + " কাছে"
    val where = COUNTRIES.firstOrNull { q.place.contains(it.first) }?.second ?: "বাংলাদেশের বাইরে"
    return "ভূমিকম্প: " + where + ", " + district.name + " থেকে " + bn(far.roundToInt()) + " কিমি দূরে"
}

private val DHAKA: TimeZone = TimeZone.getTimeZone("Asia/Dhaka")

/** "সকাল ১১:২৩", in Bangladesh time */
fun quakeClock(time: Long): String {
    val hour = Calendar.getInstance(DHAKA).apply { timeInMillis = time }.get(Calendar.HOUR_OF_DAY)
    val part = when (hour) {
        in 4..5 -> "ভোর"
        in 6..11 -> "সকাল"
        in 12..14 -> "দুপুর"
        in 15..17 -> "বিকেল"
        in 18..19 -> "সন্ধ্যা"
        else -> "রাত"
    }
    return part + " " + bnVersion(SimpleDateFormat("h:mm", Locale.US).apply { timeZone = DHAKA }.format(Date(time)))
}

fun quakeMagnitude(q: Quake): String = "মাত্রা " + bnVersion(String.format(Locale.US, "%.1f", q.magnitude))

fun quakeDetails(q: Quake, now: Long): String =
    quakeMagnitude(q) + " · " + quakeClock(q.time) + " · " + timeAgo(q.time, now)
