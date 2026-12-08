package com.munim.sarkotha

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val LightColors = lightColorScheme(
    primary = Color(0xFF0B6E4F),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFE3F1EC),
    onPrimaryContainer = Color(0xFF0B6E4F),
    background = Color(0xFFF4F2EE),
    onBackground = Color(0xFF1C1B19),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF1C1B19),
    surfaceVariant = Color(0xFFE4E0D8),
    onSurfaceVariant = Color(0xFF6B675F),
    secondaryContainer = Color(0xFFD5EDE4),   // selected menu row
    onSecondaryContainer = Color(0xFF0B4F39),
    surfaceContainerLow = Color(0xFFFFFFFF),  // side menu background
    surfaceContainerHigh = Color(0xFFFFFFFF), // dialogs
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFF4CC29A),
    onPrimary = Color(0xFF00281C),
    primaryContainer = Color(0xFF1D3029),
    onPrimaryContainer = Color(0xFF9FE5C9),
    background = Color(0xFF141412),
    onBackground = Color(0xFFEEEBE4),
    surface = Color(0xFF1E1D1A),
    onSurface = Color(0xFFEEEBE4),
    surfaceVariant = Color(0xFF2E2C28),
    onSurfaceVariant = Color(0xFFA29D93),
    secondaryContainer = Color(0xFF1D3B30),   // selected menu row
    onSecondaryContainer = Color(0xFFB8EBD6),
    surfaceContainerLow = Color(0xFF1E1D1A),  // side menu background
    surfaceContainerHigh = Color(0xFF26251F), // dialogs
)

/** Theme choices in Settings. */
const val THEME_PHONE = 0
const val THEME_LIGHT = 1
const val THEME_DARK = 2

@Composable
fun isDark(mode: Int): Boolean = when (mode) {
    THEME_LIGHT -> false
    THEME_DARK -> true
    else -> isSystemInDarkTheme()
}

@Composable
fun SarkothaTheme(mode: Int = THEME_PHONE, content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (isDark(mode)) DarkColors else LightColors,
        content = content,
    )
}
