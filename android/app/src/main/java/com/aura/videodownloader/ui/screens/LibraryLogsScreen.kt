package com.aura.videodownloader.ui.screens

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aura.videodownloader.MainViewModel
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.engine.FormatUtils
import com.aura.videodownloader.ui.components.GlassCard
import com.aura.videodownloader.ui.theme.LocalAuraPalette

@Composable
fun LibraryLogsScreen(
    vm: MainViewModel,
    settings: AppSettings,
    contentPadding: PaddingValues
) {
    val palette = LocalAuraPalette.current
    val context = LocalContext.current
    val videos by vm.downloadedVideos.collectAsState()
    val logs by vm.logs.collectAsState()
    var tabIdx by remember { mutableIntStateOf(0) }

    LaunchedEffect(Unit) { vm.refreshDownloadedVideos() }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(
            start = 16.dp,
            end = 16.dp,
            top = contentPadding.calculateTopPadding() + 8.dp,
            bottom = contentPadding.calculateBottomPadding() + 18.dp
        ),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text("已下载与运行日志", fontSize = 21.sp, fontWeight = FontWeight.Bold, color = palette.textPrimary)
                    Text("保存目录: Movies/AURA视频下载器", fontSize = 12.sp, color = palette.textSecondary)
                }
                IconButton(onClick = { vm.refreshDownloadedVideos() }) {
                    Icon(Icons.Rounded.Refresh, contentDescription = "刷新", tint = palette.accentCyan)
                }
            }
        }

        item {
            SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                listOf("已下载视频 (${videos.size})", "实时日志 (${logs.size})").forEachIndexed { i, title ->
                    SegmentedButton(
                        selected = tabIdx == i,
                        onClick = { tabIdx = i },
                        shape = SegmentedButtonDefaults.itemShape(index = i, count = 2)
                    ) {
                        Text(title, fontSize = 12.5.sp)
                    }
                }
            }
        }

        if (tabIdx == 0) {
            if (videos.isEmpty()) {
                item {
                    GlassCard(settings = settings) {
                        Text(
                            text = "暂无已保存的 MP4 视频，去「下载」页粘贴链接即可开始。",
                            fontSize = 13.sp,
                            color = palette.textSecondary
                        )
                    }
                }
            } else {
                items(videos, key = { it.contentUri }) { item ->
                    GlassCard(settings = settings, isSubCard = true) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Movie, null, tint = palette.accentCyan, modifier = Modifier.size(26.dp))
                            Spacer(Modifier.width(10.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = item.name,
                                    fontSize = 13.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = palette.textPrimary,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Spacer(Modifier.height(2.dp))
                                val durText = if (item.durationMs > 0) " · ${FormatUtils.formatDuration(item.durationMs / 1000.0)}" else ""
                                Text(
                                    text = "${FormatUtils.formatBytes(item.sizeBytes)}$durText",
                                    fontSize = 11.5.sp,
                                    color = palette.textSecondary
                                )
                            }
                            FilledTonalButton(
                                onClick = {
                                    runCatching {
                                        val intent = Intent(Intent.ACTION_VIEW).apply {
                                            setDataAndType(Uri.parse(item.contentUri), "video/mp4")
                                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                        }
                                        context.startActivity(Intent.createChooser(intent, "选择播放器"))
                                    }
                                },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                modifier = Modifier.height(34.dp)
                            ) {
                                Icon(Icons.Rounded.PlayArrow, null, Modifier.size(16.dp))
                                Text("播放", fontSize = 11.5.sp)
                            }
                            Spacer(Modifier.width(6.dp))
                            IconButton(
                                onClick = {
                                    runCatching {
                                        val intent = Intent(Intent.ACTION_SEND).apply {
                                            type = "video/mp4"
                                            putExtra(Intent.EXTRA_STREAM, Uri.parse(item.contentUri))
                                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                        }
                                        context.startActivity(Intent.createChooser(intent, "分享视频"))
                                    }
                                },
                                modifier = Modifier.size(34.dp)
                            ) {
                                Icon(Icons.Rounded.Share, null, tint = palette.textSecondary, modifier = Modifier.size(18.dp))
                            }
                        }
                    }
                }
            }
        } else {
            item {
                GlassCard(settings = settings) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        OutlinedButton(
                            onClick = {
                                val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                                cm?.setPrimaryClip(ClipData.newPlainText("AURA Logs", logs.joinToString("\n")))
                            },
                            modifier = Modifier.weight(1f)
                        ) {
                            Icon(Icons.Rounded.ContentCopy, null, Modifier.size(15.dp))
                            Spacer(Modifier.width(5.dp))
                            Text("复制全部日志", fontSize = 12.sp)
                        }
                        OutlinedButton(
                            onClick = { vm.clearLogs() },
                            modifier = Modifier.weight(1f)
                        ) {
                            Icon(Icons.Rounded.DeleteSweep, null, Modifier.size(15.dp))
                            Spacer(Modifier.width(5.dp))
                            Text("清空日志", fontSize = 12.sp)
                        }
                    }
                    Spacer(Modifier.height(10.dp))
                    if (logs.isEmpty()) {
                        Text("暂无日志输出", fontSize = 12.sp, color = palette.textMuted)
                    } else {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            logs.asReversed().forEach { line ->
                                Text(
                                    text = line,
                                    fontSize = 11.sp,
                                    fontFamily = FontFamily.Monospace,
                                    color = when {
                                        line.contains("❌") -> palette.danger
                                        line.contains("✅") -> palette.success
                                        else -> palette.textSecondary
                                    }
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
