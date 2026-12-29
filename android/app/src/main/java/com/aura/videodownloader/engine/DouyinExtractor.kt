package com.aura.videodownloader.engine

import android.content.Context
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.net.URI
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.math.min
import kotlin.math.roundToInt

data class DouyinVideoMeta(
    val awemeId: String,
    val title: String,
    val author: String,
    val videoUri: String,
    val width: Int = 0,
    val height: Int = 0,
    val durationSeconds: Double? = null,
    val fallbackUrls: List<String> = emptyList(),
    val shareReferer: String = "https://www.iesdouyin.com/"
)

object DouyinExtractor {

    const val DOUYIN_MOBILE_UA =
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) " +
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"

    private val AWEME_PATH_RE = Regex("""/(?:video|note|slides)/(\d{15,22})""")
    private val ROUTER_PREFIX_RE = Regex("""window\._ROUTER_DATA\s*=\s*""")

    private val client: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(25, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
            .build()
    }

    fun isDouyinUrl(url: String): Boolean {
        val host = runCatching { URI(url).host?.lowercase().orEmpty() }.getOrDefault("")
        return host.contains("douyin.com") || host.contains("iesdouyin.com")
    }

    private fun extractAwemeId(url: String): String? {
        val uri = runCatching { URI(url) }.getOrNull() ?: return null
        val path = uri.path.orEmpty()
        AWEME_PATH_RE.find(path)?.groupValues?.getOrNull(1)?.let { return it }
        val query = uri.rawQuery.orEmpty()
        if (query.isNotEmpty()) {
            for (part in query.split("&")) {
                val kv = part.split("=", limit = 2)
                if (kv.size == 2 && kv[0] in setOf("modal_id", "vid", "aweme_id", "item_ids")) {
                    val first = kv[1].substringBefore(',').trim()
                    if (first.length in 15..22 && first.all { it.isDigit() }) {
                        return first
                    }
                }
            }
        }
        return null
    }

    private fun extractRouterDataJson(html: String): JSONObject? {
        val m = ROUTER_PREFIX_RE.find(html) ?: return null
        val startIdx = html.indexOf('{', m.range.last + 1)
        if (startIdx < 0) return null
        // Brace-balanced JSON extraction
        var depth = 0
        var inStr = false
        var escaped = false
        for (i in startIdx until html.length) {
            val ch = html[i]
            if (inStr) {
                if (escaped) {
                    escaped = false
                } else if (ch == '\\') {
                    escaped = true
                } else if (ch == '"') {
                    inStr = false
                }
            } else {
                when (ch) {
                    '"' -> inStr = true
                    '{' -> depth++
                    '}' -> {
                        depth--
                        if (depth == 0) {
                            return runCatching { JSONObject(html.substring(startIdx, i + 1)) }.getOrNull()
                        }
                    }
                }
            }
        }
        return null
    }

    private fun findFirstAwemeItem(routerData: JSONObject): JSONObject? {
        val loader = routerData.optJSONObject("loaderData") ?: return null
        val keys = loader.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val v = loader.optJSONObject(k) ?: continue
            val vres = v.optJSONObject("videoInfoRes") ?: continue
            val list = vres.optJSONArray("item_list") ?: continue
            if (list.length() > 0) {
                list.optJSONObject(0)?.let { return it }
            }
        }
        return null
    }

    private fun fetchMobilePage(url: String): Pair<String, String> {
        val req = Request.Builder()
            .url(url)
            .header("User-Agent", DOUYIN_MOBILE_UA)
            .header("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
            .header("Accept-Language", "zh-CN,zh;q=0.9")
            .build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            val finalUrl = resp.request.url.toString()
            val body = resp.body?.string().orEmpty()
            return Pair(finalUrl, body)
        }
    }

    fun resolveVideo(url: String, cancelToken: CancelToken = CancelToken()): DouyinVideoMeta {
        cancelToken.raiseIfCancelled()
        var awemeId = extractAwemeId(url)
        var finalUrl = url
        var htmlText = ""

        if (awemeId != null) {
            val (u, h) = fetchMobilePage("https://www.iesdouyin.com/share/video/$awemeId/")
            finalUrl = u
            htmlText = h
        } else {
            val (u, h) = fetchMobilePage(url)
            finalUrl = u
            htmlText = h
            awemeId = extractAwemeId(finalUrl)
            if (!htmlText.contains("_ROUTER_DATA") && awemeId != null) {
                cancelToken.raiseIfCancelled()
                val (u2, h2) = fetchMobilePage("https://www.iesdouyin.com/share/video/$awemeId/")
                finalUrl = u2
                htmlText = h2
            }
        }

        val routerData = extractRouterDataJson(htmlText)
            ?: throw RuntimeException("未能从分享页提取到视频元数据 (_ROUTER_DATA)")
        val item = findFirstAwemeItem(routerData)
            ?: throw RuntimeException("该分享链接未返回有效视频条目（作品可能已删除或设为私密）")

        val resolvedId = item.optString("aweme_id").ifBlank { awemeId.orEmpty() }
        val video = item.optJSONObject("video") ?: JSONObject()
        val playAddr = video.optJSONObject("play_addr") ?: JSONObject()
        val videoUri = playAddr.optString("uri").trim()
        val urlListJson = playAddr.optJSONArray("url_list")
        val rawUrls = mutableListOf<String>()
        if (urlListJson != null) {
            for (i in 0 until urlListJson.length()) {
                val u = urlListJson.optString(i).trim()
                if (u.isNotEmpty()) rawUrls.add(u)
            }
        }

        val images = item.optJSONArray("images")
        if (images != null && images.length() > 0) {
            if (videoUri.isEmpty() || videoUri.startsWith("http") || rawUrls.any { it.lowercase().contains(".mp3") }) {
                throw RuntimeException("该链接为图文图集作品，不包含可下载的视频流")
            }
        }

        val cleanFallbacks = rawUrls.map { it.replace("/playwm/", "/play/") }
        if (videoUri.isEmpty() && cleanFallbacks.isEmpty()) {
            throw RuntimeException("未能在作品数据中找到可播放的视频源地址")
        }

        val desc = item.optString("desc").trim()
        val author = item.optJSONObject("author")?.optString("nickname").orEmpty().trim()
        val rawTitle = when {
            desc.isNotEmpty() -> desc
            author.isNotEmpty() && resolvedId.isNotEmpty() -> "${author}_$resolvedId"
            author.isNotEmpty() -> "${author}_视频"
            else -> "video_${resolvedId.ifEmpty { "clip" }}"
        }

        val durRaw = video.optDouble("duration", 0.0)
        val durSec = if (durRaw > 0.0) {
            if (durRaw > 300.0) durRaw / 1000.0 else durRaw
        } else null

        return DouyinVideoMeta(
            awemeId = resolvedId,
            title = FormatUtils.sanitizeFilename(rawTitle),
            author = author,
            videoUri = videoUri,
            width = video.optInt("width", 0),
            height = video.optInt("height", 0),
            durationSeconds = durSec,
            fallbackUrls = cleanFallbacks,
            shareReferer = finalUrl.ifBlank { "https://www.iesdouyin.com/" }
        )
    }

    fun buildPlayUrl(videoUri: String, ratio: String = "1080p"): String =
        "https://aweme.snssdk.com/aweme/v1/play/?video_id=$videoUri&ratio=$ratio&line=0"

    private data class ProbedTier(
        val ratioName: String,
        val defaultTitle: String,
        val shortSide: Int,
        val width: Int?,
        val height: Int?,
        val fpsInt: Int?,
        val totalBytes: Long?,
        val playUrl: String
    )

    private fun probeSingleRatio(
        context: Context,
        ratioName: String,
        hintHeight: Int,
        defaultTitle: String,
        playUrl: String
    ): ProbedTier? {
        return runCatching {
            val req = Request.Builder()
                .url(playUrl)
                .header("User-Agent", DOUYIN_MOBILE_UA)
                .header("Referer", "https://www.iesdouyin.com/")
                .header("Range", "bytes=0-327679")
                .build()
            client.newCall(req).execute().use { resp ->
                if (resp.code != 200 && resp.code != 206) return null
                var totalBytes: Long? = null
                val cr = resp.header("Content-Range").orEmpty()
                if (cr.contains("/")) {
                    totalBytes = cr.substringAfterLast('/').trim().toLongOrNull()
                }
                if (totalBytes == null) {
                    totalBytes = resp.header("Content-Length")?.toLongOrNull()
                }
                val stream = resp.body?.byteStream() ?: return null
                val buf = ByteArray(327680)
                var readTotal = 0
                while (readTotal < buf.size) {
                    val n = stream.read(buf, readTotal, buf.size - readTotal)
                    if (n <= 0) break
                    readTotal += n
                }
                if (readTotal < 1024) return null
                val sample = buf.copyOf(readTotal)
                val probe = FfmpegConverter.probeSampleBytes(context, sample, ".mp4")
                val w = probe?.width
                val h = probe?.height
                val fpsInt = probe?.fps?.takeIf { it > 0 }?.roundToInt()
                val shortSide = if (w != null && h != null) min(w, h) else hintHeight
                ProbedTier(ratioName, defaultTitle, shortSide, w, h, fpsInt, totalBytes, playUrl)
            }
        }.getOrNull()
    }

    fun probeQualities(
        context: Context,
        url: String,
        cancelToken: CancelToken = CancelToken()
    ): Pair<DouyinVideoMeta, List<VideoQualityOption>> {
        val meta = resolveVideo(url, cancelToken)
        cancelToken.raiseIfCancelled()

        if (meta.videoUri.isEmpty()) {
            val fb = meta.fallbackUrls.first()
            val shortSide = if (meta.width > 0 && meta.height > 0) min(meta.width, meta.height) else null
            val opt = VideoQualityOption(
                label = "无水印原画  (30帧 · MP4)",
                targetHeight = shortSide,
                targetFps = 30,
                specificStreamUrl = fb,
                probedSourceUrl = url
            )
            return Pair(meta, listOf(opt))
        }

        val specs = listOf(
            Triple("1080p", 1080, "1080P 无水印原画"),
            Triple("720p", 720, "720P 高清"),
            Triple("540p", 540, "540P 标清")
        )

        val pool = Executors.newFixedThreadPool(3)
        val rows = try {
            val futures = specs.map { (r, h, title) ->
                pool.submit(Callable {
                    probeSingleRatio(context, r, h, title, buildPlayUrl(meta.videoUri, r))
                })
            }
            futures.mapNotNull {
                cancelToken.raiseIfCancelled()
                runCatching { it.get(12, TimeUnit.SECONDS) }.getOrNull()
            }
        } finally {
            pool.shutdownNow()
        }

        val options = mutableListOf<VideoQualityOption>()
        val seenSigs = HashSet<String>()

        for (row in rows) {
            val sig = if (row.totalBytes != null) "${row.totalBytes}_${row.width}_${row.height}"
            else "${row.width}_${row.height}_${row.ratioName}"
            if (!seenSigs.add(sig)) continue

            val title = when {
                row.shortSide >= 1000 -> if ((row.fpsInt ?: 0) >= 50) "1080P 60帧 无水印" else "1080P 无水印原画"
                row.shortSide >= 700 -> if ((row.fpsInt ?: 0) >= 50) "720P 60帧 高清" else "720P 高清"
                row.shortSide > 0 -> if (row.shortSide == 540 || row.shortSide == 576) "540P 标清" else "${row.shortSide}P 标清"
                else -> row.defaultTitle
            }

            val parts = mutableListOf<String>()
            parts.add("${row.fpsInt ?: 30}帧")
            if (row.width != null && row.height != null) parts.add("${row.width}×${row.height}")
            if (row.totalBytes != null && row.totalBytes > 0) parts.add(FormatUtils.formatBytes(row.totalBytes))

            options.add(
                VideoQualityOption(
                    label = "$title  (${parts.joinToString(" · ")})",
                    targetHeight = row.shortSide.takeIf { it > 0 },
                    targetFps = row.fpsInt ?: 30,
                    specificStreamUrl = row.playUrl,
                    probedSourceUrl = url
                )
            )
        }

        if (options.isEmpty()) {
            val bestUrl = buildPlayUrl(meta.videoUri, "1080p")
            val shortSide = if (meta.width > 0 && meta.height > 0) min(meta.width, meta.height) else 1080
            val resPart = if (meta.width > 0 && meta.height > 0) " · ${meta.width}×${meta.height}" else ""
            options.add(
                VideoQualityOption(
                    label = "${shortSide}P 无水印原画  (30帧$resPart)",
                    targetHeight = shortSide,
                    targetFps = 30,
                    specificStreamUrl = bestUrl,
                    probedSourceUrl = url
                )
            )
        }

        return Pair(meta, options)
    }

    fun downloadStream(
        url: String,
        destDir: File,
        quality: VideoQualityOption,
        cancelToken: CancelToken,
        onStage: ((TaskStage, String) -> Unit)? = null,
        onProgress: ((DownloadProgress) -> Unit)? = null,
        onLog: ((String) -> Unit)? = null
    ): Triple<File, String, Double?> {
        val meta = resolveVideo(url, cancelToken)
        onStage?.invoke(TaskStage.DOWNLOADING, meta.title)

        val candidates = mutableListOf<String>()
        if (!quality.specificStreamUrl.isNullOrBlank() && quality.probedSourceUrl == url) {
            candidates.add(quality.specificStreamUrl)
        } else if (meta.videoUri.isNotEmpty()) {
            val th = quality.targetHeight
            val ratios = when {
                th != null && th < 650 -> listOf("540p", "720p", "1080p")
                th != null && th < 950 -> listOf("720p", "1080p", "540p")
                else -> listOf("1080p", "720p", "540p")
            }
            ratios.forEach { candidates.add(buildPlayUrl(meta.videoUri, it)) }
        }
        meta.fallbackUrls.forEach { if (it !in candidates) candidates.add(it) }

        val authorTag = if (meta.author.isNotEmpty()) " (@${meta.author})" else ""
        onLog?.invoke("[短视频引擎] 已解析无水印视频《${meta.title}》$authorTag")

        var lastErr: Throwable? = null
        for (streamUrl in candidates) {
            cancelToken.raiseIfCancelled()
            try {
                val rawFile = WebSniffer.downloadDirectStream(
                    url = streamUrl,
                    destDir = destDir,
                    referer = meta.shareReferer,
                    cancelToken = cancelToken,
                    userAgent = DOUYIN_MOBILE_UA,
                    onProgress = onProgress,
                    onLog = onLog
                )
                return Triple(rawFile, meta.title, meta.durationSeconds)
            } catch (e: DownloadCancelledException) {
                throw e
            } catch (t: Throwable) {
                lastErr = t
            }
        }
        throw RuntimeException("无水印视频流下载失败: ${lastErr?.message}")
    }
}
