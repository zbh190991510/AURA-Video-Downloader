package com.aura.videodownloader

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.aura.videodownloader.data.SettingsStore
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.engine.BiliQrSession
import com.aura.videodownloader.engine.BiliUserInfo
import com.aura.videodownloader.engine.BilibiliAuth
import com.aura.videodownloader.engine.CancelToken
import com.aura.videodownloader.engine.ConvertMode
import com.aura.videodownloader.engine.CrawledVideoEntry
import com.aura.videodownloader.engine.DownloadCancelledException
import com.aura.videodownloader.engine.DownloadedVideoItem
import com.aura.videodownloader.engine.EngineInit
import com.aura.videodownloader.engine.EngineStatus
import com.aura.videodownloader.engine.FormatUtils
import com.aura.videodownloader.engine.PageCrawler
import com.aura.videodownloader.engine.TaskStage
import com.aura.videodownloader.engine.VideoDownloader
import com.aura.videodownloader.engine.VideoQualityOption
import com.aura.videodownloader.engine.VideoTask
import com.aura.videodownloader.service.DownloadForegroundService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

class MainViewModel(application: Application) : AndroidViewModel(application) {

    val settingsStore = SettingsStore(application.applicationContext)

    val settings: StateFlow<AppSettings> = settingsStore.settingsFlow
        .stateIn(viewModelScope, SharingStarted.Eagerly, AppSettings())

    val biliUser: StateFlow<BiliUserInfo?> = settingsStore.biliUserFlow
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)

    val engineStatus: StateFlow<EngineStatus> = EngineInit.status

    private val _urlInput = MutableStateFlow("")
    val urlInput: StateFlow<String> = _urlInput.asStateFlow()

    private val _qualityOptions = MutableStateFlow(listOf(VideoQualityOption.defaultAutoBest()))
    val qualityOptions: StateFlow<List<VideoQualityOption>> = _qualityOptions.asStateFlow()

    private val _selectedQuality = MutableStateFlow(VideoQualityOption.defaultAutoBest())
    val selectedQuality: StateFlow<VideoQualityOption> = _selectedQuality.asStateFlow()

    private val _probingQuality = MutableStateFlow(false)
    val probingQuality: StateFlow<Boolean> = _probingQuality.asStateFlow()

    private val _probeNote = MutableStateFlow("")
    val probeNote: StateFlow<String> = _probeNote.asStateFlow()

    private val _tasks = MutableStateFlow<List<VideoTask>>(emptyList())
    val tasks: StateFlow<List<VideoTask>> = _tasks.asStateFlow()

    private val _isQueueRunning = MutableStateFlow(false)
    val isQueueRunning: StateFlow<Boolean> = _isQueueRunning.asStateFlow()

    private val _logs = MutableStateFlow<List<String>>(emptyList())
    val logs: StateFlow<List<String>> = _logs.asStateFlow()

    // Whole-page crawler state
    private val _crawlUrl = MutableStateFlow("")
    val crawlUrl: StateFlow<String> = _crawlUrl.asStateFlow()

    private val _crawlMaxPages = MutableStateFlow(2)
    val crawlMaxPages: StateFlow<Int> = _crawlMaxPages.asStateFlow()

    private val _isCrawling = MutableStateFlow(false)
    val isCrawling: StateFlow<Boolean> = _isCrawling.asStateFlow()

    private val _crawlStatus = MutableStateFlow("输入视频列表页、分类页或合集页链接，即可一键批量提取")
    val crawlStatus: StateFlow<String> = _crawlStatus.asStateFlow()

    private val _crawledEntries = MutableStateFlow<List<CrawledVideoEntry>>(emptyList())
    val crawledEntries: StateFlow<List<CrawledVideoEntry>> = _crawledEntries.asStateFlow()

    private val _selectedCrawlUrls = MutableStateFlow<Set<String>>(emptySet())
    val selectedCrawlUrls: StateFlow<Set<String>> = _selectedCrawlUrls.asStateFlow()

    // Downloaded library state
    private val _downloadedVideos = MutableStateFlow<List<DownloadedVideoItem>>(emptyList())
    val downloadedVideos: StateFlow<List<DownloadedVideoItem>> = _downloadedVideos.asStateFlow()

    // Bilibili QR dialog state
    private val _showQrDialog = MutableStateFlow(false)
    val showQrDialog: StateFlow<Boolean> = _showQrDialog.asStateFlow()

    private val _qrSession = MutableStateFlow<BiliQrSession?>(null)
    val qrSession: StateFlow<BiliQrSession?> = _qrSession.asStateFlow()

    private val _qrStatusMsg = MutableStateFlow("正在获取登录二维码...")
    val qrStatusMsg: StateFlow<String> = _qrStatusMsg.asStateFlow()

    private val _qrLoading = MutableStateFlow(false)
    val qrLoading: StateFlow<Boolean> = _qrLoading.asStateFlow()

    // Core update feedback
    private val _updatingCore = MutableStateFlow(false)
    val updatingCore: StateFlow<Boolean> = _updatingCore.asStateFlow()

    private val _toastMessage = MutableStateFlow<String?>(null)
    val toastMessage: StateFlow<String?> = _toastMessage.asStateFlow()

    private var activeQueueCancel: CancelToken? = null
    private var activeProbeCancel: CancelToken? = null
    private var activeCrawlCancel: CancelToken? = null
    private var qrPollJob: Job? = null
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.US)

    init {
        viewModelScope.launch {
            appendLog("正在初始化 AURA 内置多平台视频引擎与 FFmpeg...")
            val st = EngineInit.ensureInitialized(getApplication())
            if (st.ready) {
                appendLog("核心引擎就绪 | yt-dlp: ${st.ytDlpVersion} | FFmpeg 已加载")
            } else {
                appendLog("❌ 核心引擎初始化异常: ${st.error}")
            }
            refreshDownloadedVideos()
            verifyBilibiliOnStartup()
        }
    }

    fun consumeToast() {
        _toastMessage.value = null
    }

    private fun showToast(msg: String) {
        _toastMessage.value = msg
    }

    fun appendLog(msg: String) {
        val ts = timeFmt.format(Date())
        val line = "[$ts] $msg"
        _logs.update { current -> (current + line).takeLast(250) }
    }

    fun clearLogs() {
        _logs.value = emptyList()
    }

    fun updateUrlInput(value: String) {
        _urlInput.value = value
    }

    fun handleSharedText(sharedText: String) {
        val urls = FormatUtils.parseUrlLines(sharedText)
        if (urls.isNotEmpty()) {
            _urlInput.value = urls.joinToString("\n")
            showToast("已接收分享链接，正在探测画质...")
            probeFirstUrlQuality()
        }
    }

    fun probeFirstUrlQuality() {
        val urls = FormatUtils.parseUrlLines(_urlInput.value)
        if (urls.isEmpty()) {
            showToast("请先输入或粘贴视频链接")
            return
        }
        val firstUrl = urls.first()
        activeProbeCancel?.cancel()
        val token = CancelToken()
        activeProbeCancel = token

        viewModelScope.launch {
            _probingQuality.value = true
            _probeNote.value = "正在探测源站可用画质与帧率..."
            appendLog("[画质探测] 正在分析: $firstUrl")
            try {
                val st = EngineInit.ensureInitialized(getApplication())
                if (!st.ready) throw RuntimeException(st.error ?: "引擎未就绪")
                val res = withContext(Dispatchers.IO) {
                    VideoDownloader.probeUrlQualities(getApplication(), firstUrl, settingsStore, token)
                }
                val merged = res.options + VideoQualityOption.defaultAutoBest()
                _qualityOptions.value = merged
                _selectedQuality.value = merged.first()
                _probeNote.value = "${res.title.take(28)} · ${res.note}"
                appendLog("[画质探测] 《${res.title}》${res.note}")
            } catch (_: DownloadCancelledException) {
                // ignore
            } catch (t: Throwable) {
                _probeNote.value = "探测未命中，将使用自动最高画质"
                _qualityOptions.value = listOf(VideoQualityOption.defaultAutoBest())
                _selectedQuality.value = VideoQualityOption.defaultAutoBest()
                appendLog("[画质探测] 提示: ${t.message}")
            } finally {
                _probingQuality.value = false
            }
        }
    }

    fun selectQuality(option: VideoQualityOption) {
        _selectedQuality.value = option
    }

    fun setConvertMode(mode: ConvertMode) {
        viewModelScope.launch { settingsStore.setConvertMode(mode) }
    }

    fun setDarkTheme(isDark: Boolean) {
        viewModelScope.launch { settingsStore.setDarkTheme(isDark) }
    }

    fun updateWallpaperAdjustments(brightness: Int, opacity: Int, blur: Int) {
        viewModelScope.launch { settingsStore.setWallpaperAdjustments(brightness, opacity, blur) }
    }

    fun importWallpaper(uri: Uri) {
        viewModelScope.launch {
            val saved = settingsStore.importWallpaperFromUri(uri)
            if (saved != null) {
                showToast("自定义背景已生效并保存在应用私有目录")
                appendLog("[外观] 已导入自定义背景壁纸")
            } else {
                showToast("壁纸导入失败，请选择有效的图片文件")
            }
        }
    }

    fun clearWallpaper() {
        viewModelScope.launch {
            settingsStore.clearWallpaper()
            showToast("已恢复默认极光渐变背景")
        }
    }

    fun startDownloadQueue() {
        if (_isQueueRunning.value) return
        val urls = FormatUtils.parseUrlLines(_urlInput.value)
        if (urls.isEmpty()) {
            showToast("请输入至少一个有效的视频链接")
            return
        }

        val initialTasks = urls.mapIndexed { idx, u ->
            VideoTask(id = UUID.randomUUID().toString(), index = idx + 1, url = u)
        }
        _tasks.value = initialTasks
        _isQueueRunning.value = true

        val cancelToken = CancelToken()
        activeQueueCancel = cancelToken
        val quality = _selectedQuality.value
        val mode = settings.value.convertMode

        viewModelScope.launch {
            appendLog("========== 启动下载队列（共 ${urls.size} 项 | 模式: ${mode.shortTitle}） ==========")
            DownloadForegroundService.updateProgress(
                getApplication(),
                "AURA视频下载器",
                "准备下载 ${urls.size} 个视频...",
                0
            )
            var successCount = 0
            var failCount = 0

            try {
                for (task in initialTasks) {
                    if (cancelToken.isCancelled) {
                        updateTask(task.id) { it.copy(stage = TaskStage.CANCELLED) }
                        continue
                    }

                    try {
                        val res = withContext(Dispatchers.IO) {
                            VideoDownloader.downloadAndConvertVideo(
                                context = getApplication(),
                                url = task.url,
                                quality = quality,
                                convertMode = mode,
                                settingsStore = settingsStore,
                                cancelToken = cancelToken,
                                onStage = { stage, title ->
                                    updateTask(task.id) { cur ->
                                        cur.copy(
                                            stage = stage,
                                            title = if (title.isNotBlank()) title else cur.title
                                        )
                                    }
                                    DownloadForegroundService.updateProgress(
                                        getApplication(),
                                        "任务 #${task.index}/${initialTasks.size} · ${stage.displayName}",
                                        title.ifBlank { task.url },
                                        if (stage == TaskStage.CONVERTING) 90 else -1
                                    )
                                },
                                onDownloadProgress = { dp ->
                                    val detailParts = mutableListOf<String>()
                                    if (dp.speedBps != null && dp.speedBps > 0) detailParts.add(FormatUtils.formatSpeed(dp.speedBps))
                                    if (dp.totalBytes != null && dp.totalBytes > 0) {
                                        detailParts.add("${FormatUtils.formatBytes(dp.downloadedBytes)} / ${FormatUtils.formatBytes(dp.totalBytes)}")
                                    } else if (dp.detail.isNotBlank()) {
                                        detailParts.add(dp.detail)
                                    }
                                    if (dp.etaSeconds != null && dp.etaSeconds > 0) {
                                        detailParts.add("剩余 ${FormatUtils.formatDuration(dp.etaSeconds.toDouble())}")
                                    }
                                    updateTask(task.id) { cur ->
                                        cur.copy(
                                            stage = TaskStage.DOWNLOADING,
                                            downloadPercent = dp.percent,
                                            downloadDetail = detailParts.joinToString(" · ")
                                        )
                                    }
                                    DownloadForegroundService.updateProgress(
                                        getApplication(),
                                        "下载中 (${dp.percent.toInt()}%) · #${task.index}/${initialTasks.size}",
                                        detailParts.joinToString(" · ").ifBlank { task.url },
                                        dp.percent.toInt()
                                    )
                                },
                                onConvertProgress = { cp ->
                                    val detailParts = mutableListOf<String>()
                                    if (cp.detail.isNotBlank()) detailParts.add(cp.detail)
                                    if (cp.speedText.isNotBlank()) detailParts.add("速率 ${cp.speedText}")
                                    updateTask(task.id) { cur ->
                                        cur.copy(
                                            stage = TaskStage.CONVERTING,
                                            downloadPercent = 100f,
                                            convertPercent = cp.percent,
                                            convertDetail = detailParts.joinToString(" · ")
                                        )
                                    }
                                    DownloadForegroundService.updateProgress(
                                        getApplication(),
                                        "MP4 转换中 (${cp.percent.toInt()}%) · #${task.index}/${initialTasks.size}",
                                        cp.detail,
                                        cp.percent.toInt()
                                    )
                                },
                                onLog = { msg -> appendLog(msg) }
                            )
                        }

                        successCount++
                        updateTask(task.id) { cur ->
                            cur.copy(
                                title = res.title,
                                stage = TaskStage.COMPLETED,
                                downloadPercent = 100f,
                                convertPercent = 100f,
                                outputDisplayPath = res.displayPath,
                                outputContentUri = res.contentUri
                            )
                        }
                    } catch (_: DownloadCancelledException) {
                        updateTask(task.id) { it.copy(stage = TaskStage.CANCELLED, errorMessage = "已取消") }
                        appendLog("⏹ 任务 #${task.index} 已取消")
                    } catch (t: Throwable) {
                        failCount++
                        val err = t.message ?: t.toString()
                        updateTask(task.id) { it.copy(stage = TaskStage.FAILED, errorMessage = err) }
                        appendLog("❌ 任务 #${task.index} 失败: $err")
                    }
                }
            } finally {
                _isQueueRunning.value = false
                activeQueueCancel = null
                DownloadForegroundService.stop(getApplication())
                appendLog("========== 队列结束：成功 $successCount 个，失败 $failCount 个 ==========")
                refreshDownloadedVideos()
                if (successCount > 0) {
                    showToast("已完成 $successCount 个视频，已保存到系统 Movies/AURA视频下载器")
                }
            }
        }
    }

    fun cancelDownloadQueue() {
        activeQueueCancel?.cancel()
        appendLog("[控制] 正在中止当前下载/转换队列...")
    }

    private fun updateTask(id: String, transform: (VideoTask) -> VideoTask) {
        _tasks.update { list -> list.map { if (it.id == id) transform(it) else it } }
    }

    // --- Whole-page Crawler ---
    fun updateCrawlUrl(value: String) {
        _crawlUrl.value = value
    }

    fun updateCrawlMaxPages(pages: Int) {
        _crawlMaxPages.value = pages.coerceIn(1, 10)
    }

    fun startPageCrawl() {
        if (_isCrawling.value) return
        val urls = FormatUtils.parseUrlLines(_crawlUrl.value)
        if (urls.isEmpty()) {
            showToast("请输入有效的网页列表或合集链接")
            return
        }
        val targetUrl = urls.first()
        val token = CancelToken()
        activeCrawlCancel = token
        _isCrawling.value = true
        _crawledEntries.value = emptyList()
        _selectedCrawlUrls.value = emptySet()

        viewModelScope.launch {
            try {
                EngineInit.ensureInitialized(getApplication())
                val cookiePath = settingsStore.getActiveBilibiliCookiePath()
                val entries = withContext(Dispatchers.IO) {
                    PageCrawler.crawlPageVideos(
                        pageUrl = targetUrl,
                        maxPages = _crawlMaxPages.value,
                        cookiePath = cookiePath,
                        cancelToken = token,
                        onProgress = { msg, _ -> _crawlStatus.value = msg }
                    )
                }
                _crawledEntries.value = entries
                _selectedCrawlUrls.value = entries.map { it.url }.toSet()
                _crawlStatus.value = if (entries.isNotEmpty()) {
                    "扫描完成，共发现 ${entries.size} 个视频（已默认全选）"
                } else {
                    "未在该页面发现可识别的视频条目，请检查链接是否为列表页"
                }
                appendLog("[整页爬取] $targetUrl -> 发现 ${entries.size} 个视频")
            } catch (_: DownloadCancelledException) {
                _crawlStatus.value = "整页爬取已取消"
            } catch (t: Throwable) {
                _crawlStatus.value = "爬取失败: ${t.message}"
                appendLog("❌ [整页爬取] 失败: ${t.message}")
            } finally {
                _isCrawling.value = false
                activeCrawlCancel = null
            }
        }
    }

    fun cancelPageCrawl() {
        activeCrawlCancel?.cancel()
    }

    fun toggleCrawlSelection(url: String) {
        _selectedCrawlUrls.update { set -> if (url in set) set - url else set + url }
    }

    fun selectAllCrawled(selectAll: Boolean) {
        _selectedCrawlUrls.value = if (selectAll) _crawledEntries.value.map { it.url }.toSet() else emptySet()
    }

    fun importSelectedCrawledToQueue(): Int {
        val selected = _crawledEntries.value.filter { it.url in _selectedCrawlUrls.value }.map { it.url }
        if (selected.isEmpty()) {
            showToast("请先勾选至少一个视频")
            return 0
        }
        val existing = FormatUtils.parseUrlLines(_urlInput.value)
        val merged = (existing + selected).distinct()
        _urlInput.value = merged.joinToString("\n")
        showToast("已导入 ${selected.size} 个链接到下载队列")
        return selected.size
    }

    // --- Library ---
    fun refreshDownloadedVideos() {
        viewModelScope.launch {
            _downloadedVideos.value = settingsStore.listDownloadedVideos()
        }
    }

    fun deleteDownloadedVideos(
        uris: List<String>,
        onRequireSystemDeleteConsent: (List<Uri>) -> Unit
    ) {
        if (uris.isEmpty()) return
        viewModelScope.launch {
            val (deletedCount, needConsent) = settingsStore.deleteDownloadedVideos(uris)
            if (needConsent.isNotEmpty()) {
                onRequireSystemDeleteConsent(needConsent)
            } else {
                refreshDownloadedVideos()
                if (deletedCount > 0) {
                    showToast("已删除 $deletedCount 个视频")
                    appendLog("[已下载] 已删除 $deletedCount 个本地 MP4 视频")
                } else {
                    showToast("未找到可删除的视频文件")
                }
            }
        }
    }

    fun onSystemDeleteConsentResult(granted: Boolean, requestedCount: Int) {
        refreshDownloadedVideos()
        if (granted) {
            showToast("已删除 $requestedCount 个视频")
            appendLog("[已下载] 系统授权删除完成（$requestedCount 个视频）")
        } else {
            showToast("已取消删除")
        }
    }

    // --- Bilibili QR Login ---
    private suspend fun verifyBilibiliOnStartup() {
        val existing = settingsStore.getActiveBilibiliCookiePath() ?: return
        val verified = withContext(Dispatchers.IO) { BilibiliAuth.verifySavedSession(settingsStore) }
        if (verified != null) {
            settingsStore.saveBiliUser(verified)
            appendLog("[账号登录] 已恢复高画质会话: ${verified.uname} [${verified.vipLabel}]")
        } else if (existing.isNotEmpty()) {
            BilibiliAuth.clearSession(settingsStore)
            settingsStore.saveBiliUser(null)
        }
    }

    fun openQrLoginDialog() {
        _showQrDialog.value = true
        refreshQrCode()
    }

    fun closeQrLoginDialog() {
        _showQrDialog.value = false
        qrPollJob?.cancel()
        qrPollJob = null
    }

    fun refreshQrCode() {
        qrPollJob?.cancel()
        _qrLoading.value = true
        _qrSession.value = null
        _qrStatusMsg.value = "正在请求登录二维码..."

        qrPollJob = viewModelScope.launch {
            try {
                val sess = withContext(Dispatchers.IO) { BilibiliAuth.createQrSession() }
                _qrSession.value = sess
                _qrLoading.value = false
                _qrStatusMsg.value = "请用手机客户端扫码，或截图后从相册扫码登录"

                while (isActive && _showQrDialog.value) {
                    delay(2000L)
                    val res = withContext(Dispatchers.IO) { BilibiliAuth.pollQrLogin(sess, settingsStore) }
                    _qrStatusMsg.value = res.message
                    if (res.code == 0 && res.user != null) {
                        settingsStore.saveBiliUser(res.user)
                        appendLog("[账号登录] 登录成功: ${res.user.uname} [${res.user.vipLabel}]，高画质权限已激活！")
                        showToast("登录成功：${res.user.uname}")
                        delay(700L)
                        closeQrLoginDialog()
                        break
                    } else if (res.code == 86038) {
                        break
                    }
                }
            } catch (t: Throwable) {
                _qrLoading.value = false
                _qrStatusMsg.value = "二维码获取失败: ${t.message}"
            }
        }
    }

    fun logoutBilibili() {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { BilibiliAuth.clearSession(settingsStore) }
            settingsStore.saveBiliUser(null)
            showToast("已退出账号并清除本地 Cookie")
            appendLog("[账号登录] 已清除本地账号凭证")
        }
    }

    fun updateYtDlpCore() {
        if (_updatingCore.value) return
        viewModelScope.launch {
            _updatingCore.value = true
            appendLog("[引擎更新] 正在检查核心解析引擎最新版本...")
            try {
                val msg = EngineInit.updateYtDlpCore(getApplication())
                appendLog("[引擎更新] $msg")
                showToast(msg)
            } catch (t: Throwable) {
                appendLog("[引擎更新] 更新失败: ${t.message}")
                showToast("引擎更新失败: ${t.message}")
            } finally {
                _updatingCore.value = false
            }
        }
    }
}
