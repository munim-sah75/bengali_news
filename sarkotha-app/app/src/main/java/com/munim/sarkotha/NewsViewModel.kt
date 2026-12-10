package com.munim.sarkotha

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class UiState(
    val feed: Feed? = null,
    val refreshing: Boolean = false,
    val error: String? = null,
    val category: String = ALL,
    val sortLatest: Boolean = true,
    val newVersion: String? = null, // set when a newer app version is published
    val newVersionNotes: String = "", // its "what's new" text
    val topRequest: Int = 0,        // goes up each time the list should jump to the newest story
    val themeMode: Int = THEME_PHONE,
    val accent: Int = ACCENT_GREEN,
)

/** Coming back to the app after this long counts as a new visit: fresh news, from the top. */
private const val NEW_VISIT_MS = 10 * 60 * 1000L

const val ALL = "all"

class NewsViewModel(app: Application) : AndroidViewModel(app) {

    private val repo = NewsRepository(app)
    private val _state = MutableStateFlow(UiState(feed = repo.cached()))
    val state: StateFlow<UiState> = _state.asStateFlow()

    private var hiddenAt = 0L
    private val settings = app.getSharedPreferences("settings", android.content.Context.MODE_PRIVATE)

    init {
        _state.update {
            it.copy(themeMode = settings.getInt("theme", THEME_PHONE), accent = settings.getInt("accent", ACCENT_GREEN))
        }
        refresh()
        checkForUpdate()
    }

    /** The app went to the background (home button, another app, a news link). */
    fun onHidden() {
        hiddenAt = System.currentTimeMillis()
    }

    /** The app is visible again: after a long break, show the newest news from the top. */
    fun onShown() {
        if (hiddenAt > 0L && System.currentTimeMillis() - hiddenAt >= NEW_VISIT_MS) {
            refresh()
            checkForUpdate()
        }
        hiddenAt = 0L
    }

    private fun checkForUpdate() {
        viewModelScope.launch {
            val (latest, notes) = repo.latestRelease() ?: return@launch
            if (isNewer(latest, BuildConfig.VERSION_NAME)) {
                _state.update { it.copy(newVersion = latest, newVersionNotes = notes) }
            }
        }
    }

    fun refresh() {
        if (_state.value.refreshing) return
        _state.update { it.copy(refreshing = true, error = null, topRequest = it.topRequest + 1) }
        viewModelScope.launch {
            try {
                val feed = repo.fetch()
                _state.update { it.copy(feed = feed, refreshing = false) }
            } catch (e: Exception) {
                _state.update {
                    it.copy(refreshing = false, error = "ইন্টারনেট সংযোগ পাওয়া যায়নি। আগের খবর দেখানো হচ্ছে।")
                }
            }
        }
    }

    /** Sends feedback in the background; `done` gets true when it arrived. */
    fun sendFeedback(message: String, contact: String, done: (Boolean) -> Unit) {
        val info = "সারকথা " + BuildConfig.VERSION_NAME + " · Android " + android.os.Build.VERSION.RELEASE +
            " · " + android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL
        viewModelScope.launch { done(repo.sendFeedback(message.trim(), contact.trim(), info)) }
    }

    fun setTheme(mode: Int) {
        settings.edit().putInt("theme", mode).apply()
        _state.update { it.copy(themeMode = mode) }
    }

    fun setAccent(id: Int) {
        settings.edit().putInt("accent", id).apply()
        _state.update { it.copy(accent = id) }
    }

    fun selectCategory(id: String) {
        _state.update { it.copy(category = id) }
    }

    fun toggleSort() {
        _state.update { it.copy(sortLatest = !it.sortLatest) }
    }
}
