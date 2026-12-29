package com.aura.videodownloader.ui.components

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Build
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.ui.theme.LocalAuraPalette
import java.io.File

/** Fast stack-blur fallback for Android 8-11 (API 26-30) where Compose Modifier.blur is unavailable. */
private fun fastDownscaleBlur(src: Bitmap, radius: Int): Bitmap {
    if (radius <= 0) return src
    val scale = (1f / (1f + radius * 0.45f)).coerceIn(0.06f, 0.7f)
    val w = (src.width * scale).toInt().coerceAtLeast(16)
    val h = (src.height * scale).toInt().coerceAtLeast(16)
    val small = Bitmap.createScaledBitmap(src, w, h, true)
    return Bitmap.createScaledBitmap(small, src.width.coerceAtMost(720), src.height.coerceAtMost(1280), true).also {
        if (small !== it) small.recycle()
    }
}

@Composable
fun AuraWallpaperBackdrop(
    settings: AppSettings,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit
) {
    val palette = LocalAuraPalette.current
    val wallpaperFile = remember(settings.wallpaperPath) {
        settings.wallpaperPath.takeIf { it.isNotBlank() }?.let { File(it) }?.takeIf { it.isFile }
    }

    val rawBitmap = remember(wallpaperFile?.absolutePath, wallpaperFile?.lastModified()) {
        wallpaperFile?.let { f ->
            runCatching { BitmapFactory.decodeFile(f.absolutePath) }.getOrNull()
        }
    }

    val displayBitmap = remember(rawBitmap, settings.blurRadius) {
        if (rawBitmap == null) null
        else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S || settings.blurRadius <= 0) rawBitmap
        else fastDownscaleBlur(rawBitmap, settings.blurRadius)
    }

    val brightnessScale = (settings.wallpaperBrightness / 100f).coerceIn(0.2f, 1.6f)
    val colorFilter = remember(brightnessScale) {
        ColorFilter.colorMatrix(
            ColorMatrix().apply {
                setToScale(brightnessScale, brightnessScale, brightnessScale, 1f)
            }
        )
    }

    Box(modifier = modifier.fillMaxSize().background(palette.bgRoot)) {
        if (displayBitmap != null) {
            val imgMod = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && settings.blurRadius > 0) {
                Modifier.fillMaxSize().blur(settings.blurRadius.dp)
            } else {
                Modifier.fillMaxSize()
            }
            Image(
                bitmap = displayBitmap.asImageBitmap(),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                colorFilter = colorFilter,
                modifier = imgMod
            )
            // Subtle dark/light readability scrim
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(
                        if (palette.isDark) Color(0xFF0B1120).copy(alpha = 0.28f)
                        else Color.White.copy(alpha = 0.20f)
                    )
            )
        } else {
            // Signature Aura ambient gradient when no custom wallpaper is set
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(
                        if (palette.isDark) {
                            Brush.verticalGradient(
                                listOf(Color(0xFF0B1120), Color(0xFF0F172A), Color(0xFF0B1120))
                            )
                        } else {
                            Brush.verticalGradient(
                                listOf(Color(0xFFEFF6FF), Color(0xFFF1F5F9), Color(0xFFE2E8F0))
                            )
                        }
                    )
            )
        }

        content()
    }
}

@Composable
fun GlassCard(
    settings: AppSettings,
    modifier: Modifier = Modifier,
    cornerRadius: Dp = 16.dp,
    isSubCard: Boolean = false,
    accentBorderColor: Color? = null,
    contentPadding: Dp = 14.dp,
    content: @Composable ColumnScope.() -> Unit
) {
    val palette = LocalAuraPalette.current
    val hasWallpaper = settings.wallpaperPath.isNotBlank() && File(settings.wallpaperPath).isFile
    val shape = RoundedCornerShape(cornerRadius)

    val bgColor = if (hasWallpaper) {
        val alpha = ((settings.glassOpacity / 100f) + if (isSubCard) 0.08f else 0f).coerceIn(0.22f, 0.96f)
        if (palette.isDark) Color(0xFF0F172A).copy(alpha = alpha)
        else Color.White.copy(alpha = alpha)
    } else {
        if (isSubCard) palette.subCardBase else palette.cardBase
    }

    val borderColor = when {
        accentBorderColor != null -> accentBorderColor
        hasWallpaper -> if (palette.isDark) Color.White.copy(alpha = 0.22f) else Color.White.copy(alpha = 0.72f)
        else -> palette.border
    }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(shape)
            .background(bgColor)
            .border(if (accentBorderColor != null) 1.5.dp else 1.dp, borderColor, shape)
            .padding(contentPadding),
        content = content
    )
}
