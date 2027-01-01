package io.github.nebezpechnoste.familymon

import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.res.stringResource
import kotlin.math.roundToInt

/** A category as the dashboard paints it: pastel with dark text, readable on light and dark. */
internal enum class Category(@param:StringRes val title: Int, val fill: Color, val text: Color) {
    SCHOOL(R.string.laptops_cat_school, Color(0xFFC7FFD9), Color(0xFF114D2C)),
    HOMEWORK(R.string.laptops_cat_homework, Color(0xFFC7FFD9), Color(0xFF114D2C)),
    GAMES(R.string.laptops_cat_games, Color(0xFFFFD0D0), Color(0xFF7A1B1B)),
    SOCIAL(R.string.laptops_cat_social, Color(0xFFFFE0C2), Color(0xFF8C4612)),
    MESSAGING(R.string.laptops_cat_messaging, Color(0xFFFFF3B0), Color(0xFF6E5300)),
    VIDEO(R.string.laptops_cat_video, Color(0xFFD4D4FF), Color(0xFF2B2B8C)),
    CODE(R.string.laptops_cat_code, Color(0xFFD0E8FF), Color(0xFF144469)),
    MUSIC(R.string.laptops_cat_music, Color(0xFFF3D1F0), Color(0xFF6B1F63)),
    PRODUCTIVITY(R.string.laptops_cat_productivity, Color(0xFFD0E8FF), Color(0xFF144469)),
    BROWSING_OTHER(R.string.laptops_cat_browsing_other, Color(0xFFEFEFEF), Color(0xFF444444)),
    UNKNOWN(R.string.laptops_cat_unknown, Color(0xFFE0E0E0), Color(0xFF555555)),
    IDLE(R.string.laptops_cat_idle, Color(0xFFE0E0E0), Color(0xFF555555));

    /** In the bar there is no text to tell the pastels apart, so they are a bit stronger. */
    val bar: Color get() = lerp(fill, text, 0.25f)

    companion object {
        /** Null for one that a newer familymon has added. */
        fun of(name: String) = entries.find { it.name.equals(name, ignoreCase = true) }
    }
}

@Composable
internal fun categoryTitle(name: String): String =
    Category.of(name)?.let { stringResource(it.title) } ?: childText(name).replace('_', ' ')

@Composable
internal fun duration(seconds: Double): String {
    val minutes = (seconds / 60).roundToInt()
    return when {
        seconds > 0 && seconds < 60 -> stringResource(R.string.laptops_under_a_minute)
        minutes < 60 -> stringResource(R.string.laptops_minutes, minutes)
        minutes % 60 == 0 -> stringResource(R.string.laptops_hours, minutes / 60)
        else -> stringResource(R.string.laptops_hours_minutes, minutes / 60, minutes % 60)
    }
}
