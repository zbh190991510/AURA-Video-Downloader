package com.aura.videodownloader.engine

import android.content.Context
import android.util.Base64
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import org.jsoup.Jsoup
import java.io.File
import java.io.FileOutputStream
import java.math.BigInteger
import java.net.URI
import java.net.URL
import java.net.URLDecoder
import java.util.Locale
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import javax.crypto.Cipher
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.math.roundToInt

data class SniffResult(
    val title: String,
    val mediaUrl: String,
    val mediaKind: String, // "m3u8" or "direct"
    val referer: String,
    val candidates: List<String> = emptyList()
)

private data class HlsSegment(
    val index: Int,
    val url: String,
    val duration: Double,
    val keyUrl: String? = null,
    val iv: ByteArray? = null,
    val sequenceNumber: Long = 0L,
    val byteRange: Pair<Long, Long>? = null
)

object WebSniffer {

    const val DEFAULT_USER_AGENT =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

    val DIRECT_VIDEO_EXTS = listOf(".mp4", ".flv", ".webm", ".mkv", ".mov", ".m4v", ".avi", ".ts", ".mpg", ".mpeg")
    val STATIC_NON_VIDEO_EXTS = listOf(
        ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".jfif", ".gif", ".svg",
        ".webp", ".avif", ".bmp", ".ico", ".woff", ".woff2", ".ttf", ".eot",
        ".vtt", ".srt", ".ass", ".map"
    )

    private val JS_UNICODE_RE = Regex("""\\u([0-9a-fA-F]{4})""")
    private val JS_HEX_RE = Regex("""\\x([0-9a-fA-F]{2})""")
    private val UNSAFE_URL_DELIMS = setOf('"', '\'', '`', '<', '>', '\\', ' ')
    private val PLAYER_OBJ_RE = Regex("""player_(?:aaaa|data)\s*=\s*(\{.*?\})\s*[;<]""", setOf(RegexOption.DOT_MATCHES_ALL))
    private val VAR_URL_RE = Regex(
        """(?:hlsUrl|m3u8Url|m3u8_url|videoUrl|video_url|playUrl|play_url|streamUrl)\s*[:=]\s*["']([^"']+)["']""",
        RegexOption.IGNORE_CASE
    )
    private val ABS_MEDIA_RE = Regex(
        """https?://[^\s"'<>\\`]+?\.(?:m3u8|mp4|flv|webm|mkv|mov|m4v)(?:\?[^\s"'<>\\`;)\]}]*)?""",
        RegexOption.IGNORE_CASE
    )
    private val REL_MEDIA_RE = Regex(
        """["'](/[^"'<>\\\s]+?\.(?:m3u8|mp4|flv|webm|mkv|mov|m4v)(?:\?[^"'<>\\\s;)\]}]*)?)["']""",
        RegexOption.IGNORE_CASE
    )
    private val M3U8_ATTR_RE = Regex("""([A-Z0-9-]+)=(?:"([^"]*)"|([^,]*))""")

    val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
            .build()
    }

    fun originReferer(url: String): String {
        val uri = runCatching { URI(url) }.getOrNull() ?: return url
        val scheme = uri.scheme
        val host = uri.host
        return if (!scheme.isNullOrBlank() && !host.isNullOrBlank()) {
            val portPart = if (uri.port != -1 && uri.port != 80 && uri.port != 443) ":${uri.port}" else ""
            "$scheme://$host$portPart/"
        } else url
    }

    fun resolveUrl(baseUrl: String, relativeOrAbs: String): String {
        return runCatching { URL(URL(baseUrl), relativeOrAbs).toString() }.getOrDefault(relativeOrAbs)
    }

    fun urlPathLower(url: String): String =
        runCatching { URI(url).path?.lowercase(Locale.US).orEmpty() }.getOrDefault("")

    fun looksLikeM3u8(url: String): Boolean {
        val path = urlPathLower(url)
        val query = runCatching { URI(url).rawQuery?.lowercase(Locale.US).orEmpty() }.getOrDefault("")
        return path.endsWith(".m3u8") || path.contains(".m3u8") || query.contains("m3u8")
    }

    fun looksLikeDirectVideo(url: String): Boolean {
        val path = urlPathLower(url)
        return DIRECT_VIDEO_EXTS.any { path.endsWith(it) }
    }

    private fun unescapeJsAndHtml(text: String): String {
        if (text.isEmpty()) return ""
        var s = text.replace("\\/", "/")
        s = JS_UNICODE_RE.replace(s) { m ->
            val code = m.groupValues[1].toInt(16)
            if (code in 0x21..0x7E && code.toChar() !in UNSAFE_URL_DELIMS) code.toChar().toString() else m.value
        }
        s = JS_HEX_RE.replace(s) { m ->
            val code = m.groupValues[1].toInt(16)
            if (code in 0x21..0x7E && code.toChar() !in UNSAFE_URL_DELIMS) code.toChar().toString() else m.value
        }
        return s.replace("&amp;", "&").replace("&#38;", "&")
    }

    private fun tryDecodeObfuscatedUrl(rawVal: String?, baseUrl: String): String? {
        var v = (rawVal ?: "").trim().trim('"', '\'')
        if (v.isEmpty()) return null
        v = unescapeJsAndHtml(v)

        if (v.contains("%3A%2F%2F", ignoreCase = true) || v.contains("%2F", ignoreCase = true)) {
            runCatching { URLDecoder.decode(v, "UTF-8") }.getOrNull()?.let { dec ->
                if (dec.startsWith("http://") || dec.startsWith("https://") || dec.startsWith("/")) {
                    v = dec
                }
            }
        }

        if (!v.startsWith("http://") && !v.startsWith("https://") && !v.startsWith("//") && !v.startsWith("/") &&
            v.length >= 16 && v.all { it.isLetterOrDigit() || it in "+/=%_-" }
        ) {
            runCatching {
                val clean = URLDecoder.decode(v, "UTF-8")
                val decodedBytes = Base64.decode(clean, Base64.DEFAULT)
                val dec = URLDecoder.decode(String(decodedBytes, Charsets.UTF_8), "UTF-8").trim()
                if (dec.startsWith("http://") || dec.startsWith("https://") || dec.startsWith("//") || dec.startsWith("/")) {
                    v = dec
                }
            }
        }

        if (v.startsWith("//")) {
            val scheme = runCatching { URI(baseUrl).scheme }.getOrNull().orEmpty().ifEmpty { "https" }
            return "$scheme:$v"
        }
        if (v.startsWith("http://") || v.startsWith("https://")) return v
        if (v.startsWith("/") && (looksLikeM3u8(v) || looksLikeDirectVideo(v))) {
            return resolveUrl(baseUrl, v)
        }
        return null
    }

    private fun guessTitleFromUrl(url: String): String {
        val path = runCatching { URLDecoder.decode(URI(url).path.orEmpty(), "UTF-8") }.getOrDefault("")
        val base = path.trimEnd('/').substringAfterLast('/')
        val stem = base.substringBeforeLast('.', base)
        if (stem.isNotBlank() && stem.lowercase(Locale.US) !in setOf("index", "playlist", "master", "video", "play")) {
            return stem
        }
        val host = runCatching { URI(url).host }.getOrNull().orEmpty().ifEmpty { "video" }
        return "${host}_${System.currentTimeMillis() / 1000}"
    }

    fun extractMediaCandidatesFromHtml(htmlText: String, pageUrl: String): Triple<String, List<String>, List<String>> {
        val doc = Jsoup.parse(htmlText, pageUrl)
        val rawTitle = doc.selectFirst("meta[property=og:title]")?.attr("content")?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: doc.selectFirst("meta[name=twitter:title]")?.attr("content")?.trim()?.takeIf { it.isNotEmpty() }
            ?: doc.title().trim().split(Regex("""\s*[-_|–—]\s*""")).firstOrNull()?.trim()?.takeIf { it.isNotEmpty() }
            ?: doc.selectFirst("h1")?.text()?.trim()?.takeIf { it.isNotEmpty() }
            ?: guessTitleFromUrl(pageUrl)

        val candidates = mutableListOf<String>()
        val seen = HashSet<String>()

        fun addCandidate(raw: String?) {
            if (raw.isNullOrBlank()) return
            val resolved = tryDecodeObfuscatedUrl(raw, pageUrl) ?: run {
                if (raw.startsWith("http://") || raw.startsWith("https://") || raw.startsWith("//") || raw.startsWith("/")) {
                    resolveUrl(pageUrl, raw)
                } else return
            }
            val lower = resolved.lowercase(Locale.US)
            val pathLower = urlPathLower(resolved)
            if (STATIC_NON_VIDEO_EXTS.any { pathLower.endsWith(it) }) return
            if (pathLower.endsWith(".ts") && !lower.contains("m3u8") && !lower.contains("seg") && !lower.contains("hls")) return
            if (seen.add(resolved)) candidates.add(resolved)
        }

        doc.select("video, source, embed").forEach { tag ->
            for (attr in listOf("src", "data-src", "data-url", "data-video")) {
                val v = tag.attr(attr).trim()
                if (v.isNotEmpty() && !v.startsWith("blob:")) addCandidate(v)
            }
        }

        for (prop in listOf("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream")) {
            doc.select("meta[property=$prop], meta[name=$prop]").forEach { m ->
                val c = m.attr("content")
                if (looksLikeM3u8(c) || looksLikeDirectVideo(c)) addCandidate(c)
            }
        }

        val unescaped = unescapeJsAndHtml(htmlText)
        PLAYER_OBJ_RE.findAll(unescaped).forEach { m ->
            val blob = m.groupValues[1]
            runCatching {
                val obj = JSONObject(blob)
                for (k in listOf("url", "url_next", "play_url")) {
                    val u = obj.optString(k)
                    val dec = tryDecodeObfuscatedUrl(u, pageUrl)
                    if (dec != null && (looksLikeM3u8(dec) || looksLikeDirectVideo(dec))) addCandidate(dec)
                }
            }
        }

        VAR_URL_RE.findAll(unescaped).forEach { m ->
            val dec = tryDecodeObfuscatedUrl(m.groupValues[1], pageUrl)
            if (dec != null && (looksLikeM3u8(dec) || looksLikeDirectVideo(dec))) addCandidate(dec)
        }

        ABS_MEDIA_RE.findAll(unescaped).forEach { addCandidate(it.value) }
        REL_MEDIA_RE.findAll(unescaped).forEach { addCandidate(it.groupValues[1]) }

        val ranked = candidates.sortedWith(compareBy(
            { u ->
                val lu = u.lowercase(Locale.US)
                if (lu.contains("ad_") || lu.contains("/ads/") || lu.contains("preview")) 1 else 0
            },
            { u ->
                when {
                    looksLikeM3u8(u) -> 0
                    u.lowercase(Locale.US).contains(".mp4") -> 1
                    else -> 2
                }
            }
        ))

        val iframes = doc.select("iframe").mapNotNull { iframe ->
            val src = iframe.attr("src").ifBlank { iframe.attr("data-src") }.trim()
            if (src.isEmpty() || src.startsWith("javascript:") || src.startsWith("about:")) null
            else resolveUrl(pageUrl, src)
        }

        return Triple(rawTitle, ranked, iframes)
    }

    fun sniffVideoSource(
        url: String,
        cancelToken: CancelToken,
        onLog: ((String) -> Unit)? = null
    ): SniffResult {
        cancelToken.raiseIfCancelled()
        onLog?.invoke("[爬虫嗅探] 正在请求并分析地址: $url")

        val req = Request.Builder()
            .url(url)
            .header("User-Agent", DEFAULT_USER_AGENT)
            .header("Referer", originReferer(url))
            .header("Accept", "*/*")
            .header("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8")
            .build()

        httpClient.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            val finalUrl = resp.request.url.toString()
            val ct = resp.header("Content-Type").orEmpty().lowercase(Locale.US)
            val stream = resp.body?.byteStream() ?: throw RuntimeException("响应体为空")

            val firstBuf = ByteArray(4096)
            val firstRead = stream.read(firstBuf).coerceAtLeast(0)
            val firstSlice = firstBuf.copyOf(firstRead)
            val firstHeadText = String(firstSlice, Charsets.UTF_8).trimStart()

            if (firstHeadText.startsWith("#EXTM3U") || ct.contains("mpegurl") || (looksLikeM3u8(finalUrl) && !ct.contains("text/html"))) {
                val title = guessTitleFromUrl(finalUrl)
                onLog?.invoke("[爬虫嗅探] 识别为 HLS (m3u8) 视频流")
                return SniffResult(title, finalUrl, "m3u8", originReferer(finalUrl), listOf(finalUrl))
            }

            if (ct.startsWith("video/") || (!ct.contains("text/html") && !ct.contains("application/json") && looksLikeDirectVideo(finalUrl))) {
                val title = guessTitleFromUrl(finalUrl)
                onLog?.invoke("[爬虫嗅探] 识别为直链视频流")
                return SniffResult(title, finalUrl, "direct", originReferer(finalUrl), listOf(finalUrl))
            }

            // Read HTML up to 3 MB
            val out = java.io.ByteArrayOutputStream()
            out.write(firstSlice)
            val tmp = ByteArray(8192)
            var total = firstSlice.size
            while (total < 3 * 1024 * 1024) {
                cancelToken.raiseIfCancelled()
                val n = stream.read(tmp)
                if (n <= 0) break
                out.write(tmp, 0, n)
                total += n
            }

            val htmlText = out.toString("UTF-8")
            val (title, initialCandidates, iframes) = extractMediaCandidatesFromHtml(htmlText, finalUrl)
            val candidates = initialCandidates.toMutableList()

            if (candidates.isEmpty() && iframes.isNotEmpty()) {
                for (iframeUrl in iframes.take(3)) {
                    cancelToken.raiseIfCancelled()
                    onLog?.invoke("[爬虫嗅探] 正在深入解析内嵌播放器 iframe")
                    runCatching {
                        val subReq = Request.Builder()
                            .url(iframeUrl)
                            .header("User-Agent", DEFAULT_USER_AGENT)
                            .header("Referer", finalUrl)
                            .build()
                        httpClient.newCall(subReq).execute().use { subResp ->
                            if (!subResp.isSuccessful) return@use
                            val subCt = subResp.header("Content-Type").orEmpty().lowercase(Locale.US)
                            val subUrl = subResp.request.url.toString()
                            if (subCt.contains("mpegurl") || subCt.startsWith("video/")) {
                                candidates.add(subUrl)
                                return@use
                            }
                            val subHtml = subResp.body?.string().orEmpty()
                            if (subHtml.trimStart().startsWith("#EXTM3U")) {
                                candidates.add(subUrl)
                                return@use
                            }
                            val (_, subCands, _) = extractMediaCandidatesFromHtml(subHtml, subUrl)
                            candidates.addAll(subCands)
                        }
                    }
                    if (candidates.isNotEmpty()) break
                }
            }

            if (candidates.isEmpty()) {
                throw RuntimeException("未能在该网页中嗅探到可下载的视频直链或 m3u8 流（可能受登录权限或动态加密保护）")
            }

            val chosen = candidates.first()
            val kind = if (looksLikeM3u8(chosen)) "m3u8" else "direct"
            onLog?.invoke("[爬虫嗅探] 提取视频《$title》，发现 ${candidates.size} 个候选源，选用 ($kind)")
            return SniffResult(title, chosen, kind, finalUrl, candidates)
        }
    }

    fun downloadDirectStream(
        url: String,
        destDir: File,
        referer: String,
        cancelToken: CancelToken,
        userAgent: String = DEFAULT_USER_AGENT,
        onProgress: ((DownloadProgress) -> Unit)? = null,
        onLog: ((String) -> Unit)? = null
    ): File {
        destDir.mkdirs()
        val ext = urlPathLower(url).let { p ->
            DIRECT_VIDEO_EXTS.firstOrNull { p.endsWith(it) } ?: ".mp4"
        }
        val outFile = File(destDir, "raw_direct$ext")

        var downloaded = 0L
        var totalBytes: Long? = null
        val startNs = System.nanoTime()
        var lastEmit = 0L

        var attempt = 0
        val maxRetries = 3
        while (attempt <= maxRetries) {
            cancelToken.raiseIfCancelled()
            val reqBuilder = Request.Builder()
                .url(url)
                .header("User-Agent", userAgent)
                .header("Referer", referer)
                .header("Accept", "*/*")
            if (downloaded > 0L) {
                reqBuilder.header("Range", "bytes=$downloaded-")
            }

            try {
                httpClient.newCall(reqBuilder.build()).execute().use { resp ->
                    if (downloaded > 0L && resp.code == 200) {
                        downloaded = 0L
                    }
                    if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")

                    if (totalBytes == null) {
                        val cl = resp.header("Content-Length")?.toLongOrNull()
                        if (cl != null && cl > 0) totalBytes = cl + downloaded
                    }

                    val bodyStream = resp.body?.byteStream() ?: throw RuntimeException("空视频流")
                    FileOutputStream(outFile, downloaded > 0L).use { fos ->
                        val buf = ByteArray(65536)
                        while (true) {
                            cancelToken.raiseIfCancelled()
                            val n = bodyStream.read(buf)
                            if (n <= 0) break
                            fos.write(buf, 0, n)
                            downloaded += n

                            val now = System.currentTimeMillis()
                            if (onProgress != null && now - lastEmit >= 100L) {
                                val elapsedSec = ((System.nanoTime() - startNs) / 1e9).coerceAtLeast(0.001)
                                val speed = downloaded / elapsedSec
                                val tb = totalBytes
                                val pct = if (tb != null && tb > 0) ((downloaded * 100.0) / tb).coerceAtMost(99.9).toFloat() else 0f
                                val eta = if (tb != null && speed > 0) ((tb - downloaded).coerceAtLeast(0L) / speed).toInt() else null
                                onProgress.invoke(DownloadProgress(pct, downloaded, tb, speed, eta, "直链视频流"))
                                lastEmit = now
                            }
                        }
                    }
                }
                break
            } catch (e: DownloadCancelledException) {
                throw e
            } catch (t: Throwable) {
                attempt++
                if (attempt > maxRetries) throw RuntimeException("直链视频下载失败: ${t.message}", t)
                onLog?.invoke("[下载重试] 网络波动，第 $attempt/$maxRetries 次续传重试")
                Thread.sleep(1000L * attempt)
            }
        }

        val elapsedSec = ((System.nanoTime() - startNs) / 1e9).coerceAtLeast(0.001)
        onProgress?.invoke(DownloadProgress(100f, downloaded, totalBytes ?: downloaded, downloaded / elapsedSec, 0, "直链下载完成"))
        return outFile
    }

    private fun parseM3u8Attributes(attrLine: String): Map<String, String> {
        val map = mutableMapOf<String, String>()
        M3U8_ATTR_RE.findAll(attrLine).forEach { m ->
            val k = m.groupValues[1]
            val v = m.groupValues[2].ifEmpty { m.groupValues[3] }.trim()
            map[k] = v
        }
        return map
    }

    /** Strip disguised PNG/JPEG/GIF header bytes prepended before MPEG-TS sync byte 0x47. */
    private fun stripDisguisedTsHeader(data: ByteArray): ByteArray {
        if (data.size < 376 || data[0] == 0x47.toByte()) return data
        val limit = minOf(data.size - 189, 2048)
        for (i in 1 until limit) {
            if (data[i] == 0x47.toByte() && data[i + 188] == 0x47.toByte()) {
                return data.copyOfRange(i, data.size)
            }
        }
        return data
    }

    private fun decryptAes128Cbc(raw: ByteArray, key: ByteArray, iv: ByteArray): ByteArray {
        if (raw.size < 16 || key.size != 16) return raw
        return runCatching {
            val cipher = Cipher.getInstance("AES/CBC/PKCS5Padding")
            cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
            cipher.doFinal(raw)
        }.getOrElse {
            val trimmed = (raw.size / 16) * 16
            val cipher = Cipher.getInstance("AES/CBC/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
            cipher.doFinal(raw, 0, trimmed)
        }
    }

    private fun seqToIv(seq: Long): ByteArray {
        val bytes = ByteArray(16)
        val b = BigInteger.valueOf(seq).toByteArray()
        val copyLen = minOf(b.size, 16)
        System.arraycopy(b, b.size - copyLen, bytes, 16 - copyLen, copyLen)
        return bytes
    }

    private fun hexToIv(hexRaw: String): ByteArray? {
        val hex = hexRaw.removePrefix("0x").removePrefix("0X").padStart(32, '0').takeLast(32)
        return runCatching {
            ByteArray(16) { i -> hex.substring(i * 2, i * 2 + 2).toInt(16).toByte() }
        }.getOrNull()
    }

    fun probeDirectStreamQuality(context: Context, streamUrl: String, referer: String, sourcePageUrl: String): VideoQualityOption {
        val extTag = urlPathLower(streamUrl).substringAfterLast('.', "mp4").uppercase(Locale.US)
        var probe: MediaProbeInfo? = null
        runCatching {
            val req = Request.Builder()
                .url(streamUrl)
                .header("User-Agent", DEFAULT_USER_AGENT)
                .header("Referer", referer)
                .header("Range", "bytes=0-327679")
                .build()
            httpClient.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val bytes = resp.body?.bytes()?.takeIf { it.size >= 1024 }
                    if (bytes != null) {
                        probe = FfmpegConverter.probeSampleBytes(context, bytes, ".${extTag.lowercase(Locale.US)}")
                    }
                }
            }
        }
        val fpsTag = probe?.fps?.takeIf { it > 0 }?.let { "${it.roundToInt()}帧" } ?: "帧率未知"
        val label = if (probe?.height != null) {
            val resPart = if (probe?.width != null) "${probe?.width}×${probe?.height} · " else ""
            "${probe?.height}P 原画  ($resPart$fpsTag · $extTag)"
        } else {
            "源站原画直出  ($fpsTag · $extTag)"
        }
        return VideoQualityOption(
            label = label,
            targetHeight = probe?.height,
            targetFps = probe?.fps?.roundToInt(),
            specificStreamUrl = streamUrl,
            probedSourceUrl = sourcePageUrl
        )
    }

    fun probeM3u8Variants(m3u8Url: String, referer: String, sourcePageUrl: String): List<VideoQualityOption> {
        val req = Request.Builder()
            .url(m3u8Url)
            .header("User-Agent", DEFAULT_USER_AGENT)
            .header("Referer", referer)
            .build()
        val (baseUrl, text) = httpClient.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            Pair(resp.request.url.toString(), resp.body?.string().orEmpty())
        }
        val lines = text.lineSequence().map { it.trim() }.filter { it.isNotEmpty() }.toList()
        data class Variant(val h: Int, val bw: Long, val fps: Double?, val res: String, val url: String)
        val variants = mutableListOf<Variant>()

        var i = 0
        while (i < lines.size) {
            val ln = lines[i]
            if (ln.startsWith("#EXT-X-STREAM-INF:")) {
                val attrs = parseM3u8Attributes(ln.substringAfter(':'))
                val bw = attrs["BANDWIDTH"]?.toLongOrNull() ?: 0L
                val res = attrs["RESOLUTION"].orEmpty()
                val fps = attrs["FRAME-RATE"]?.toDoubleOrNull()
                val h = res.lowercase(Locale.US).substringAfter('x', "").toIntOrNull() ?: 0
                var j = i + 1
                while (j < lines.size && lines[j].startsWith("#")) j++
                if (j < lines.size) {
                    variants.add(Variant(h, bw, fps, res, resolveUrl(baseUrl, lines[j])))
                }
                i = j + 1
            } else {
                i++
            }
        }

        if (variants.isEmpty()) {
            return listOf(
                VideoQualityOption(
                    label = "源站原画直出  (HLS 流)",
                    specificStreamUrl = baseUrl,
                    probedSourceUrl = sourcePageUrl
                )
            )
        }

        return variants
            .sortedWith(compareByDescending<Variant> { it.h }.thenByDescending { it.fps ?: 0.0 }.thenByDescending { it.bw })
            .map { v ->
                val title = if (v.h > 0) "${v.h}P" else "HLS 档位"
                val parts = mutableListOf<String>()
                if (v.res.isNotEmpty()) parts.add(v.res)
                if (v.fps != null && v.fps > 0) parts.add("${v.fps.roundToInt()}帧")
                if (v.bw > 0) parts.add("${v.bw / 1000} kbps")
                VideoQualityOption(
                    label = "$title  (${parts.joinToString(" · ")})",
                    targetHeight = v.h.takeIf { it > 0 },
                    targetFps = v.fps?.roundToInt(),
                    specificStreamUrl = v.url,
                    probedSourceUrl = sourcePageUrl
                )
            }
    }

    /** Download multi-threaded HLS (.m3u8) playlist with AES-128 decryption and merge into one local raw TS/MP4 file. */
    fun downloadM3u8Stream(
        m3u8Url: String,
        destDir: File,
        referer: String,
        targetHeight: Int?,
        cancelToken: CancelToken,
        onProgress: ((DownloadProgress) -> Unit)? = null,
        onLog: ((String) -> Unit)? = null
    ): Pair<File, Double?> {
        cancelToken.raiseIfCancelled()
        destDir.mkdirs()

        fun fetchPlaylist(u: String): Pair<String, String> {
            val r = Request.Builder()
                .url(u)
                .header("User-Agent", DEFAULT_USER_AGENT)
                .header("Referer", referer)
                .build()
            return httpClient.newCall(r).execute().use { resp ->
                if (!resp.isSuccessful) throw RuntimeException("m3u8 请求失败: HTTP ${resp.code}")
                Pair(resp.request.url.toString(), resp.body?.string().orEmpty())
            }
        }

        var (baseUrl, text) = fetchPlaylist(m3u8Url)
        var lines = text.lineSequence().map { it.trim() }.filter { it.isNotEmpty() }.toList()

        // Resolve master playlist to best matching media playlist
        if (lines.any { it.startsWith("#EXT-X-STREAM-INF:") }) {
            data class VarEntry(val h: Int, val bw: Long, val url: String)
            val vars = mutableListOf<VarEntry>()
            var i = 0
            while (i < lines.size) {
                val ln = lines[i]
                if (ln.startsWith("#EXT-X-STREAM-INF:")) {
                    val attrs = parseM3u8Attributes(ln.substringAfter(':'))
                    val bw = attrs["BANDWIDTH"]?.toLongOrNull() ?: 0L
                    val h = attrs["RESOLUTION"].orEmpty().lowercase(Locale.US).substringAfter('x', "").toIntOrNull() ?: 0
                    var j = i + 1
                    while (j < lines.size && lines[j].startsWith("#")) j++
                    if (j < lines.size) vars.add(VarEntry(h, bw, resolveUrl(baseUrl, lines[j])))
                    i = j + 1
                } else i++
            }
            if (vars.isNotEmpty()) {
                val chosen = if (targetHeight != null) {
                    vars.filter { it.h in 1..targetHeight }.maxWithOrNull(compareBy<VarEntry> { it.h }.thenBy { it.bw })
                        ?: vars.minByOrNull { kotlin.math.abs(it.h - targetHeight) }
                        ?: vars.maxBy { it.bw }
                } else {
                    vars.maxWith(compareBy<VarEntry> { it.h }.thenBy { it.bw })
                }
                onLog?.invoke("[HLS 解析] 已选择清晰度档位 (${if (chosen.h > 0) "${chosen.h}P" else "最高码率"})")
                val sub = fetchPlaylist(chosen.url)
                baseUrl = sub.first
                text = sub.second
                lines = text.lineSequence().map { it.trim() }.filter { it.isNotEmpty() }.toList()
            }
        }

        // Parse segments, EXT-X-MAP (fMP4 init), EXT-X-KEY (AES-128), EXT-X-BYTERANGE
        var initMapUrl: String? = null
        var currentKeyUrl: String? = null
        var currentIv: ByteArray? = null
        var mediaSeq = 0L
        var pendingDur = 0.0
        var pendingByteRange: Pair<Long, Long>? = null
        var lastByteRangeEnd = 0L
        val segments = mutableListOf<HlsSegment>()

        for (ln in lines) {
            when {
                ln.startsWith("#EXT-X-MEDIA-SEQUENCE:") -> {
                    mediaSeq = ln.substringAfter(':').trim().toLongOrNull() ?: 0L
                }
                ln.startsWith("#EXT-X-MAP:") -> {
                    val attrs = parseM3u8Attributes(ln.substringAfter(':'))
                    attrs["URI"]?.let { initMapUrl = resolveUrl(baseUrl, it) }
                }
                ln.startsWith("#EXT-X-KEY:") -> {
                    val attrs = parseM3u8Attributes(ln.substringAfter(':'))
                    val method = attrs["METHOD"].orEmpty().uppercase(Locale.US)
                    if (method == "NONE") {
                        currentKeyUrl = null
                        currentIv = null
                    } else if (method == "AES-128" && !attrs["URI"].isNullOrBlank()) {
                        currentKeyUrl = resolveUrl(baseUrl, attrs["URI"]!!)
                        currentIv = attrs["IV"]?.let { hexToIv(it) }
                    }
                }
                ln.startsWith("#EXTINF:") -> {
                    pendingDur = ln.substringAfter(':').substringBefore(',').trim().toDoubleOrNull() ?: 0.0
                }
                ln.startsWith("#EXT-X-BYTERANGE:") -> {
                    val spec = ln.substringAfter(':').trim()
                    val len = spec.substringBefore('@').toLongOrNull()
                    val offset = if (spec.contains('@')) spec.substringAfter('@').toLongOrNull() else lastByteRangeEnd
                    if (len != null && offset != null) {
                        pendingByteRange = Pair(offset, offset + len - 1L)
                        lastByteRangeEnd = offset + len
                    }
                }
                !ln.startsWith("#") -> {
                    val idx = segments.size
                    segments.add(
                        HlsSegment(
                            index = idx,
                            url = resolveUrl(baseUrl, ln),
                            duration = pendingDur,
                            keyUrl = currentKeyUrl,
                            iv = currentIv,
                            sequenceNumber = mediaSeq + idx,
                            byteRange = pendingByteRange
                        )
                    )
                    pendingDur = 0.0
                    pendingByteRange = null
                }
            }
        }

        if (segments.isEmpty()) throw RuntimeException("m3u8 播放列表中未找到任何视频分片")

        val totalDuration = segments.sumOf { it.duration }.takeIf { it > 0.0 }
        onLog?.invoke("[HLS 下载] 共解析到 ${segments.size} 个分片，正在 8 线程高速拉取...")

        val keyCache = ConcurrentHashMap<String, ByteArray>()
        fun getKey(kUrl: String): ByteArray {
            return keyCache.computeIfAbsent(kUrl) { u ->
                val kr = Request.Builder().url(u).header("User-Agent", DEFAULT_USER_AGENT).header("Referer", referer).build()
                httpClient.newCall(kr).execute().use { resp ->
                    if (!resp.isSuccessful) throw RuntimeException("AES 密钥获取失败: HTTP ${resp.code}")
                    resp.body?.bytes() ?: throw RuntimeException("AES 密钥为空")
                }
            }
        }

        val segDir = File(destDir, "hls_segs").apply { mkdirs() }
        val completedCount = AtomicInteger(0)
        val totalBytesDown = AtomicLong(0L)
        val startNs = System.nanoTime()
        val lastEmitLock = Any()
        var lastEmit = 0L

        val pool = Executors.newFixedThreadPool(8)
        try {
            val futures = segments.map { seg ->
                pool.submit(Callable {
                    cancelToken.raiseIfCancelled()
                    var attempt = 0
                    var bytes: ByteArray? = null
                    while (attempt <= 3) {
                        cancelToken.raiseIfCancelled()
                        try {
                            val rb = Request.Builder()
                                .url(seg.url)
                                .header("User-Agent", DEFAULT_USER_AGENT)
                                .header("Referer", referer)
                            seg.byteRange?.let { (s, e) -> rb.header("Range", "bytes=$s-$e") }
                            httpClient.newCall(rb.build()).execute().use { r ->
                                if (!r.isSuccessful) throw RuntimeException("HTTP ${r.code}")
                                bytes = r.body?.bytes() ?: ByteArray(0)
                            }
                            break
                        } catch (e: DownloadCancelledException) {
                            throw e
                        } catch (t: Throwable) {
                            attempt++
                            if (attempt > 3) throw RuntimeException("分片 #${seg.index} 下载失败: ${t.message}", t)
                            Thread.sleep(600L * attempt)
                        }
                    }

                    var payload = bytes ?: ByteArray(0)
                    if (seg.keyUrl != null) {
                        val key = getKey(seg.keyUrl)
                        val iv = seg.iv ?: seqToIv(seg.sequenceNumber)
                        payload = decryptAes128Cbc(payload, key, iv)
                    }
                    if (initMapUrl == null) {
                        payload = stripDisguisedTsHeader(payload)
                    }

                    val segFile = File(segDir, String.format(Locale.US, "seg_%06d.bin", seg.index))
                    segFile.writeBytes(payload)

                    val done = completedCount.incrementAndGet()
                    val dlBytes = totalBytesDown.addAndGet(payload.size.toLong())
                    val now = System.currentTimeMillis()
                    var shouldEmit = false
                    synchronized(lastEmitLock) {
                        if (now - lastEmit >= 100L || done == segments.size) {
                            lastEmit = now
                            shouldEmit = true
                        }
                    }
                    if (shouldEmit && onProgress != null) {
                        val elapsed = ((System.nanoTime() - startNs) / 1e9).coerceAtLeast(0.001)
                        val speed = dlBytes / elapsed
                        val pct = (done * 100f) / segments.size
                        val remSegs = segments.size - done
                        val eta = if (done > 0) ((elapsed / done) * remSegs).toInt() else null
                        onProgress.invoke(DownloadProgress(pct, dlBytes, null, speed, eta, "HLS 分片 $done/${segments.size}"))
                    }
                    segFile
                })
            }

            val orderedFiles = futures.map { it.get() }
            val mergedExt = if (initMapUrl != null) ".mp4" else ".ts"
            val mergedFile = File(destDir, "raw_hls_merged$mergedExt")
            FileOutputStream(mergedFile).use { out ->
                initMapUrl?.let { mapUrl ->
                    val mr = Request.Builder().url(mapUrl).header("User-Agent", DEFAULT_USER_AGENT).header("Referer", referer).build()
                    httpClient.newCall(mr).execute().use { resp ->
                        resp.body?.bytes()?.let { out.write(it) }
                    }
                }
                for (sf in orderedFiles) {
                    sf.inputStream().use { it.copyTo(out, 65536) }
                    sf.delete()
                }
            }
            segDir.deleteRecursively()
            return Pair(mergedFile, totalDuration)
        } finally {
            pool.shutdownNow()
        }
    }
}
