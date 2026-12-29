package com.aura.videodownloader.engine

import android.content.Context
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

data class EngineStatus(
    val ready: Boolean = false,
    val initializing: Boolean = true,
    val ytDlpVersion: String = "",
    val ffmpegPath: String = "",
    val error: String? = null
)

object EngineInit {
    private val initMutex = Mutex()
    private val _status = MutableStateFlow(EngineStatus())
    val status: StateFlow<EngineStatus> = _status.asStateFlow()

    private var cachedFfmpegBin: File? = null
    private var cachedFfmpegLibDir: File? = null

    suspend fun ensureInitialized(context: Context): EngineStatus = initMutex.withLock {
        val current = _status.value
        if (current.ready) return current

        _status.value = current.copy(initializing = true, error = null)
        return withContext(Dispatchers.IO) {
            try {
                YoutubeDL.getInstance().init(context.applicationContext)
                FFmpeg.getInstance().init(context.applicationContext)

                val (ffBin, ffLib) = locateExtractedFfmpeg(context.applicationContext)
                cachedFfmpegBin = ffBin
                cachedFfmpegLibDir = ffLib

                val ver = runCatching {
                    YoutubeDL.getInstance().version(context.applicationContext) ?: "bundled"
                }.getOrDefault("bundled")

                val readyState = EngineStatus(
                    ready = true,
                    initializing = false,
                    ytDlpVersion = ver,
                    ffmpegPath = ffBin?.absolutePath.orEmpty(),
                    error = null
                )
                _status.value = readyState
                readyState
            } catch (e: Throwable) {
                val errState = EngineStatus(
                    ready = false,
                    initializing = false,
                    error = e.message ?: e.toString()
                )
                _status.value = errState
                errState
            }
        }
    }

    suspend fun updateYtDlpCore(context: Context): String = withContext(Dispatchers.IO) {
        ensureInitialized(context)
        val status = YoutubeDL.getInstance().updateYoutubeDL(
            context.applicationContext,
            YoutubeDL.UpdateChannel.STABLE
        )
        val ver = runCatching {
            YoutubeDL.getInstance().version(context.applicationContext) ?: "latest"
        }.getOrDefault("latest")
        _status.value = _status.value.copy(ytDlpVersion = ver)
        when (status) {
            YoutubeDL.UpdateStatus.DONE -> "内核已更新至最新版本 ($ver)"
            YoutubeDL.UpdateStatus.ALREADY_UP_TO_DATE -> "当前内核已是最新版本 ($ver)"
            else -> "内核检查完成 ($ver)"
        }
    }

    fun getFfmpegBin(context: Context): File? {
        cachedFfmpegBin?.takeIf { it.isFile }?.let { return it }
        val (bin, lib) = locateExtractedFfmpeg(context.applicationContext)
        cachedFfmpegBin = bin
        cachedFfmpegLibDir = lib
        return bin
    }

    fun getFfmpegLibDir(context: Context): File? {
        cachedFfmpegLibDir?.takeIf { it.isDirectory }?.let { return it }
        val (bin, lib) = locateExtractedFfmpeg(context.applicationContext)
        cachedFfmpegBin = bin
        cachedFfmpegLibDir = lib
        return lib
    }

    private fun locateExtractedFfmpeg(appContext: Context): Pair<File?, File?> {
        val ffmpegPkgDir = File(appContext.noBackupFilesDir, "youtubedl-android/packages/ffmpeg")
        val libDir = File(ffmpegPkgDir, "usr/lib").takeIf { it.isDirectory }

        // Primary (Android 10+ W^X compliant): youtubedl-android 0.18+ places executable as nativeLibraryDir/libffmpeg.so
        val nativeDir = appContext.applicationInfo.nativeLibraryDir?.let { File(it) }
        val nativeFfmpeg = nativeDir?.let { File(it, "libffmpeg.so") }
        if (nativeFfmpeg != null && nativeFfmpeg.isFile) {
            return Pair(nativeFfmpeg, libDir ?: nativeDir)
        }

        // Legacy fallback: usr/bin/ffmpeg under noBackupFilesDir
        val directBin = File(ffmpegPkgDir, "usr/bin/ffmpeg")
        if (directBin.isFile) {
            directBin.setExecutable(true, false)
            return Pair(directBin, libDir)
        }

        val ydlRoot = File(appContext.noBackupFilesDir, "youtubedl-android")
        if (ydlRoot.isDirectory) {
            val foundBin = ydlRoot.walkTopDown().firstOrNull { it.isFile && (it.name == "ffmpeg" || it.name == "libffmpeg.so") }
            if (foundBin != null) {
                foundBin.setExecutable(true, false)
                val libCandidate = File(foundBin.parentFile?.parentFile, "lib")
                return Pair(foundBin, libCandidate.takeIf { it.isDirectory } ?: libDir)
            }
        }
        return Pair(null, libDir)
    }
}
