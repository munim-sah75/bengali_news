package com.munim.sarkotha

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/** Theme choices in Settings. */
const val THEME_PHONE = 0
const val THEME_LIGHT = 1
const val THEME_DARK = 2

/** Colour choices in Settings (Personalisation). Add a new colour: one more ACCENT_ number and one Accent below. */
const val ACCENT_GREEN = 0
const val ACCENT_RED = 1
const val ACCENT_BLUE = 2
const val ACCENT_YELLOW = 3
const val ACCENT_PURPLE = 4
const val ACCENT_ROSE = 5  // 0.0.7

/** The colour parts that change with the chosen colour. Backgrounds and text colours never change. */
class AccentSet(
    val primary: Color,
    val onPrimary: Color,
    val container: Color,
    val onContainer: Color,
    val selected: Color,   // selected row in the side menu
    val onSelected: Color,
)

class Accent(
    val id: Int,
    val name: String,     // shown in Settings
    val brand: Color,     // the logo background and the share card colour (same in light and dark)
    val light: AccentSet,
    val dark: AccentSet,
)

val ACCENTS = listOf(
    Accent(
        ACCENT_GREEN, "সবুজ", Color(0xFF0B6E4F),
        AccentSet(Color(0xFF0B6E4F), Color.White, Color(0xFFE3F1EC), Color(0xFF0B6E4F), Color(0xFFD5EDE4), Color(0xFF0B4F39)),
        AccentSet(Color(0xFF4CC29A), Color(0xFF00281C), Color(0xFF1D3029), Color(0xFF9FE5C9), Color(0xFF1D3B30), Color(0xFFB8EBD6)),
    ),
    Accent(
        ACCENT_RED, "লাল", Color(0xFFB3261E),
        AccentSet(Color(0xFFB3261E), Color.White, Color(0xFFFCE4E2), Color(0xFF8C1D18), Color(0xFFF9D3D0), Color(0xFF6E1611)),
        AccentSet(Color(0xFFF2867C), Color(0xFF4A0A06), Color(0xFF3A1E1C), Color(0xFFFFCDC8), Color(0xFF4A2421), Color(0xFFFFD9D4)),
    ),
    Accent(
        ACCENT_BLUE, "নীল", Color(0xFF1A5FB4),
        AccentSet(Color(0xFF1A5FB4), Color.White, Color(0xFFE2ECF8), Color(0xFF14498A), Color(0xFFD3E3F7), Color(0xFF0F3A70)),
        AccentSet(Color(0xFF7FB2F0), Color(0xFF002B57), Color(0xFF1C2A3A), Color(0xFFCBE0FA), Color(0xFF22344A), Color(0xFFD4E6FC)),
    ),
    Accent(
        // a darker gold in light mode, so white text on it stays readable
        ACCENT_YELLOW, "হলুদ", Color(0xFF946200),
        AccentSet(Color(0xFF946200), Color.White, Color(0xFFFFF1D0), Color(0xFF6B4700), Color(0xFFFCE8B8), Color(0xFF5A3C00)),
        AccentSet(Color(0xFFF2C14E), Color(0xFF3D2B00), Color(0xFF3A3220), Color(0xFFFCE6A8), Color(0xFF4A3D1C), Color(0xFFFFE9B0)),
    ),
    Accent(
        ACCENT_PURPLE, "বেগুনি", Color(0xFF6A3FA0),
        AccentSet(Color(0xFF6A3FA0), Color.White, Color(0xFFEFE6FA), Color(0xFF4E2A7F), Color(0xFFE4D7F6), Color(0xFF3D1F66)),
        AccentSet(Color(0xFFC3A4F0), Color(0xFF2E1250), Color(0xFF2A2235), Color(0xFFE6D8FB), Color(0xFF352A45), Color(0xFFEBDFFC)),
    ),
    Accent(
        ACCENT_ROSE, "গোলাপি", Color(0xFFB3246B),
        AccentSet(Color(0xFFB3246B), Color.White, Color(0xFFFBE4EE), Color(0xFF8A1B52), Color(0xFFF8D3E3), Color(0xFF6B1240)),
        AccentSet(Color(0xFFF29AC0), Color(0xFF4A0A2B), Color(0xFF3A1F2C), Color(0xFFFFD2E4), Color(0xFF4A2637), Color(0xFFFFDCE9)),
    ),
)

/** আজকের খেলা's own colour (orange), the same whatever app colour is chosen, so it always stands apart. */
fun khelaColor(dark: Boolean): Color = if (dark) Color(0xFFF59E4B) else Color(0xFFC2570C)
fun khelaSoft(dark: Boolean): Color = if (dark) Color(0xFF33241A) else Color(0xFFFFF1E4)

fun accentOf(id: Int): Accent = ACCENTS.firstOrNull { it.id == id } ?: ACCENTS[0]

/** The chosen colour's brand shade, for the logo and anything drawn outside the normal theme. */
val LocalBrand = staticCompositionLocalOf { ACCENTS[0].brand }

@Composable
fun isDark(mode: Int): Boolean = when (mode) {
    THEME_LIGHT -> false
    THEME_DARK -> true
    else -> isSystemInDarkTheme()
}

@Composable
fun SarkothaTheme(mode: Int = THEME_PHONE, accent: Int = ACCENT_GREEN, content: @Composable () -> Unit) {
    val a = accentOf(accent)
    val scheme = if (isDark(mode)) {
        val c = a.dark
        darkColorScheme(
            primary = c.primary,
            onPrimary = c.onPrimary,
            primaryContainer = c.container,
            onPrimaryContainer = c.onContainer,
            background = Color(0xFF141412),
            onBackground = Color(0xFFEEEBE4),
            surface = Color(0xFF1E1D1A),
            onSurface = Color(0xFFEEEBE4),
            surfaceVariant = Color(0xFF2E2C28),
            onSurfaceVariant = Color(0xFFA29D93),
            secondaryContainer = c.selected,
            onSecondaryContainer = c.onSelected,
            surfaceContainerLow = Color(0xFF1E1D1A),  // side menu background
            surfaceContainerHigh = Color(0xFF26251F), // dialogs
        )
    } else {
        val c = a.light
        lightColorScheme(
            primary = c.primary,
            onPrimary = c.onPrimary,
            primaryContainer = c.container,
            onPrimaryContainer = c.onContainer,
            background = Color(0xFFF4F2EE),
            onBackground = Color(0xFF1C1B19),
            surface = Color(0xFFFFFFFF),
            onSurface = Color(0xFF1C1B19),
            surfaceVariant = Color(0xFFE4E0D8),
            onSurfaceVariant = Color(0xFF6B675F),
            secondaryContainer = c.selected,
            onSecondaryContainer = c.onSelected,
            surfaceContainerLow = Color(0xFFFFFFFF),  // side menu background
            surfaceContainerHigh = Color(0xFFFFFFFF), // dialogs
        )
    }
    CompositionLocalProvider(LocalBrand provides a.brand) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}
