package com.aura.videodownloader.engine

import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import okhttp3.Request
import org.json.JSONObject
import org.jsoup.Jsoup
import org.jsoup.nodes.Document
import org.jsoup.nodes.Element
import java.net.URI
import java.util.Locale

object PageCrawler {

    private val DURATION_EXACT_RE = Regex("""^(?:\d{1,2}:)?\d{1,2}:\d{2}$""")
    private val INLINE_DURATION_RE = Regex("""\b((?:\d{1,2}:)?\d{1,2}:\d{2})\b""")
    private val PURE_METRIC_RE = Regex(
        """^(?:\d+(?:\.\d+)?\s*[wWkKmM万千次播放浏览热度赞%]+|\d+|HD|4K|1080P|720P|VIP|NEW|HOT)$""",
        RegexOption.IGNORE_CASE
    )
    private val STRONG_VIDEO_PATH_RE = Regex(
        """(?:/videos?/[^/?#]+|/vod(?:play|detail)/[^/?#]+|/play(?:er)?/[^/?#]+|/watch(?:/[^/?#]+|$)|/v/[^/?#]+|/movies?/[^/?#]+|/episodes?/[^/?#]+|/dramas?/[^/?#]+/[^/?#]+|/av/[^/?#]+|/embed/[^/?#]+|/archives/\d+|/BV[0-9A-Za-z]{10})""",
        RegexOption.IGNORE_CASE
    )
    private val EXCLUDED_PATH_RE = Regex(
        """(?:^/(?:login|signin|signup|register|logout|auth|account|user|users|profile|member|vip)(?:/|$)|^/(?:about|contact|privacy|terms|dmca|faq|help|feedback|notice|app|download|ads?)(?:/|$)|/(?:tags?|categor(?:y|ies)|themes?|types?|vodtype|vodshow|genres?|channels?)(?:/|$)|/(?:actress(?:es)?|actors?|models?|stars?|authors?|creators?|uploaders?)(?:/|$)|/(?:search|rss|feed|sitemap)(?:/|$)|/page/\d+(?:/|$))""",
        RegexOption.IGNORE_CASE
    )
    private val GENERIC_ALT_WORDS = setOf(
        "热门搜索", "封面", "缩略图", "图片", "视频", "播放",
        "cover", "thumbnail", "thumb", "poster", "image", "video", "logo", "icon", "banner", "avatar"
    )
    private val NEXT_PAGE_LABELS = setOf(
        "下一页", "下页", "下一页>", "下一页»", "下一页 ›", "next", "next page",
        "next >", "next ›", "next »", "›", "»", ">>"
    )

    private fun canonicalizeUrl(raw: String?, baseUrl: String): String? {
        val s = raw?.trim().orEmpty()
        if (s.isEmpty() || s.startsWith("javascript:") || s.startsWith("mailto:") ||
            s.startsWith("tel:") || s.startsWith("#") || s.startsWith("data:") || s.startsWith("blob:")
        ) return null
        val resolved = WebSniffer.resolveUrl(baseUrl, s)
        val uri = runCatching { URI(resolved) }.getOrNull() ?: return null
        if (uri.scheme != "http" && uri.scheme != "https") return null
        if (uri.host.isNullOrBlank()) return null
        // Strip fragment
        return resolved.substringBefore('#')
    }

    private fun sameSite(urlA: String, urlB: String): Boolean {
        val hostA = runCatching { URI(urlA).host?.lowercase(Locale.US).orEmpty() }.getOrDefault("")
        val hostB = runCatching { URI(urlB).host?.lowercase(Locale.US).orEmpty() }.getOrDefault("")
        if (hostA == hostB) return true
        val pA = hostA.split('.')
        val pB = hostB.split('.')
        return pA.size >= 2 && pB.size >= 2 && pA.takeLast(2) == pB.takeLast(2)
    }

    private fun pathSkeleton(url: String): String {
        val path = runCatching { URI(url).path.orEmpty() }.getOrDefault("")
        val segs = path.split('/').filter { it.isNotEmpty() }
        return when {
            segs.isEmpty() -> "/"
            segs.size == 1 -> "/*"
            else -> "/" + segs.dropLast(1).joinToString("/").lowercase(Locale.US) + "/*"
        }
    }

    private fun isInChromeNoise(el: Element): Boolean {
        var cur = el.parent()
        while (cur != null) {
            val tag = cur.tagName().lowercase(Locale.US)
            if (tag in setOf("header", "nav", "footer")) return true
            val clsId = "${cur.className()} ${cur.id()}".lowercase(Locale.US)
            if (listOf("search-hot", "hot-search", "navbar", "site-header", "site-footer", "footer-", "breadcrumb", "friend-link")
                    .any { clsId.contains(it) }
            ) return true
            cur = cur.parent()
        }
        return false
    }

    private fun hasVisualThumb(aTag: Element): Boolean {
        if (aTag.selectFirst("img, picture, video") != null) return true
        val st = aTag.attr("style").lowercase(Locale.US)
        if (st.contains("background-image") || aTag.hasAttr("data-bg") || aTag.hasAttr("data-src")) return true
        return aTag.allElements.take(6).any { c ->
            c.attr("style").lowercase(Locale.US).contains("background-image") ||
                c.hasAttr("data-bg") || c.hasAttr("data-src") || c.hasAttr("data-original")
        }
    }

    private fun cleanCandidateTitle(text: String): String {
        val s = text.replace(Regex("""\s+"""), " ").trim()
        if (s.isEmpty() || DURATION_EXACT_RE.matches(s) || PURE_METRIC_RE.matches(s)) return ""
        val stripped = s.replace(Regex("""^(?:\d{1,2}:)?\d{1,2}:\d{2}\s+"""), "")
            .replace(Regex("""\s+(?:\d{1,2}:)?\d{1,2}:\d{2}$"""), "")
            .trim()
        return stripped.ifEmpty { s }
    }

    private fun extractAnchorInfo(aTag: Element): Triple<String, String, Boolean> {
        val hasThumb = hasVisualThumb(aTag)
        var duration = ""
        val fullText = aTag.text().trim()
        if (DURATION_EXACT_RE.matches(fullText)) {
            duration = fullText
        } else {
            for (badge in aTag.select("span, div, em, i, small").take(8)) {
                val bt = badge.text().trim()
                if (DURATION_EXACT_RE.matches(bt)) {
                    duration = bt
                    break
                }
            }
            if (duration.isEmpty()) {
                INLINE_DURATION_RE.find(fullText)?.let { duration = it.groupValues[1] }
            }
        }

        val candidates = mutableListOf<String>()
        val titleAttr = aTag.attr("title").trim()
        if (titleAttr.isNotEmpty() && titleAttr.lowercase(Locale.US) !in GENERIC_ALT_WORDS) {
            cleanCandidateTitle(titleAttr).takeIf { it.isNotEmpty() }?.let { candidates.add(it) }
        }
        aTag.select("h1, h2, h3, h4, h5, p").take(4).forEach { sub ->
            cleanCandidateTitle(sub.text()).takeIf { it.length >= 2 }?.let { candidates.add(it) }
        }
        cleanCandidateTitle(fullText).takeIf { it.isNotEmpty() }?.let { candidates.add(it) }
        aTag.select("img").take(2).forEach { img ->
            val alt = img.attr("alt").trim()
            if (alt.length >= 4 && alt.lowercase(Locale.US) !in GENERIC_ALT_WORDS) {
                cleanCandidateTitle(alt).takeIf { it.isNotEmpty() }?.let { candidates.add(it) }
            }
        }

        val bestTitle = when {
            candidates.isEmpty() -> ""
            titleAttr.isNotEmpty() -> candidates.first()
            else -> candidates.maxByOrNull { it.length }.orEmpty()
        }
        return Triple(bestTitle, duration, hasThumb)
    }

    private data class AggCand(
        val url: String,
        val orderIdx: Int,
        var title: String = "",
        var duration: String = "",
        var hasThumb: Boolean = false
    )

    private fun extractPageEntries(html: String, pageUrl: String, pageNum: Int): Pair<List<CrawledVideoEntry>, Document> {
        val doc = Jsoup.parse(html, pageUrl)
        val pageCanon = canonicalizeUrl(pageUrl, pageUrl) ?: pageUrl

        fun collect(excludeChrome: Boolean): Map<String, AggCand> {
            val map = LinkedHashMap<String, AggCand>()
            doc.select("a[href]").forEachIndexed { idx, a ->
                if (excludeChrome && isInChromeNoise(a)) return@forEachIndexed
                val resolved = canonicalizeUrl(a.attr("href"), pageUrl) ?: return@forEachIndexed
                if (resolved == pageCanon || !sameSite(resolved, pageUrl)) return@forEachIndexed
                val uri = runCatching { URI(resolved) }.getOrNull() ?: return@forEachIndexed
                val pathLower = uri.path.orEmpty().lowercase(Locale.US)
                if (pathLower.isEmpty() || pathLower == "/") return@forEachIndexed
                if (WebSniffer.STATIC_NON_VIDEO_EXTS.any { pathLower.endsWith(it) }) return@forEachIndexed
                if (EXCLUDED_PATH_RE.containsMatchIn(pathLower)) return@forEachIndexed

                val (title, dur, thumb) = extractAnchorInfo(a)
                val existing = map[resolved]
                if (existing == null) {
                    map[resolved] = AggCand(resolved, idx, title, dur, thumb)
                } else {
                    existing.hasThumb = existing.hasThumb || thumb
                    if (existing.duration.isEmpty() && dur.isNotEmpty()) existing.duration = dur
                    if (title.length > existing.title.length) existing.title = title
                }
            }
            return map
        }

        val candidatesMap = collect(true).ifEmpty { collect(false) }
        val skeletonCounts = candidatesMap.keys.groupingBy { pathSkeleton(it) }.eachCount()

        val scored = mutableListOf<Pair<Int, CrawledVideoEntry>>()
        for ((u, cand) in candidatesMap) {
            val uri = runCatching { URI(u) }.getOrNull()
            val path = uri?.path.orEmpty()
            val query = uri?.rawQuery.orEmpty()
            val pq = if (query.isNotEmpty()) "$path?$query" else path

            var score = 0
            if (WebSniffer.looksLikeM3u8(u) || WebSniffer.looksLikeDirectVideo(u)) score += 8
            if (STRONG_VIDEO_PATH_RE.containsMatchIn(pq)) score += 5
            if (cand.duration.isNotEmpty()) score += 3
            if (cand.hasThumb) score += 3
            if ((skeletonCounts[pathSkeleton(u)] ?: 0) >= 4) score += 2
            if (Regex("""[0-9]{3,}""").containsMatchIn(path) || Regex("""(?:id|v)=""", RegexOption.IGNORE_CASE).containsMatchIn(query)) {
                score += 1
            }

            if (score >= 5) {
                val fallbackSlug = path.trimEnd('/').substringAfterLast('/').replace(Regex("""\.(?:html?|php|aspx?|jsp)$""", RegexOption.IGNORE_CASE), "")
                val finalTitle = cand.title.ifBlank { fallbackSlug.ifBlank { u } }
                scored.add(cand.orderIdx to CrawledVideoEntry(u, finalTitle, cand.duration, pageNum))
            }
        }

        if (scored.isEmpty()) {
            val (pageTitle, directStreams, _) = WebSniffer.extractMediaCandidatesFromHtml(html, pageUrl)
            directStreams.forEachIndexed { idx, su ->
                val t = if (directStreams.size == 1) pageTitle else "$pageTitle #${idx + 1}"
                scored.add(idx to CrawledVideoEntry(su, t, "", pageNum))
            }
        }

        return Pair(scored.sortedBy { it.first }.map { it.second }, doc)
    }

    private fun findNextPageUrl(doc: Document, currentUrl: String, currentPageNum: Int, visited: Set<String>): String? {
        doc.select("a[rel~=next], link[rel~=next]").forEach { tag ->
            val cand = canonicalizeUrl(tag.attr("href"), currentUrl)
            if (cand != null && sameSite(cand, currentUrl) && cand !in visited) return cand
        }
        doc.select("a[href]").forEach { a ->
            val txt = a.text().replace(Regex("""\s+"""), " ").trim().lowercase(Locale.US)
            val aria = a.attr("aria-label").ifBlank { a.attr("title") }.trim().lowercase(Locale.US)
            if (txt in NEXT_PAGE_LABELS || aria in setOf("下一页", "next", "next page")) {
                val cand = canonicalizeUrl(a.attr("href"), currentUrl)
                if (cand != null && sameSite(cand, currentUrl) && cand !in visited) return cand
            }
        }
        val nextNumStr = (currentPageNum + 1).toString()
        doc.select("a[href]").forEach { a ->
            if (a.text().trim() != nextNumStr) return@forEach
            val anc = a.parents().joinToString(" ") { "${it.className()} ${it.id()}" }.lowercase(Locale.US)
            if (anc.contains("page") || anc.contains("pager") || anc.contains("pagination")) {
                val cand = canonicalizeUrl(a.attr("href"), currentUrl)
                if (cand != null && sameSite(cand, currentUrl) && cand !in visited) return cand
            }
        }
        return null
    }

    private fun tryYtDlpPlaylistCrawl(
        pageUrl: String,
        maxItems: Int,
        cookiePath: String?,
        cancelToken: CancelToken
    ): List<CrawledVideoEntry> {
        cancelToken.raiseIfCancelled()
        val pid = "crawl_${System.nanoTime()}"
        val req = YoutubeDLRequest(pageUrl).apply {
            addOption("--flat-playlist")
            addOption("--dump-single-json")
            addOption("--playlist-end", maxItems)
            addOption("--no-warnings")
            addOption("--ignore-errors")
            addOption("--socket-timeout", 15)
            if (!cookiePath.isNullOrBlank()) addOption("--cookies", cookiePath)
        }
        cancelToken.registerYtDlpId(pid)
        return try {
            val resp = YoutubeDL.getInstance().execute(req, pid)
            val out = resp.out.orEmpty().trim()
            if (out.isEmpty()) return emptyList()
            val json = JSONObject(out)
            val extractor = json.optString("extractor_key").ifBlank { json.optString("extractor") }
            if (extractor.equals("generic", ignoreCase = true)) return emptyList()
            val entries = json.optJSONArray("entries") ?: return emptyList()
            val list = mutableListOf<CrawledVideoEntry>()
            val seen = HashSet<String>()
            for (i in 0 until entries.length()) {
                cancelToken.raiseIfCancelled()
                val item = entries.optJSONObject(i) ?: continue
                val u = item.optString("url").ifBlank { item.optString("webpage_url") }
                if (u.isBlank()) continue
                val resolved = canonicalizeUrl(u, pageUrl) ?: u
                if (!seen.add(resolved)) continue
                val title = item.optString("title").ifBlank { "视频 #${i + 1}" }
                val durVal = item.optDouble("duration", -1.0)
                val durStr = if (durVal > 0) FormatUtils.formatDuration(durVal) else ""
                list.add(CrawledVideoEntry(resolved, title, durStr, 1))
                if (list.size >= maxItems) break
            }
            list
        } catch (_: Throwable) {
            emptyList()
        } finally {
            cancelToken.unregisterYtDlpId(pid)
        }
    }

    fun crawlPageVideos(
        pageUrl: String,
        maxPages: Int = 1,
        cookiePath: String? = null,
        cancelToken: CancelToken = CancelToken(),
        onProgress: ((String, Int) -> Unit)? = null
    ): List<CrawledVideoEntry> {
        cancelToken.raiseIfCancelled()
        val pages = maxPages.coerceIn(1, 10)
        onProgress?.invoke("正在尝试合集/播放列表快速解析...", 0)

        val playlistItems = tryYtDlpPlaylistCrawl(pageUrl, pages * 50, cookiePath, cancelToken)
        if (playlistItems.size >= 2) {
            onProgress?.invoke("合集解析完成，共发现 ${playlistItems.size} 个视频", playlistItems.size)
            return playlistItems
        }

        val visited = HashSet<String>()
        val seenVideos = HashSet<String>()
        val results = mutableListOf<CrawledVideoEntry>()
        var currentUrl: String? = pageUrl

        for (pageIdx in 1..pages) {
            cancelToken.raiseIfCancelled()
            val cur = currentUrl ?: break
            val canon = canonicalizeUrl(cur, cur) ?: cur
            if (!visited.add(canon)) break

            onProgress?.invoke("正在抓取并分析第 $pageIdx/$pages 页...", results.size)
            val req = Request.Builder()
                .url(cur)
                .header("User-Agent", WebSniffer.DEFAULT_USER_AGENT)
                .header("Referer", WebSniffer.originReferer(cur))
                .build()
            val (finalUrl, html) = WebSniffer.httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) throw RuntimeException("网页访问失败: HTTP ${resp.code}")
                Pair(resp.request.url.toString(), resp.body?.string().orEmpty())
            }
            visited.add(canonicalizeUrl(finalUrl, finalUrl) ?: finalUrl)

            val (entries, doc) = extractPageEntries(html, finalUrl, pageIdx)
            for (e in entries) {
                if (seenVideos.add(e.url)) results.add(e)
            }
            onProgress?.invoke("第 $pageIdx 页扫描完成，累计发现 ${results.size} 个视频", results.size)

            if (pageIdx < pages) {
                currentUrl = findNextPageUrl(doc, finalUrl, pageIdx, visited)
                if (currentUrl == null) break
            }
        }
        return results
    }
}
