package com.munim.sarkotha

/** Where the reader is in the list (0.0.7): going to a news number, and coming back to the story they left. */

/** The place of the story with this id; if it has left the feed, the story now nearest to its old place. */
fun placeOf(ids: List<String>, id: String?, oldPlace: Int): Int {
    val at = if (id == null) -1 else ids.indexOf(id)
    return if (at >= 0) at else oldPlace.coerceIn(0, maxOf(0, ids.size - 1))
}

/** Keeps only the digits of what was typed (৯২ or 92), at most 4, as 0-9. */
fun typedDigits(text: String): String = text.mapNotNull { c ->
    when (c) {
        in '0'..'9' -> c
        in '০'..'৯' -> '0' + (c - '০')
        else -> null
    }
}.take(4).joinToString("")

/** The page of the typed news number, or null when there is no such number in a list of `count` stories. */
fun pageOfNumber(digits: String, count: Int): Int? = digits.toIntOrNull()?.takeIf { it in 1..count }?.minus(1)

/** The "go back" button after a jump stays for this many swipes. */
const val RETURN_SWIPES = 3

/** Remembers the story left by a jump. Counts swipes from the story jumped to, up or down; no time limit. */
data class JumpReturn(val leftId: String, val atId: String, val swipes: Int = 0) {
    /** The reader is now on this story: null when they have moved on. A refreshed list that keeps the reader on the
     *  same story is not a swipe. */
    fun on(id: String): JumpReturn? = when {
        id == atId -> this
        swipes + 1 >= RETURN_SWIPES -> null
        else -> copy(atId = id, swipes = swipes + 1)
    }
}
