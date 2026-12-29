package com.aura.videodownloader.engine

import android.content.Context
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.util.Locale

data class MediaProbeInfo(
    val filepath: String,
    val duration: Double? = null,
    val videoCodec: String? = null,
    val audioCodec: String? = null,
    val width: Int? = null,
    val height: Int? = null,
    val fps: Double? = null
) {
    val hasVideo: Boolean get() = !videoCodec.isNullOrBlank()
    val hasAudio: Boolean get() = !audioCodec.isNullOrBlank()
}

object FfmpegConverter {

    private val DURATION_RE = Regex("""Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)""")
    private val VIDEO_RE = Regex("""Stream #\d+:\d+.*?Video:\s*([a-zA-Z0-9_]+)""")
    private val VIDEO_LINE_RE = Regex("""Stream #\d+:\d+.*?Video:([^\r\n]+)""")
    private val RES_RE = Regex("""\b(\d{2,5})x(\d{2,5})\b""")
    private val FPS_RE = Regex("""(\d+(?:\.\d+)?)\s*fps\b""")
    private val TBR_RE = Regex("""(\d+(?:\.\d+)?)\s*tbr\b""")
    private val AUDIO_RE = Regex("""Stream #\d+:\d+.*?Audio:\s*([a-zA-Z0-9_]+)""")
    private val OUT_TIME_RE = Regex("""^(\d+):(\d+):(\d+(?:\.\d+)?)$""")

    private val IMAGE_ONLY_CODECS = setOf("mjpeg", "png", "webp", "gif", "bmp", "tiff", "avif")
    private val SMART_PASSTHROUGH_CODECS = setOf("h264", "avc", "avc1", "hevc", "h265", "hev1", "hvc1")
    private val HEVC_CODECS = setOf("hevc", "h265", "hev1", "hvc1")
    private val MP4_SAFE_AUDIO = setOf("aac", "mp3", "ac3", "eac3", "alac")

    private fun hmsToSeconds(h: String, m: String, s: String): Double {
        return h.toInt() * 3600.0 + m.toInt() * 60.0 + s.toDouble()
    }

    private fun buildProcessBuilder(context: Context, args: List<String>): ProcessBuilder {
        val ffBin = EngineInit.getFfmpegBin(context)
            ?: throw RuntimeException("内置 FFmpeg 引擎尚未就绪，请等待初始化完成。")
        val fullCmd = listOf(ffBin.absolutePath) + args
        val pb = ProcessBuilder(fullCmd)
        val libDirs = mutableListOf<String>()
        EngineInit.getFfmpegLibDir(context)?.let { libDirs.add(it.absolutePath) }
        val pythonLib = File(context.applicationContext.noBackupFilesDir, "youtubedl-android/packages/python/usr/lib")
        if (pythonLib.isDirectory) libDirs.add(pythonLib.absolutePath)
        context.applicationContext.applicationInfo.nativeLibraryDir?.takeIf { it.isNotBlank() }?.let { libDirs.add(it) }
        val existing = pb.environment()["LD_LIBRARY_PATH"].orEmpty()
        if (existing.isNotBlank()) libDirs.add(existing)
        if (libDirs.isNotEmpty()) {
            pb.environment()["LD_LIBRARY_PATH"] = libDirs.distinct().joinToString(":")
        }
        return pb
    }

    fun probeMediaInfo(context: Context, filepath: String): MediaProbeInfo {
        val pb = buildProcessBuilder(context, listOf("-hide_banner", "-i", filepath))
        pb.redirectErrorStream(true)
        val proc = pb.start()
        val output = proc.inputStream.bufferedReader().use { it.readText() }
        runCatching { proc.waitFor() }

        val duration = DURATION_RE.find(output)?.let {
            hmsToSeconds(it.groupValues[1], it.groupValues[2], it.groupValues[3])
        }
        val videoCodec = VIDEO_RE.find(output)?.groupValues?.get(1)?.lowercase(Locale.US)
        var width: Int? = null
        var height: Int? = null
        var fps: Double? = null
        VIDEO_LINE_RE.find(output)?.groupValues?.get(1)?.let { vline ->
            RES_RE.find(vline)?.let { rm ->
                width = rm.groupValues[1].toIntOrNull()
                height = rm.groupValues[2].toIntOrNull()
            }
            val fm = FPS_RE.find(vline) ?: TBR_RE.find(vline)
            fm?.groupValues?.get(1)?.toDoubleOrNull()?.let { v ->
                if (v in 1.0..240.0) fps = v
            }
        }
        val audioCodec = AUDIO_RE.find(output)?.groupValues?.get(1)?.lowercase(Locale.US)

        return MediaProbeInfo(
            filepath = filepath,
            duration = duration,
            videoCodec = videoCodec,
            audioCodec = audioCodec,
            width = width,
            height = height,
            fps = fps
        )
    }

    fun probeSampleBytes(context: Context, sample: ByteArray, suffix: String = ".ts"): MediaProbeInfo? {
        if (sample.size < 1024) return null
        val tmp = File.createTempFile("aura_probe_", suffix, context.cacheDir)
        return try {
            tmp.writeBytes(sample)
            probeMediaInfo(context, tmp.absolutePath)
        } catch (_: Throwable) {
            null
        } finally {
            tmp.delete()
        }
    }

    private fun runFfmpegWithProgress(
        context: Context,
        args: List<String>,
        totalDuration: Double?,
        detailLabel: String,
        cancelToken: CancelToken,
        onProgress: ((ConvertProgress) -> Unit)?
    ): Pair<Int, String> {
        cancelToken.raiseIfCancelled()
        onProgress?.invoke(ConvertProgress(0f, 0.0, totalDuration, "", detailLabel))

        val pb = buildProcessBuilder(context, args)
        val proc = pb.start()
        cancelToken.registerProcess(proc)

        val stderrLines = ArrayDeque<String>()
        val errThread = Thread {
            runCatching {
                BufferedReader(InputStreamReader(proc.errorStream)).useLines { lines ->
                    lines.forEach { ln ->
                        synchronized(stderrLines) {
                            stderrLines.addLast(ln)
                            if (stderrLines.size > 60) stderrLines.removeFirst()
                        }
                    }
                }
            }
        }.apply { isDaemon = true; start() }

        var outSec = 0.0
        var speedText = ""
        var lastEmit = 0L

        try {
            BufferedReader(InputStreamReader(proc.inputStream)).useLines { lines ->
                for (rawLine in lines) {
                    if (cancelToken.isCancelled) {
                        runCatching { proc.destroyForcibly() }
                        throw DownloadCancelledException("MP4 转换已被用户取消")
                    }
                    val line = rawLine.trim()
                    val eqIdx = line.indexOf('=')
                    if (eqIdx <= 0) continue
                    val key = line.substring(0, eqIdx).trim()
                    val value = line.substring(eqIdx + 1).trim()

                    when (key) {
                        "out_time" -> {
                            OUT_TIME_RE.matchEntire(value)?.let { m ->
                                outSec = hmsToSeconds(m.groupValues[1], m.groupValues[2], m.groupValues[3])
                            }
                        }
                        "out_time_us" -> {
                            value.toLongOrNull()?.takeIf { it > 0 }?.let { us ->
                                outSec = maxOf(outSec, us / 1_000_000.0)
                            }
                        }
                        "speed" -> {
                            if (value.isNotEmpty() && value != "N/A") speedText = value
                        }
                        "progress" -> {
                            val now = System.currentTimeMillis()
                            if (value == "end") {
                                val finalDur = totalDuration ?: outSec
                                onProgress?.invoke(ConvertProgress(100f, finalDur, finalDur, speedText, detailLabel))
                            } else if (onProgress != null && now - lastEmit >= 100L) {
                                val pct = if (totalDuration != null && totalDuration > 0) {
                                    ((outSec / totalDuration) * 100.0).coerceIn(0.0, 99.5).toFloat()
                                } else {
                                    ((1.0 - 1.0 / (1.0 + outSec / 30.0)) * 95.0).coerceIn(0.0, 95.0).toFloat()
                                }
                                onProgress.invoke(ConvertProgress(pct, outSec, totalDuration, speedText, detailLabel))
                                lastEmit = now
                            }
                        }
                    }
                }
            }
            val code = proc.waitFor()
            runCatching { errThread.join(1500) }
            if (cancelToken.isCancelled) throw DownloadCancelledException("MP4 转换已被用户取消")
            val errTail = synchronized(stderrLines) { stderrLines.takeLast(12).joinToString("\n") }
            return Pair(code, errTail)
        } finally {
            cancelToken.unregisterProcess(proc)
        }
    }

    /**
     * Convert downloaded media into a clean, faststart MP4 file using unified Smart Convert,
     * Force H.264, Force HEVC, or Fast Copy mode with live progress callbacks.
     */
    fun convertToMp4(
        context: Context,
        inputFile: File,
        outputFile: File,
        mode: ConvertMode,
        cancelToken: CancelToken,
        knownDuration: Double? = null,
        onProgress: ((ConvertProgress) -> Unit)? = null,
        onLog: ((String) -> Unit)? = null
    ) {
        cancelToken.raiseIfCancelled()
        outputFile.parentFile?.mkdirs()

        val probe = probeMediaInfo(context, inputFile.absolutePath)
        val totalDuration = probe.duration ?: knownDuration

        if (!probe.hasVideo) {
            throw RuntimeException("下载的文件不包含有效视频流（可能仅为网页或音频）")
        }
        val vCodec = probe.videoCodec.orEmpty()
        if (vCodec in IMAGE_ONLY_CODECS && (totalDuration == null || totalDuration < 0.2)) {
            throw RuntimeException("检测到静态图片（$vCodec），并非有效视频流")
        }

        val aCodec = probe.audioCodec.orEmpty()
        onLog?.invoke(
            "[MP4 转换] 源编码检测: 视频=${vCodec.ifEmpty { "未知" }}, 音频=${aCodec.ifEmpty { "无" }}, 时长=${FormatUtils.formatDuration(totalDuration)}"
        )

        val basePrefix = listOf("-y", "-hide_banner", "-loglevel", "error", "-i", inputFile.absolutePath)
        val baseSuffix = listOf("-movflags", "+faststart", "-progress", "pipe:1", "-nostats", outputFile.absolutePath)

        fun buildAudioArgs(copyIfSafe: Boolean): List<String> {
            if (!probe.hasAudio) return listOf("-an")
            return if (copyIfSafe && aCodec in MP4_SAFE_AUDIO) {
                listOf("-c:a", "copy")
            } else {
                listOf("-c:a", "aac", "-b:a", "192k")
            }
        }

        val attempts = mutableListOf<Pair<String, List<String>>>()

        when (mode) {
            ConvertMode.SMART -> {
                if (vCodec in SMART_PASSTHROUGH_CODECS) {
                    val isHevc = vCodec in HEVC_CODECS
                    val tagArgs = if (isHevc) listOf("-tag:v", "hvc1") else emptyList()
                    val detail = if (isHevc) "智能秒封装 (HEVC/H.265 原画无损)" else "智能秒封装 (H.264/AVC 原画无损)"
                    attempts.add(detail to (basePrefix + listOf("-c:v", "copy") + tagArgs + buildAudioArgs(true) + baseSuffix))
                    if (isHevc) {
                        // Dolby Vision / non-standard HEVC tag fallback
                        attempts.add("智能秒封装 (HEVC 兼容封装)" to (basePrefix + listOf("-c:v", "copy") + buildAudioArgs(true) + baseSuffix))
                    }
                    // Final fallback: re-encode to H.264
                    attempts.add("兼容回退 · H.264 标准重编码" to (basePrefix + listOf("-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p") + buildAudioArgs(false) + baseSuffix))
                } else {
                    attempts.add("智能转码 · H.264 + AAC 标准 MP4" to (basePrefix + listOf("-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p") + buildAudioArgs(false) + baseSuffix))
                }
            }
            ConvertMode.FORCE_H264 -> {
                attempts.add("强制重编码 · H.264 / AVC" to (basePrefix + listOf("-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p") + buildAudioArgs(false) + baseSuffix))
            }
            ConvertMode.FORCE_HEVC -> {
                attempts.add("强制重编码 · HEVC / H.265" to (basePrefix + listOf("-c:v", "libx265", "-preset", "fast", "-crf", "25", "-tag:v", "hvc1", "-pix_fmt", "yuv420p") + buildAudioArgs(false) + baseSuffix))
                attempts.add("HEVC 回退 · H.264 / AVC" to (basePrefix + listOf("-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p") + buildAudioArgs(false) + baseSuffix))
            }
            ConvertMode.FAST_COPY -> {
                val tagArgs = if (vCodec in HEVC_CODECS) listOf("-tag:v", "hvc1") else emptyList()
                attempts.add("极速无损封装 MP4" to (basePrefix + listOf("-c:v", "copy") + tagArgs + buildAudioArgs(true) + baseSuffix))
                attempts.add("无损回退 · 音频转 AAC 封装" to (basePrefix + listOf("-c:v", "copy") + buildAudioArgs(false) + baseSuffix))
            }
        }

        var lastErr = ""
        for ((idx, pair) in attempts.withIndex()) {
            val (detail, args) = pair
            if (idx > 0) {
                onLog?.invoke("[MP4 转换] 正在自动尝试备选方案: $detail")
            } else {
                onLog?.invoke("[MP4 转换] 执行方案: $detail")
            }
            val (code, errTail) = runFfmpegWithProgress(
                context = context,
                args = args,
                totalDuration = totalDuration,
                detailLabel = detail,
                cancelToken = cancelToken,
                onProgress = onProgress
            )
            if (code == 0 && outputFile.isFile && outputFile.length() > 1024L) {
                return
            }
            lastErr = "退出码 $code: $errTail"
            outputFile.delete()
        }
        throw RuntimeException("FFmpeg 转换 MP4 失败 ($lastErr)")
    }
}
