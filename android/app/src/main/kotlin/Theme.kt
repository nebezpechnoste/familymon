package io.github.nebezpechnoste.familymon

import androidx.annotation.StringRes
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.res.stringResource
import kotlin.math.roundToInt

private val Light = lightColorScheme(
    primary = Color(0xFF1D3557),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD5E3F7),
    onPrimaryContainer = Color(0xFF10233D),
    secondaryContainer = Color(0xFFE3EAF4),
    onSecondaryContainer = Color(0xFF1D3557),
    background = Color(0xFFF5F7FA),
    surface = Color(0xFFF5F7FA),
    surfaceContainerLow = Color.White,
    surfaceContainerHigh = Color.White,
    surfaceContainerHighest = Color(0xFFE3EAF4),
    onSurfaceVariant = Color(0xFF55606E),
    errorContainer = Color(0xFFFFE0E0),
    onErrorContainer = Color(0xFF7A1B1B),
)

private val Dark = darkColorScheme(
    primary = Color(0xFF8FB4E8),
    onPrimary = Color(0xFF0E2038),
    primaryContainer = Color(0xFF2B4A75),
    onPrimaryContainer = Color(0xFFDCE8FA),
    secondaryContainer = Color(0xFF2A3546),
    onSecondaryContainer = Color(0xFFD3E0F3),
    background = Color(0xFF10151D),
    surface = Color(0xFF10151D),
    surfaceContainerLow = Color(0xFF1A212C),
    surfaceContainerHigh = Color(0xFF232C39),
    surfaceContainerHighest = Color(0xFF303B4B),
    onSurfaceVariant = Color(0xFFAAB6C6),
    errorContainer = Color(0xFF5C1F1F),
    onErrorContainer = Color(0xFFFFDAD6),
)

@Composable
fun FamilymonTheme(content: @Composable () -> Unit) =
    MaterialTheme(if (isSystemInDarkTheme()) Dark else Light, content = content)

/** A category as the dashboard paints it: pastel with dark text, readable on light and dark. */
enum class Category(@param:StringRes val title: Int, val fill: Color, val text: Color) {
    SCHOOL(R.string.cat_school, Color(0xFFC7FFD9), Color(0xFF114D2C)),
    HOMEWORK(R.string.cat_homework, Color(0xFFC7FFD9), Color(0xFF114D2C)),
    GAMES(R.string.cat_games, Color(0xFFFFD0D0), Color(0xFF7A1B1B)),
    SOCIAL(R.string.cat_social, Color(0xFFFFE0C2), Color(0xFF8C4612)),
    MESSAGING(R.string.cat_messaging, Color(0xFFFFF3B0), Color(0xFF6E5300)),
    VIDEO(R.string.cat_video, Color(0xFFD4D4FF), Color(0xFF2B2B8C)),
    CODE(R.string.cat_code, Color(0xFFD0E8FF), Color(0xFF144469)),
    MUSIC(R.string.cat_music, Color(0xFFF3D1F0), Color(0xFF6B1F63)),
    PRODUCTIVITY(R.string.cat_productivity, Color(0xFFD0E8FF), Color(0xFF144469)),
    BROWSING_OTHER(R.string.cat_browsing_other, Color(0xFFEFEFEF), Color(0xFF444444)),
    UNKNOWN(R.string.cat_unknown, Color(0xFFE0E0E0), Color(0xFF555555)),
    IDLE(R.string.cat_idle, Color(0xFFE0E0E0), Color(0xFF555555));

    /** In the bar there is no text to tell the pastels apart, so they are a bit stronger. */
    val bar: Color get() = lerp(fill, text, 0.25f)

    companion object {
        /** Null for one that a newer familymon has added. */
        fun of(name: String) = entries.find { it.name.equals(name, ignoreCase = true) }
    }
}

@Composable
fun categoryTitle(name: String): String =
    Category.of(name)?.let { stringResource(it.title) } ?: childText(name).replace('_', ' ')

@Composable
fun duration(seconds: Double): String {
    val minutes = (seconds / 60).roundToInt()
    return when {
        seconds > 0 && seconds < 60 -> stringResource(R.string.under_a_minute)
        minutes < 60 -> stringResource(R.string.minutes, minutes)
        minutes % 60 == 0 -> stringResource(R.string.hours, minutes / 60)
        else -> stringResource(R.string.hours_minutes, minutes / 60, minutes % 60)
    }
}
