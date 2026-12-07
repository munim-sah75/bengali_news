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
)

const val ALL = "all"

class NewsViewModel(app: Application) : AndroidViewModel(app) {

    private val repo = NewsRepository(app)
    private val _state = MutableStateFlow(UiState(feed = repo.cached()))
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        refresh()
        checkForUpdate()
    }

    private fun checkForUpdate() {
        viewModelScope.launch {
            val latest = repo.latestAppVersion() ?: return@launch
            if (isNewer(latest, BuildConfig.VERSION_NAME)) {
                _state.update { it.copy(newVersion = latest.removePrefix("v")) }
            }
        }
    }

    fun refresh() {
        if (_state.value.refreshing) return
        _state.update { it.copy(refreshing = true, error = null) }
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

    fun selectCategory(id: String) {
        _state.update { it.copy(category = id) }
    }

    fun toggleSort() {
        _state.update { it.copy(sortLatest = !it.sortLatest) }
    }
}
