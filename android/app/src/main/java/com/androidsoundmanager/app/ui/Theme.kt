package com.androidsoundmanager.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/*
 * A neutral grouped look with one warm accent (caramel). The accent is kept for the selected
 * tab, the primary button, the playing state, the waveform and the word "Current"; everything
 * else is gray, white (light) or near-black (dark). Dynamic color is not used, so the accent
 * stays the same on every phone. All text pairs meet WCAG AA (4.5:1), also on selected rows.
 */

private val CaramelLight = Color(0xFF9E521C)
private val CaramelDark = Color(0xFFEBA25F)

/** Colors of the grouped list that have no Material role of their own. */
@Immutable
class ListColors(
    /** A row (cell) inside a group: white, or near-black in dark mode. */
    val cell: Color,
    /** A selected (opened) row: a quiet neutral fill. */
    val selectedCell: Color,
    /** Hairline between rows. */
    val separator: Color,
    /** Gray fill for search fields and quiet buttons. */
    val fill: Color,
    /** Muted avatar backgrounds, picked by name. */
    val avatars: List<Color>,
    val onAvatar: Color,
)

private val LightList = ListColors(
    cell = Color(0xFFFFFFFF),
    selectedCell = Color(0xFFE8E8E8),
    separator = Color(0xFFD9D9D9),
    fill = Color(0xFFE4E4E4),
    avatars = listOf(
        Color(0xFFDCE0E6), // slate
        Color(0xFFDDE5DA), // sage
        Color(0xFFE9E0D6), // sand
        Color(0xFFE3DCE8), // lilac
        Color(0xFFD8E5E4), // teal
    ),
    onAvatar = Color(0xFF2B2B2B),
)

private val DarkList = ListColors(
    cell = Color(0xFF1C1C1C),
    selectedCell = Color(0xFF2C2C2C),
    separator = Color(0xFF333333),
    fill = Color(0xFF2A2A2A),
    avatars = listOf(
        Color(0xFF3A404A),
        Color(0xFF39453A),
        Color(0xFF4A4038),
        Color(0xFF433C4B),
        Color(0xFF354645),
    ),
    onAvatar = Color(0xFFEDEDED),
)

val LocalListColors = staticCompositionLocalOf { LightList }

private val Light = lightColorScheme(
    primary = CaramelLight,
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFE8E8E8),
    onPrimaryContainer = Color(0xFF1A1A1A),
    inversePrimary = CaramelDark,
    secondary = Color(0xFF5F5F5F),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFE4E4E4),
    onSecondaryContainer = Color(0xFF1A1A1A),
    tertiary = Color(0xFF5F5F5F),
    onTertiary = Color(0xFFFFFFFF),
    tertiaryContainer = Color(0xFFE4E4E4),
    onTertiaryContainer = Color(0xFF1A1A1A),
    background = Color(0xFFF2F2F2),
    onBackground = Color(0xFF1A1A1A),
    surface = Color(0xFFF2F2F2),
    onSurface = Color(0xFF1A1A1A),
    surfaceVariant = Color(0xFFE4E4E4),
    onSurfaceVariant = Color(0xFF5F5F5F),
    surfaceTint = Color.Transparent,
    inverseSurface = Color(0xFF2E2E2E),
    inverseOnSurface = Color(0xFFF2F2F2),
    error = Color(0xFFC4271F),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFADBD8),
    onErrorContainer = Color(0xFF410E0B),
    outline = Color(0xFF8A8A8A),
    outlineVariant = Color(0xFFD9D9D9),
    surfaceBright = Color(0xFFFFFFFF),
    surfaceDim = Color(0xFFE4E4E4),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFFFFFFF),
    surfaceContainer = Color(0xFFFFFFFF),
    surfaceContainerHigh = Color(0xFFFFFFFF),
    surfaceContainerHighest = Color(0xFFE4E4E4),
)

private val Dark = darkColorScheme(
    primary = CaramelDark,
    onPrimary = Color(0xFF2A1600),
    primaryContainer = Color(0xFF2C2C2C),
    onPrimaryContainer = Color(0xFFEDEDED),
    inversePrimary = CaramelLight,
    secondary = Color(0xFFA0A0A0),
    onSecondary = Color(0xFF1A1A1A),
    secondaryContainer = Color(0xFF2A2A2A),
    onSecondaryContainer = Color(0xFFEDEDED),
    tertiary = Color(0xFFA0A0A0),
    onTertiary = Color(0xFF1A1A1A),
    tertiaryContainer = Color(0xFF2A2A2A),
    onTertiaryContainer = Color(0xFFEDEDED),
    background = Color(0xFF0B0B0B),
    onBackground = Color(0xFFEDEDED),
    surface = Color(0xFF0B0B0B),
    onSurface = Color(0xFFEDEDED),
    surfaceVariant = Color(0xFF2A2A2A),
    onSurfaceVariant = Color(0xFFA0A0A0),
    surfaceTint = Color.Transparent,
    inverseSurface = Color(0xFFE6E6E6),
    inverseOnSurface = Color(0xFF1A1A1A),
    error = Color(0xFFFF7A70),
    onError = Color(0xFF2B0000),
    errorContainer = Color(0xFF5C1712),
    onErrorContainer = Color(0xFFFFDAD6),
    outline = Color(0xFF8A8A8A),
    outlineVariant = Color(0xFF333333),
    surfaceBright = Color(0xFF2C2C2C),
    surfaceDim = Color(0xFF0B0B0B),
    surfaceContainerLowest = Color(0xFF0B0B0B),
    surfaceContainerLow = Color(0xFF161616),
    surfaceContainer = Color(0xFF1C1C1C),
    surfaceContainerHigh = Color(0xFF242424),
    surfaceContainerHighest = Color(0xFF2A2A2A),
)

/** 12 dp on groups, menus, dialogs and sheets. Full circles only for play buttons and avatars. */
private val AppShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(12.dp),
    large = RoundedCornerShape(12.dp),
    extraLarge = RoundedCornerShape(12.dp),
)

private val Base = Typography()

private val AppTypography = Base.copy(
    // The screen's large title (Ringtones, Contacts, ...).
    headlineMedium = TextStyle(
        fontWeight = FontWeight.SemiBold,
        fontSize = 30.sp,
        lineHeight = 36.sp,
        letterSpacing = (-0.4).sp,
    ),
    // A sound's or contact's name on its own page.
    titleLarge = TextStyle(
        fontWeight = FontWeight.SemiBold,
        fontSize = 22.sp,
        lineHeight = 28.sp,
        letterSpacing = (-0.2).sp,
    ),
    // Row titles.
    titleMedium = TextStyle(
        fontWeight = FontWeight.Medium,
        fontSize = 17.sp,
        lineHeight = 22.sp,
        letterSpacing = 0.sp,
    ),
    // Metadata under a row title (durations, ringtone names).
    bodySmall = TextStyle(
        fontWeight = FontWeight.Normal,
        fontSize = 13.sp,
        lineHeight = 18.sp,
        letterSpacing = 0.sp,
    ),
    // Section labels above groups.
    labelMedium = TextStyle(
        fontWeight = FontWeight.Medium,
        fontSize = 13.sp,
        lineHeight = 18.sp,
        letterSpacing = 0.sp,
    ),
)

/** Figures of equal width, so times and counts don't jiggle as they change. */
fun TextStyle.tabular(): TextStyle = copy(fontFeatureSettings = "tnum")

@Composable
fun SoundManagerTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    CompositionLocalProvider(LocalListColors provides if (dark) DarkList else LightList) {
        MaterialTheme(
            colorScheme = if (dark) Dark else Light,
            shapes = AppShapes,
            typography = AppTypography,
            content = content,
        )
    }
}
