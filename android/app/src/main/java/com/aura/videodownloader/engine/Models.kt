package com.aura.videodownloader.engine

import java.util.Locale
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean

class DownloadCancelledException(message: String = "任务已被用户取消") : RuntimeException(message)

enum class ConvertMode(val key: String, val shortTitle: String, val label: String) {
    SMART(
        key = "smart",
        shortTitle = "智能转换（推荐）",
        label = "智能转换（H.264/AVC/HEVC/H.265 自动秒封装，其余转 H.264）"
    ),
    FORCE_H264(
        key = "h264",
        shortTitle = "强制 H.264 / AVC",
        label = "强制重编码 H.264 / AVC（全设备最高兼容性）"
    ),
    FORCE_HEVC(
        key = "hevc",
        shortTitle = "强制 HEVC / H.265",
        label = "强制重编码 HEVC / H.265（高画质高压缩 · 更小体积）"
    ),
    FAST_COPY(
        key = "copy",
        shortTitle = "极速无损封装",
        label = "极速无损封装（仅转换 MP4 容器 · 不重编码）"
    );

    companion object {
        fun fromKey(raw: String?): ConvertMode {
            if (raw == "smart_hevc") return SMART
            return entries.firstOrNull { it.key == raw } ?: SMART
        }
    }
}

data class VideoQualityOption(
    val label: String,
    val targetHeight: Int? = null,
    val targetFps: Int? = null,
    val biliQn: Int? = null,
    val specificFormatId: String? = null,
    val specificStreamUrl: String? = null,
    val probedSourceUrl: String = ""
) {
    companion object {
        fun defaultAutoBest() = VideoQualityOption(
            label = "自动最高画质（粘贴链接后自动探测源站画质）",
            targetHeight = null
        )
    }
}

enum class TaskStage(val displayName: String) {
    WAITING("等待中"),
    SNIFFING("正在解析网页"),
    DOWNLOADING("正在下载视频"),
    CONVERTING("正在转换 MP4"),
    COMPLETED("已完成"),
    FAILED("失败"),
    CANCELLED("已取消")
}

data class DownloadProgress(
    val percent: Float,
    val downloadedBytes: Long = 0L,
    val totalBytes: Long? = null,
    val speedBps: Double? = null,
    val etaSeconds: Int? = null,
    val detail: String = ""
)

data class ConvertProgress(
    val percent: Float,
    val processedSeconds: Double = 0.0,
    val totalSeconds: Double? = null,
    val speedText: String = "",
    val detail: String = ""
)

data class VideoTask(
    val id: String,
    val index: Int,
    val url: String,
    val title: String = "",
    val stage: TaskStage = TaskStage.WAITING,
    val downloadPercent: Float = 0f,
    val downloadDetail: String = "",
    val convertPercent: Float = 0f,
    val convertDetail: String = "",
    val outputDisplayPath: String? = null,
    val outputContentUri: String? = null,
    val errorMessage: String = ""
)

data class CrawledVideoEntry(
    val url: String,
    val title: String,
    val duration: String = "",
    val sourcePage: Int = 1
)

data class BiliUserInfo(
    val uname: String,
    val mid: Long,
    val isVip: Boolean,
    val vipLabel: String,
    val avatarPath: String = ""
)

data class AppSettings(
    val isDarkTheme: Boolean = true,
    val wallpaperPath: String = "",
    val wallpaperBrightness: Int = 85, // 20..160 (%)
    val glassOpacity: Int = 78,        // 25..96 (%)
    val blurRadius: Int = 18,          // 0..36 (dp)
    val convertMode: ConvertMode = ConvertMode.SMART
)

data class DownloadedVideoItem(
    val name: String,
    val contentUri: String,
    val sizeBytes: Long,
    val dateAddedSec: Long,
    val durationMs: Long
)

class CancelToken {
    private val cancelled = AtomicBoolean(false)
    private val processes = CopyOnWriteArrayList<Process>()
    private val ytDlpProcessIds = CopyOnWriteArrayList<String>()

    val isCancelled: Boolean get() = cancelled.get()

    fun cancel() {
        cancelled.set(true)
        for (p in processes) {
            runCatching { p.destroyForcibly() }
        }
        for (pid in ytDlpProcessIds) {
            runCatching { com.yausername.youtubedl_android.YoutubeDL.getInstance().destroyProcessById(pid) }
        }
    }

    fun raiseIfCancelled() {
        if (cancelled.get()) throw DownloadCancelledException()
    }

    fun registerProcess(process: Process) {
        processes.add(process)
        if (cancelled.get()) {
            runCatching { process.destroyForcibly() }
        }
    }

    fun unregisterProcess(process: Process) {
        processes.remove(process)
    }

    fun registerYtDlpId(processId: String) {
        ytDlpProcessIds.add(processId)
        if (cancelled.get()) {
            runCatching { com.yausername.youtubedl_android.YoutubeDL.getInstance().destroyProcessById(processId) }
        }
    }

    fun unregisterYtDlpId(processId: String) {
        ytDlpProcessIds.remove(processId)
    }
}

object FormatUtils {
    private val URL_EXTRACT_REGEX = Regex("""https?://[^\s"'<>\]\)）】，。！？；;]+""", RegexOption.IGNORE_CASE)
    private val INVALID_FILENAME_REGEX = Regex("""[<>:"/\\|?*\u0000-\u001F]""")
    private val WHITESPACE_REGEX = Regex("""\s+""")

    fun parseUrlLines(rawText: String): List<String> {
        val result = LinkedHashSet<String>()
        rawText.lineSequence().forEach { line ->
            val trimmed = line.trim()
            if (trimmed.isEmpty() || trimmed.startsWith("#")) return@forEach
            val matches = URL_EXTRACT_REGEX.findAll(trimmed).map { it.value.trimEnd('.', ',', ';', ')', ']', '”', '’') }.toList()
            if (matches.isNotEmpty()) {
                result.addAll(matches)
            } else if (trimmed.startsWith("http://", true) || trimmed.startsWith("https://", true)) {
                result.add(trimmed)
            }
        }
        return result.toList()
    }

    fun formatBytes(numBytes: Long?): String {
        if (numBytes == null || numBytes < 0) return "--"
        var value = numBytes.toDouble()
        val units = arrayOf("B", "KB", "MB", "GB", "TB")
        for (unit in units) {
            if (value < 1024.0 || unit == "TB") {
                return if (unit == "B") "${value.toLong()} B" else String.format(Locale.US, "%.2f %s", value, unit)
            }
            value /= 1024.0
        }
        return String.format(Locale.US, "%.2f TB", value)
    }

    fun formatSpeed(bps: Double?): String {
        if (bps == null || bps <= 0.0) return "--/s"
        return "${formatBytes(bps.toLong())}/s"
    }

    fun formatDuration(seconds: Double?): String {
        if (seconds == null || seconds < 0) return "--:--"
        val total = kotlin.math.round(seconds).toLong()
        val hrs = total / 3600
        val mins = (total % 3600) / 60
        val secs = total % 60
        return if (hrs > 0) {
            String.format(Locale.US, "%02d:%02d:%02d", hrs, mins, secs)
        } else {
            String.format(Locale.US, "%02d:%02d", mins, secs)
        }
    }

    fun sanitizeFilename(name: String?, fallback: String = "video"): String {
        val raw = (name ?: "").trim()
        var cleaned = INVALID_FILENAME_REGEX.replace(raw, "_")
        cleaned = WHITESPACE_REGEX.replace(cleaned, " ").trim(' ', '.')
        if (cleaned.length > 100) {
            cleaned = cleaned.take(100).trimEnd(' ', '.')
        }
        return cleaned.ifEmpty { fallback }
    }
}
