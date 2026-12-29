package com.aura.videodownloader.data

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.engine.BiliUserInfo
import com.aura.videodownloader.engine.ConvertMode
import com.aura.videodownloader.engine.DownloadedVideoItem
import com.aura.videodownloader.engine.FormatUtils
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream

private val Context.dataStore by preferencesDataStore(name = "aura_settings")

class SettingsStore(private val context: Context) {

    private object Keys {
        val IS_DARK_THEME = booleanPreferencesKey("is_dark_theme")
        val WALLPAPER_PATH = stringPreferencesKey("wallpaper_path")
        val WALLPAPER_BRIGHTNESS = intPreferencesKey("wallpaper_brightness")
        val GLASS_OPACITY = intPreferencesKey("glass_opacity")
        val BLUR_RADIUS = intPreferencesKey("blur_radius")
        val CONVERT_MODE = stringPreferencesKey("convert_mode")

        val BILI_UNAME = stringPreferencesKey("bili_uname")
        val BILI_MID = longPreferencesKey("bili_mid")
        val BILI_IS_VIP = booleanPreferencesKey("bili_is_vip")
        val BILI_VIP_LABEL = stringPreferencesKey("bili_vip_label")
        val BILI_AVATAR_PATH = stringPreferencesKey("bili_avatar_path")
    }

    val userDataDir: File
        get() = File(context.filesDir, "UserData").apply { mkdirs() }

    val wallpapersDir: File
        get() = File(userDataDir, "wallpapers").apply { mkdirs() }

    val bilibiliCookieFile: File
        get() = File(userDataDir, "bilibili_cookies.txt")

    val bilibiliAvatarFile: File
        get() = File(userDataDir, "bili_avatar.png")

    val tempWorkRoot: File
        get() = File(context.cacheDir, "vdl_temp").apply { mkdirs() }

    val settingsFlow: Flow<AppSettings> = context.dataStore.data.map { prefs ->
        AppSettings(
            isDarkTheme = prefs[Keys.IS_DARK_THEME] ?: true,
            wallpaperPath = prefs[Keys.WALLPAPER_PATH] ?: "",
            wallpaperBrightness = (prefs[Keys.WALLPAPER_BRIGHTNESS] ?: 85).coerceIn(20, 160),
            glassOpacity = (prefs[Keys.GLASS_OPACITY] ?: 78).coerceIn(25, 96),
            blurRadius = (prefs[Keys.BLUR_RADIUS] ?: 18).coerceIn(0, 36),
            convertMode = ConvertMode.fromKey(prefs[Keys.CONVERT_MODE])
        )
    }

    val biliUserFlow: Flow<BiliUserInfo?> = context.dataStore.data.map { prefs ->
        val uname = prefs[Keys.BILI_UNAME].orEmpty()
        if (uname.isBlank()) null
        else BiliUserInfo(
            uname = uname,
            mid = prefs[Keys.BILI_MID] ?: 0L,
            isVip = prefs[Keys.BILI_IS_VIP] ?: false,
            vipLabel = prefs[Keys.BILI_VIP_LABEL].orEmpty(),
            avatarPath = prefs[Keys.BILI_AVATAR_PATH].orEmpty()
        )
    }

    suspend fun currentSettings(): AppSettings = settingsFlow.first()

    suspend fun setDarkTheme(isDark: Boolean) {
        context.dataStore.edit { it[Keys.IS_DARK_THEME] = isDark }
    }

    suspend fun setConvertMode(mode: ConvertMode) {
        context.dataStore.edit { it[Keys.CONVERT_MODE] = mode.key }
    }

    suspend fun setWallpaperAdjustments(brightness: Int, opacity: Int, blur: Int) {
        context.dataStore.edit {
            it[Keys.WALLPAPER_BRIGHTNESS] = brightness.coerceIn(20, 160)
            it[Keys.GLASS_OPACITY] = opacity.coerceIn(25, 96)
            it[Keys.BLUR_RADIUS] = blur.coerceIn(0, 36)
        }
    }

    suspend fun importWallpaperFromUri(uri: Uri): String? = withContext(Dispatchers.IO) {
        runCatching {
            val rawBytes = context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
                ?: return@withContext null
            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(rawBytes, 0, rawBytes.size, opts)
            val maxEdge = maxOf(opts.outWidth, opts.outHeight).coerceAtLeast(1)
            val sample = if (maxEdge > 2160) Integer.highestOneBit(maxEdge / 1440).coerceAtLeast(1) else 1

            val decOpts = BitmapFactory.Options().apply { inSampleSize = sample }
            val bmp = BitmapFactory.decodeByteArray(rawBytes, 0, rawBytes.size, decOpts)
                ?: return@withContext null

            val scaled = if (maxOf(bmp.width, bmp.height) > 2160) {
                val ratio = 2160f / maxOf(bmp.width, bmp.height)
                val m = Matrix().apply { postScale(ratio, ratio) }
                Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true).also {
                    if (it !== bmp) bmp.recycle()
                }
            } else bmp

            // Clean older wallpapers to save space
            wallpapersDir.listFiles()?.forEach { it.delete() }
            val dest = File(wallpapersDir, "wallpaper_${System.currentTimeMillis()}.jpg")
            FileOutputStream(dest).use { out ->
                scaled.compress(Bitmap.CompressFormat.JPEG, 92, out)
            }
            scaled.recycle()

            context.dataStore.edit { it[Keys.WALLPAPER_PATH] = dest.absolutePath }
            dest.absolutePath
        }.getOrNull()
    }

    suspend fun clearWallpaper() = withContext(Dispatchers.IO) {
        wallpapersDir.listFiles()?.forEach { it.delete() }
        context.dataStore.edit { it[Keys.WALLPAPER_PATH] = "" }
    }

    suspend fun saveBiliUser(user: BiliUserInfo?) {
        context.dataStore.edit { prefs ->
            if (user == null) {
                prefs.remove(Keys.BILI_UNAME)
                prefs.remove(Keys.BILI_MID)
                prefs.remove(Keys.BILI_IS_VIP)
                prefs.remove(Keys.BILI_VIP_LABEL)
                prefs.remove(Keys.BILI_AVATAR_PATH)
            } else {
                prefs[Keys.BILI_UNAME] = user.uname
                prefs[Keys.BILI_MID] = user.mid
                prefs[Keys.BILI_IS_VIP] = user.isVip
                prefs[Keys.BILI_VIP_LABEL] = user.vipLabel
                prefs[Keys.BILI_AVATAR_PATH] = user.avatarPath
            }
        }
    }

    fun getActiveBilibiliCookiePath(): String? {
        val f = bilibiliCookieFile
        return if (f.isFile && f.length() > 32L) f.absolutePath else null
    }

    /**
     * Export a finished MP4 file into Android's public Movies/AURA视频下载器 directory
     * via MediaStore (API 29+) or public Movies directory (API 26-28).
     * Returns Pair(contentUriString, humanDisplayPath).
     */
    suspend fun exportMp4ToPublicMovies(sourceMp4: File, rawTitle: String): Pair<String, String> =
        withContext(Dispatchers.IO) {
            val cleanBase = FormatUtils.sanitizeFilename(rawTitle, "aura_video")
            val relativeDir = "${Environment.DIRECTORY_MOVIES}/AURA视频下载器"

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val displayName = "${cleanBase}.mp4"
                val values = ContentValues().apply {
                    put(MediaStore.Video.Media.DISPLAY_NAME, displayName)
                    put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                    put(MediaStore.Video.Media.RELATIVE_PATH, relativeDir)
                    put(MediaStore.Video.Media.IS_PENDING, 1)
                }
                val resolver = context.contentResolver
                val collection = MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                val itemUri = resolver.insert(collection, values)
                    ?: throw RuntimeException("无法在系统相册 Movies/AURA视频下载器 创建视频条目")

                try {
                    resolver.openOutputStream(itemUri)?.use { out ->
                        FileInputStream(sourceMp4).use { input ->
                            input.copyTo(out, bufferSize = 65536)
                        }
                    } ?: throw RuntimeException("无法写入目标 MP4 文件流")

                    val doneValues = ContentValues().apply {
                        put(MediaStore.Video.Media.IS_PENDING, 0)
                    }
                    resolver.update(itemUri, doneValues, null, null)
                } catch (e: Exception) {
                    runCatching { resolver.delete(itemUri, null, null) }
                    throw e
                }

                Pair(itemUri.toString(), "$relativeDir/$displayName")
            } else {
                @Suppress("DEPRECATION")
                val moviesDir = File(
                    Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MOVIES),
                    "AURA视频下载器"
                ).apply { mkdirs() }
                var dest = File(moviesDir, "$cleanBase.mp4")
                var counter = 1
                while (dest.exists()) {
                    dest = File(moviesDir, "$cleanBase ($counter).mp4")
                    counter++
                }
                sourceMp4.copyTo(dest, overwrite = true)

                val values = ContentValues().apply {
                    put(MediaStore.Video.Media.DATA, dest.absolutePath)
                    put(MediaStore.Video.Media.DISPLAY_NAME, dest.name)
                    put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                }
                val uri = context.contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
                Pair(uri?.toString() ?: Uri.fromFile(dest).toString(), dest.absolutePath)
            }
        }

    /** Query all videos saved inside Movies/AURA视频下载器. */
    suspend fun listDownloadedVideos(): List<DownloadedVideoItem> = withContext(Dispatchers.IO) {
        val items = mutableListOf<DownloadedVideoItem>()
        val projection = arrayOf(
            MediaStore.Video.Media._ID,
            MediaStore.Video.Media.DISPLAY_NAME,
            MediaStore.Video.Media.SIZE,
            MediaStore.Video.Media.DATE_ADDED,
            MediaStore.Video.Media.DURATION
        )
        val selection = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            "${MediaStore.Video.Media.RELATIVE_PATH} LIKE ?"
        } else {
            @Suppress("DEPRECATION")
            "${MediaStore.Video.Media.DATA} LIKE ?"
        }
        val selectionArgs = arrayOf("%AURA视频下载器%")
        val sortOrder = "${MediaStore.Video.Media.DATE_ADDED} DESC"

        runCatching {
            context.contentResolver.query(
                MediaStore.Video.Media.EXTERNAL_CONTENT_URI,
                projection,
                selection,
                selectionArgs,
                sortOrder
            )?.use { cursor ->
                val idCol = cursor.getColumnIndexOrThrow(MediaStore.Video.Media._ID)
                val nameCol = cursor.getColumnIndexOrThrow(MediaStore.Video.Media.DISPLAY_NAME)
                val sizeCol = cursor.getColumnIndexOrThrow(MediaStore.Video.Media.SIZE)
                val dateCol = cursor.getColumnIndexOrThrow(MediaStore.Video.Media.DATE_ADDED)
                val durCol = cursor.getColumnIndexOrThrow(MediaStore.Video.Media.DURATION)
                while (cursor.moveToNext()) {
                    val id = cursor.getLong(idCol)
                    val uri = ContentUris.withAppendedId(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, id)
                    items.add(
                        DownloadedVideoItem(
                            name = cursor.getString(nameCol) ?: "video.mp4",
                            contentUri = uri.toString(),
                            sizeBytes = cursor.getLong(sizeCol),
                            dateAddedSec = cursor.getLong(dateCol),
                            durationMs = cursor.getLong(durCol)
                        )
                    )
                }
            }
        }
        items
    }

    /**
     * Delete selected MediaStore video URIs.
     * Returns Pair(deletedCount, urisRequiringUserConsent) so API 29/30+ can fall back to
     * MediaStore.createDeleteRequest for files owned by a previous app install.
     */
    suspend fun deleteDownloadedVideos(contentUris: List<String>): Pair<Int, List<Uri>> =
        withContext(Dispatchers.IO) {
            var deleted = 0
            val needConsent = mutableListOf<Uri>()
            val resolver = context.contentResolver
            for (raw in contentUris) {
                val uri = runCatching { Uri.parse(raw) }.getOrNull() ?: continue
                try {
                    val rows = resolver.delete(uri, null, null)
                    if (rows > 0) {
                        deleted++
                    } else {
                        needConsent.add(uri)
                    }
                } catch (_: SecurityException) {
                    needConsent.add(uri)
                } catch (_: Throwable) {
                    // File may already be removed
                }
            }
            Pair(deleted, needConsent)
        }
}
