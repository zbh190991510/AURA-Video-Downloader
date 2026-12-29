package com.aura.videodownloader.engine

import android.content.Context
import com.aura.videodownloader.data.SettingsStore
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Locale
import kotlin.math.roundToInt

data class ProbeQualitiesResult(
    val sourceUrl: String,
    val title: String,
    val options: List<VideoQualityOption>,
    val note: String = ""
)

data class DownloadConvertResult(
    val title: String,
    val contentUri: String,
    val displayPath: String
)

object VideoDownloader {

    private fun isBilibiliUrl(url: String): Boolean {
        val low = url.lowercase(Locale.US)
        return low.contains("bilibili.com") || low.contains("b23.tv")
    }

    private fun formatTierTitle(height: Int, fps: Int?, vbr: Double?, isBili: Boolean): String {
        val hiFps = (fps ?: 0) >= 50
        return when {
            height >= 2160 -> if (hiFps) "4K 超清 ${fps}帧" else "4K 超清"
            height >= 1440 -> if (hiFps) "2K 超清 ${fps}帧" else "2K 超清"
            height >= 1080 -> when {
                hiFps -> "1080P ${fps}帧"
                isBili && (vbr ?: 0.0) >= 2400.0 -> "1080P 高码率"
                else -> "1080P 高清"
            }
            height >= 720 -> if (hiFps) "720P ${fps}帧" else "720P 高清"
            height >= 480 -> "480P 清晰"
            height > 0 -> "${height}P 流畅"
            else -> "源站原画"
        }
    }

    fun probeUrlQualities(
        context: Context,
        url: String,
        settingsStore: SettingsStore,
        cancelToken: CancelToken = CancelToken()
    ): ProbeQualitiesResult {
        cancelToken.raiseIfCancelled()

        // 1. Dedicated watermark-free short-video resolver
        if (DouyinExtractor.isDouyinUrl(url)) {
            val (meta, opts) = DouyinExtractor.probeQualities(context, url, cancelToken)
            return ProbeQualitiesResult(
                sourceUrl = url,
                title = meta.title,
                options = opts,
                note = "已探测到 ${opts.size} 档无水印原画画质"
            )
        }

        // 2. Multi-platform yt-dlp JSON format inspection
        val cookiePath = if (isBilibiliUrl(url)) settingsStore.getActiveBilibiliCookiePath() else null
        val ydlResult = runCatching {
            val pid = "probe_${System.nanoTime()}"
            val req = YoutubeDLRequest(url).apply {
                addOption("--dump-single-json")
                addOption("--no-playlist")
                addOption("--no-warnings")
                addOption("--socket-timeout", 15)
                if (!cookiePath.isNullOrBlank()) addOption("--cookies", cookiePath)
            }
            cancelToken.registerYtDlpId(pid)
            try {
                val resp = YoutubeDL.getInstance().execute(req, pid)
                val rawOut = resp.out.orEmpty().trim()
                if (rawOut.isEmpty()) null else JSONObject(rawOut)
            } finally {
                cancelToken.unregisterYtDlpId(pid)
            }
        }.getOrNull()

        if (ydlResult != null) {
            val extractor = ydlResult.optString("extractor_key").ifBlank { ydlResult.optString("extractor") }
            val title = ydlResult.optString("title").ifBlank { "视频" }
            val formats = ydlResult.optJSONArray("formats") ?: JSONArray()
            val isBili = isBilibiliUrl(url) || extractor.lowercase(Locale.US).contains("bilibili")

            data class FmtCand(
                val height: Int,
                val width: Int,
                val fps: Int?,
                val vbr: Double,
                val fmtId: String,
                val vcodec: String,
                val qn: Int,
                val hasAudio: Boolean,
                val filesize: Long?
            )

            fun shortCodec(vc: String): String {
                val low = vc.lowercase(Locale.US)
                return when {
                    low.startsWith("hvc") || low.startsWith("hev") || low.contains("265") -> "HEVC"
                    low.startsWith("avc") || low.contains("264") -> "H.264"
                    low.startsWith("av01") || low == "av1" -> "AV1"
                    low.startsWith("vp9") || low.startsWith("vp09") -> "VP9"
                    else -> ""
                }
            }

            fun codecPriority(c: FmtCand): Int {
                val tag = shortCodec(c.vcodec)
                val preferHevc = c.height >= 1440 || (isBili && (c.qn >= 112 || c.vbr >= 2400.0 || (c.fps ?: 0) >= 50))
                return if (preferHevc) {
                    when (tag) {
                        "HEVC" -> 4
                        "H.264" -> 3
                        "AV1" -> 2
                        else -> 1
                    }
                } else {
                    when (tag) {
                        "H.264" -> 3
                        "HEVC" -> 2
                        else -> 1
                    }
                }
            }

            val cands = mutableListOf<FmtCand>()
            for (i in 0 until formats.length()) {
                val f = formats.optJSONObject(i) ?: continue
                val vcodec = f.optString("vcodec")
                if (vcodec == "none") continue
                val h = f.optInt("height", 0)
                val w = f.optInt("width", 0)
                val fps = f.optDouble("fps", 0.0).takeIf { it > 0.0 }?.roundToInt()
                val vbr = f.optDouble("vbr", 0.0).takeIf { it > 0.0 } ?: f.optDouble("tbr", 0.0)
                val fmtId = f.optString("format_id")
                val qn = f.optInt("quality", 0)
                val acodec = f.optString("acodec")
                val hasAudio = acodec.isNotBlank() && acodec != "none"
                val fs = f.optLong("filesize", -1L).takeIf { it > 0L }
                    ?: f.optLong("filesize_approx", -1L).takeIf { it > 0L }
                if (fmtId.isNotBlank() && h > 0) {
                    cands.add(FmtCand(h, w, fps, vbr, fmtId, vcodec, qn, hasAudio, fs))
                }
            }

            if (cands.isNotEmpty()) {
                // Group by tier: prefer clean HEVC on 2K/4K & Bilibili high tiers, H.264 on <=1080p standard tiers
                val grouped = LinkedHashMap<String, FmtCand>()
                val sorted = cands.sortedWith(
                    compareByDescending<FmtCand> { if (isBili) it.qn else 0 }
                        .thenByDescending { it.height }
                        .thenByDescending { it.fps ?: 0 }
                        .thenByDescending { codecPriority(it) }
                        .thenByDescending { it.vbr }
                )
                for (c in sorted) {
                    val fpsBucket = if ((c.fps ?: 0) >= 50) 60 else 30
                    val hiBitrate = isBili && c.height in 1000..1120 && fpsBucket < 50 && (c.qn >= 112 || c.vbr >= 2400.0)
                    val key = if (isBili && c.qn > 0) "bili_${c.qn}" else "${c.height}_${fpsBucket}_$hiBitrate"
                    if (!grouped.containsKey(key)) {
                        grouped[key] = c
                    }
                }

                val opts = grouped.values.map { c ->
                    val tierTitle = formatTierTitle(c.height, c.fps, c.vbr, isBili)
                    val metaParts = mutableListOf<String>()
                    metaParts.add(if (c.fps != null && c.fps > 0) "${c.fps}帧" else "30帧")
                    if (c.width > 0 && c.height > 0) metaParts.add("${c.width}×${c.height}")
                    shortCodec(c.vcodec).takeIf { it.isNotEmpty() }?.let { metaParts.add(it) }
                    if (c.filesize != null) metaParts.add(FormatUtils.formatBytes(c.filesize))

                    val fmtExpr = if (c.hasAudio) c.fmtId else "${c.fmtId}+bestaudio/best"
                    VideoQualityOption(
                        label = "$tierTitle  (${metaParts.joinToString(" · ")})",
                        targetHeight = c.height,
                        targetFps = c.fps,
                        biliQn = c.qn.takeIf { isBili && it > 0 },
                        specificFormatId = fmtExpr,
                        probedSourceUrl = url
                    )
                }

                return ProbeQualitiesResult(
                    sourceUrl = url,
                    title = title,
                    options = opts,
                    note = "已从源站获取到 ${opts.size} 档可选画质"
                )
            }
        }

        // 3. Webpage Sniffer fallback (HLS variants / direct MP4 stream)
        val sniffed = WebSniffer.sniffVideoSource(url, cancelToken)
        val opts = if (sniffed.mediaKind == "m3u8") {
            WebSniffer.probeM3u8Variants(sniffed.mediaUrl, sniffed.referer, url)
        } else {
            listOf(WebSniffer.probeDirectStreamQuality(context, sniffed.mediaUrl, sniffed.referer, url))
        }
        return ProbeQualitiesResult(
            sourceUrl = url,
            title = sniffed.title,
            options = opts,
            note = "网页嗅探识别到 ${opts.size} 档视频流"
        )
    }

    private fun buildYtDlpFormatSelector(quality: VideoQualityOption, url: String): String {
        if (!quality.specificFormatId.isNullOrBlank() && quality.probedSourceUrl == url) {
            return quality.specificFormatId
        }
        val selectors = mutableListOf<String>()
        val isBili = isBilibiliUrl(url)
        val qn = quality.biliQn
        if (isBili && qn != null && qn >= 112) {
            selectors.add("bestvideo[quality=$qn][vcodec^=hvc]+bestaudio/bestvideo[quality=$qn][vcodec^=hev]+bestaudio")
            selectors.add("bestvideo[quality=$qn]+bestaudio/best[quality=$qn]")
        }
        val th = quality.targetHeight
        if (th != null && th > 0) {
            if (th >= 1440) {
                selectors.add("bestvideo[height<=$th][height>=1440][vcodec^=hvc]+bestaudio/bestvideo[height<=$th][height>=1440][vcodec^=hev]+bestaudio")
            }
            selectors.add("bestvideo[height<=$th]+bestaudio/best[height<=$th]/best")
        } else {
            if (isBili) {
                selectors.add("bestvideo[quality>=112][vcodec^=hvc]+bestaudio/bestvideo[quality>=112][vcodec^=hev]+bestaudio")
            }
            selectors.add("bestvideo[height>=1440][vcodec^=hvc]+bestaudio/bestvideo[height>=1440][vcodec^=hev]+bestaudio")
            selectors.add("bestvideo+bestaudio/best")
        }
        return selectors.joinToString("/")
    }

    private fun downloadViaYtDlp(
        url: String,
        workDir: File,
        quality: VideoQualityOption,
        cookiePath: String?,
        cancelToken: CancelToken,
        onStage: ((TaskStage, String) -> Unit)?,
        onProgress: ((DownloadProgress) -> Unit)?,
        onLog: ((String) -> Unit)?
    ): Triple<File, String, Double?> {
        cancelToken.raiseIfCancelled()
        val pid = "dl_${System.nanoTime()}"
        val outTemplate = File(workDir, "raw_%(title).60B.%(ext)s").absolutePath
        val fmtSelector = buildYtDlpFormatSelector(quality, url)

        val req = YoutubeDLRequest(url).apply {
            addOption("-f", fmtSelector)
            addOption("-o", outTemplate)
            addOption("--no-playlist")
            addOption("--no-mtime")
            addOption("--newline")
            addOption("--merge-output-format", "mkv")
            addOption("--socket-timeout", 25)
            addOption("--retries", 3)
            if (!(!quality.specificFormatId.isNullOrBlank() && quality.probedSourceUrl == url)) {
                val th = quality.targetHeight
                if (th == null || th >= 1440 || (quality.biliQn ?: 0) >= 112) {
                    addOption("-S", "res,fps,vcodec:h265")
                }
            }
            if (!cookiePath.isNullOrBlank()) {
                addOption("--cookies", cookiePath)
            }
        }

        onStage?.invoke(TaskStage.DOWNLOADING, "")
        onLog?.invoke("[多平台引擎] 正在拉取媒体流 (格式: $fmtSelector)")

        cancelToken.registerYtDlpId(pid)
        try {
            YoutubeDL.getInstance().execute(req, pid) { progress, etaInSeconds, line ->
                if (cancelToken.isCancelled) return@execute
                val pct = progress.coerceIn(0f, 100f)
                val eta = etaInSeconds.takeIf { it >= 0L }?.toInt()
                onProgress?.invoke(
                    DownloadProgress(
                        percent = pct,
                        etaSeconds = eta,
                        detail = line.trim().take(48)
                    )
                )
            }
        } finally {
            cancelToken.unregisterYtDlpId(pid)
        }

        cancelToken.raiseIfCancelled()
        val mediaFiles = workDir.listFiles()?.filter { f ->
            f.isFile && f.length() > 1024L && !f.name.endsWith(".part") && !f.name.endsWith(".ytdl")
        }?.sortedByDescending { it.length() }.orEmpty()

        val downloaded = mediaFiles.firstOrNull()
            ?: throw RuntimeException("多平台引擎未产出有效视频文件")
        val rawTitle = downloaded.nameWithoutExtension.removePrefix("raw_").ifBlank { "aura_video" }
        return Triple(downloaded, FormatUtils.sanitizeFilename(rawTitle), null)
    }

    suspend fun downloadAndConvertVideo(
        context: Context,
        url: String,
        quality: VideoQualityOption,
        convertMode: ConvertMode,
        settingsStore: SettingsStore,
        cancelToken: CancelToken,
        onStage: ((TaskStage, String) -> Unit)? = null,
        onDownloadProgress: ((DownloadProgress) -> Unit)? = null,
        onConvertProgress: ((ConvertProgress) -> Unit)? = null,
        onLog: ((String) -> Unit)? = null
    ): DownloadConvertResult {
        cancelToken.raiseIfCancelled()
        val status = EngineInit.ensureInitialized(context)
        if (!status.ready) {
            throw RuntimeException("核心引擎初始化失败: ${status.error ?: "未知错误"}")
        }

        val workDir = File(settingsStore.tempWorkRoot, "task_${System.currentTimeMillis()}_${(1000..9999).random()}").apply {
            mkdirs()
        }

        try {
            onStage?.invoke(TaskStage.SNIFFING, "")
            var rawFile: File? = null
            var cleanTitle = "aura_video"
            var knownDuration: Double? = null

            if (DouyinExtractor.isDouyinUrl(url)) {
                val (f, t, d) = DouyinExtractor.downloadStream(
                    url = url,
                    destDir = workDir,
                    quality = quality,
                    cancelToken = cancelToken,
                    onStage = onStage,
                    onProgress = onDownloadProgress,
                    onLog = onLog
                )
                rawFile = f
                cleanTitle = t
                knownDuration = d
            } else if (!quality.specificStreamUrl.isNullOrBlank() && quality.probedSourceUrl == url) {
                // User selected a probed direct/HLS stream directly
                onStage?.invoke(TaskStage.DOWNLOADING, "")
                val streamUrl = quality.specificStreamUrl
                if (WebSniffer.looksLikeM3u8(streamUrl)) {
                    val (f, d) = WebSniffer.downloadM3u8Stream(
                        m3u8Url = streamUrl,
                        destDir = workDir,
                        referer = url,
                        targetHeight = quality.targetHeight,
                        cancelToken = cancelToken,
                        onProgress = onDownloadProgress,
                        onLog = onLog
                    )
                    rawFile = f
                    knownDuration = d
                } else {
                    rawFile = WebSniffer.downloadDirectStream(
                        url = streamUrl,
                        destDir = workDir,
                        referer = url,
                        cancelToken = cancelToken,
                        onProgress = onDownloadProgress,
                        onLog = onLog
                    )
                }
                cleanTitle = FormatUtils.sanitizeFilename(WebSniffer.sniffVideoSource(url, cancelToken).title)
            } else {
                // Primary: yt-dlp; Fallback: deep webpage sniffer + HLS/direct downloader
                val cookiePath = if (isBilibiliUrl(url)) settingsStore.getActiveBilibiliCookiePath() else null
                var ytErr: Throwable? = null
                try {
                    val (f, t, d) = downloadViaYtDlp(
                        url = url,
                        workDir = workDir,
                        quality = quality,
                        cookiePath = cookiePath,
                        cancelToken = cancelToken,
                        onStage = onStage,
                        onProgress = onDownloadProgress,
                        onLog = onLog
                    )
                    rawFile = f
                    cleanTitle = t
                    knownDuration = d
                } catch (e: DownloadCancelledException) {
                    throw e
                } catch (t: Throwable) {
                    ytErr = t
                    onLog?.invoke("[引擎切换] 常规解析未命中，自动启动深度网页嗅探...")
                }

                if (rawFile == null) {
                    try {
                        val sniffed = WebSniffer.sniffVideoSource(url, cancelToken, onLog)
                        cleanTitle = FormatUtils.sanitizeFilename(sniffed.title)
                        onStage?.invoke(TaskStage.DOWNLOADING, cleanTitle)
                        if (sniffed.mediaKind == "m3u8") {
                            val (f, d) = WebSniffer.downloadM3u8Stream(
                                m3u8Url = sniffed.mediaUrl,
                                destDir = workDir,
                                referer = sniffed.referer,
                                targetHeight = quality.targetHeight,
                                cancelToken = cancelToken,
                                onProgress = onDownloadProgress,
                                onLog = onLog
                            )
                            rawFile = f
                            knownDuration = d
                        } else {
                            rawFile = WebSniffer.downloadDirectStream(
                                url = sniffed.mediaUrl,
                                destDir = workDir,
                                referer = sniffed.referer,
                                cancelToken = cancelToken,
                                onProgress = onDownloadProgress,
                                onLog = onLog
                            )
                        }
                    } catch (e: DownloadCancelledException) {
                        throw e
                    } catch (sniffErr: Throwable) {
                        throw RuntimeException(
                            "无法从该链接提取视频。\n• 引擎解析: ${ytErr?.message ?: "未命中"}\n• 网页嗅探: ${sniffErr.message}"
                        )
                    }
                }
            }

            cancelToken.raiseIfCancelled()
            onStage?.invoke(TaskStage.CONVERTING, cleanTitle)

            val outMp4 = File(workDir, "${cleanTitle}_converted.mp4")
            FfmpegConverter.convertToMp4(
                context = context,
                inputFile = rawFile!!,
                outputFile = outMp4,
                mode = convertMode,
                cancelToken = cancelToken,
                knownDuration = knownDuration,
                onProgress = onConvertProgress,
                onLog = onLog
            )

            cancelToken.raiseIfCancelled()
            val (contentUri, displayPath) = settingsStore.exportMp4ToPublicMovies(outMp4, cleanTitle)
            onLog?.invoke("✅ 完成并保存到相册目录: $displayPath")
            onStage?.invoke(TaskStage.COMPLETED, cleanTitle)
            return DownloadConvertResult(cleanTitle, contentUri, displayPath)
        } finally {
            runCatching { workDir.deleteRecursively() }
        }
    }
}
