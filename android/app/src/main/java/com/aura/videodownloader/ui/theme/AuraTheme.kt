package com.aura.videodownloader.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

data class AuraPalette(
    val isDark: Boolean,
    val bgRoot: Color,
    val cardBase: Color,
    val subCardBase: Color,
    val border: Color,
    val textPrimary: Color,
    val textSecondary: Color,
    val textMuted: Color,
    val accentCyan: Color,
    val accentIndigo: Color,
    val success: Color,
    val warning: Color,
    val danger: Color
)

val DarkAuraPalette = AuraPalette(
    isDark = true,
    bgRoot = Color(0xFF0B1120),
    cardBase = Color(0xFF111827),
    subCardBase = Color(0xFF162033),
    border = Color(0xFF1E293B),
    textPrimary = Color(0xFFF1F5F9),
    textSecondary = Color(0xFF94A3B8),
    textMuted = Color(0xFF64748B),
    accentCyan = Color(0xFF38BDF8),
    accentIndigo = Color(0xFF6366F1),
    success = Color(0xFF10B981),
    warning = Color(0xFFF59E0B),
    danger = Color(0xFFF43F5E)
)

val LightAuraPalette = AuraPalette(
    isDark = false,
    bgRoot = Color(0xFFF1F5F9),
    cardBase = Color(0xFFFFFFFF),
    subCardBase = Color(0xFFF4F7FB),
    border = Color(0xFFDCE3EE),
    textPrimary = Color(0xFF0F172A),
    textSecondary = Color(0xFF475569),
    textMuted = Color(0xFF64748B),
    accentCyan = Color(0xFF0284C7),
    accentIndigo = Color(0xFF4F46E5),
    success = Color(0xFF059669),
    warning = Color(0xFFD97706),
    danger = Color(0xFFE11D48)
)

val LocalAuraPalette = staticCompositionLocalOf { DarkAuraPalette }

private val DarkColors = darkColorScheme(
    primary = Color(0xFF38BDF8),
    onPrimary = Color(0xFF082F49),
    secondary = Color(0xFF6366F1),
    onSecondary = Color.White,
    tertiary = Color(0xFF10B981),
    background = Color(0xFF0B1120),
    onBackground = Color(0xFFF1F5F9),
    surface = Color(0xFF111827),
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = Color(0xFF162033),
    onSurfaceVariant = Color(0xFF94A3B8),
    outline = Color(0xFF243247),
    error = Color(0xFFF43F5E)
)

private val LightColors = lightColorScheme(
    primary = Color(0xFF0284C7),
    onPrimary = Color.White,
    secondary = Color(0xFF4F46E5),
    onSecondary = Color.White,
    tertiary = Color(0xFF059669),
    background = Color(0xFFF1F5F9),
    onBackground = Color(0xFF0F172A),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF0F172A),
    surfaceVariant = Color(0xFFF4F7FB),
    onSurfaceVariant = Color(0xFF475569),
    outline = Color(0xFFDCE3EE),
    error = Color(0xFFE11D48)
)

@Composable
fun AuraVideoDownloaderTheme(
    isDark: Boolean,
    content: @Composable () -> Unit
) {
    val palette = if (isDark) DarkAuraPalette else LightAuraPalette
    val colorScheme = if (isDark) DarkColors else LightColors

    CompositionLocalProvider(LocalAuraPalette provides palette) {
        MaterialTheme(
            colorScheme = colorScheme,
            content = content
        )
    }
}
