package io.github.nebezpechnoste.familymon

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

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
