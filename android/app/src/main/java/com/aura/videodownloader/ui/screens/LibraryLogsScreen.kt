package com.aura.videodownloader.ui.screens

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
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
import androidx.compose.material.icons.rounded.Checklist
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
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

@OptIn(ExperimentalFoundationApi::class)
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
    var selectionMode by remember { mutableStateOf(false) }
    var selectedUris by remember { mutableStateOf<Set<String>>(emptySet()) }
    var showDeleteConfirm by remember { mutableStateOf(false) }
    var pendingConsentCount by remember { mutableIntStateOf(0) }

    val deleteConsentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartIntentSenderForResult()
    ) { result ->
        val ok = result.resultCode == Activity.RESULT_OK
        if (ok) {
            selectionMode = false
            selectedUris = emptySet()
        }
        vm.onSystemDeleteConsentResult(ok, pendingConsentCount)
        pendingConsentCount = 0
    }

    LaunchedEffect(Unit) { vm.refreshDownloadedVideos() }

    // Keep selectedUris pruned if the underlying video list updates
    LaunchedEffect(videos) {
        val valid = videos.map { it.contentUri }.toSet()
        selectedUris = selectedUris.intersect(valid)
        if (videos.isEmpty()) selectionMode = false
    }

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
                Column(modifier = Modifier.weight(1f)) {
                    Text("已下载与运行日志", fontSize = 21.sp, fontWeight = FontWeight.Bold, color = palette.textPrimary)
                    Text("保存目录: Movies/AURA视频下载器", fontSize = 12.sp, color = palette.textSecondary)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (tabIdx == 0 && videos.isNotEmpty()) {
                        FilledTonalButton(
                            onClick = {
                                if (selectionMode) {
                                    selectionMode = false
                                    selectedUris = emptySet()
                                } else {
                                    selectionMode = true
                                }
                            },
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            modifier = Modifier.height(34.dp)
                        ) {
                            Icon(
                                imageVector = if (selectionMode) Icons.Rounded.Close else Icons.Rounded.Checklist,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(Modifier.width(4.dp))
                            Text(if (selectionMode) "完成" else "多选", fontSize = 12.sp)
                        }
                        Spacer(Modifier.width(4.dp))
                    }
                    IconButton(onClick = { vm.refreshDownloadedVideos() }) {
                        Icon(Icons.Rounded.Refresh, contentDescription = "刷新", tint = palette.accentCyan)
                    }
                }
            }
        }

        item {
            SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                listOf("已下载视频 (${videos.size})", "实时日志 (${logs.size})").forEachIndexed { i, title ->
                    SegmentedButton(
                        selected = tabIdx == i,
                        onClick = {
                            tabIdx = i
                            if (i != 0) {
                                selectionMode = false
                                selectedUris = emptySet()
                            }
                        },
                        shape = SegmentedButtonDefaults.itemShape(index = i, count = 2)
                    ) {
                        Text(title, fontSize = 12.5.sp)
                    }
                }
            }
        }

        if (tabIdx == 0) {
            if (selectionMode && videos.isNotEmpty()) {
                item {
                    val allSelected = selectedUris.size == videos.size
                    GlassCard(
                        settings = settings,
                        contentPadding = 10.dp,
                        accentBorderColor = palette.accentCyan.copy(alpha = 0.7f)
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            OutlinedButton(
                                onClick = {
                                    selectedUris = if (allSelected) emptySet()
                                    else videos.map { it.contentUri }.toSet()
                                },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                                modifier = Modifier.height(36.dp)
                            ) {
                                Text(if (allSelected) "取消全选" else "全选", fontSize = 12.sp)
                            }
                            Text(
                                text = "已选 ${selectedUris.size}/${videos.size}",
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = palette.textPrimary,
                                modifier = Modifier.weight(1f)
                            )
                            Button(
                                onClick = { showDeleteConfirm = true },
                                enabled = selectedUris.isNotEmpty(),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = palette.danger,
                                    contentColor = Color.White
                                ),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
                                modifier = Modifier.height(36.dp)
                            ) {
                                Icon(Icons.Rounded.Delete, null, Modifier.size(16.dp))
                                Spacer(Modifier.width(4.dp))
                                Text("删除 (${selectedUris.size})", fontSize = 12.sp, fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }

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
                    val isChecked = item.contentUri in selectedUris
                    GlassCard(
                        settings = settings,
                        isSubCard = true,
                        accentBorderColor = if (selectionMode && isChecked) palette.accentCyan else null
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .combinedClickable(
                                    onClick = {
                                        if (selectionMode) {
                                            selectedUris = if (isChecked) selectedUris - item.contentUri
                                            else selectedUris + item.contentUri
                                        }
                                    },
                                    onLongClick = {
                                        if (!selectionMode) {
                                            selectionMode = true
                                            selectedUris = setOf(item.contentUri)
                                        }
                                    }
                                ),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            if (selectionMode) {
                                Checkbox(
                                    checked = isChecked,
                                    onCheckedChange = { checked ->
                                        selectedUris = if (checked) selectedUris + item.contentUri
                                        else selectedUris - item.contentUri
                                    }
                                )
                                Spacer(Modifier.width(4.dp))
                            } else {
                                Icon(Icons.Rounded.Movie, null, tint = palette.accentCyan, modifier = Modifier.size(26.dp))
                                Spacer(Modifier.width(10.dp))
                            }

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

                            if (!selectionMode) {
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
                                Spacer(Modifier.width(4.dp))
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

    if (showDeleteConfirm) {
        val toDelete = selectedUris.toList()
        AlertDialog(
            onDismissRequest = { showDeleteConfirm = false },
            title = { Text("确认删除视频", fontWeight = FontWeight.Bold) },
            text = {
                Text("确定要永久删除选中的 ${toDelete.size} 个视频文件吗？此操作不可撤销。")
            },
            confirmButton = {
                Button(
                    onClick = {
                        showDeleteConfirm = false
                        vm.deleteDownloadedVideos(toDelete) { needConsentUris ->
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && needConsentUris.isNotEmpty()) {
                                pendingConsentCount = needConsentUris.size
                                val pi = MediaStore.createDeleteRequest(context.contentResolver, needConsentUris)
                                deleteConsentLauncher.launch(IntentSenderRequest.Builder(pi.intentSender).build())
                            } else {
                                vm.refreshDownloadedVideos()
                            }
                        }
                        selectionMode = false
                        selectedUris = emptySet()
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = palette.danger, contentColor = Color.White)
                ) {
                    Text("确认删除")
                }
            },
            dismissButton = {
                TextButton(onClick = { showDeleteConfirm = false }) {
                    Text("取消")
                }
            }
        )
    }
}
