package com.aura.videodownloader.ui.screens

import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Clear
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.HighQuality
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aura.videodownloader.MainViewModel
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.engine.ConvertMode
import com.aura.videodownloader.engine.TaskStage
import com.aura.videodownloader.engine.VideoTask
import com.aura.videodownloader.ui.components.GlassCard
import com.aura.videodownloader.ui.theme.LocalAuraPalette

@Composable
fun DownloadScreen(
    vm: MainViewModel,
    settings: AppSettings,
    contentPadding: PaddingValues
) {
    val palette = LocalAuraPalette.current
    val context = LocalContext.current

    val engineStatus by vm.engineStatus.collectAsState()
    val urlInput by vm.urlInput.collectAsState()
    val qualityOptions by vm.qualityOptions.collectAsState()
    val selectedQuality by vm.selectedQuality.collectAsState()
    val probingQuality by vm.probingQuality.collectAsState()
    val probeNote by vm.probeNote.collectAsState()
    val tasks by vm.tasks.collectAsState()
    val isRunning by vm.isQueueRunning.collectAsState()

    var qualityExpanded by remember { mutableStateOf(false) }
    var modeExpanded by remember { mutableStateOf(false) }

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
        // Header bar
        item {
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text(
                        text = "AURA视频下载器",
                        fontSize = 22.sp,
                        fontWeight = FontWeight.Bold,
                        color = palette.textPrimary
                    )
                    Text(
                        text = "多引擎视频解析 · 智能 MP4 封装与转码",
                        fontSize = 12.sp,
                        color = palette.textSecondary
                    )
                }

                // Engine status pill
                val pillColor = when {
                    engineStatus.ready -> palette.success
                    engineStatus.initializing -> palette.accentCyan
                    else -> palette.danger
                }
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(99.dp))
                        .background(pillColor.copy(alpha = 0.15f))
                        .padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    if (engineStatus.initializing) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(12.dp),
                            strokeWidth = 2.dp,
                            color = pillColor
                        )
                        Spacer(Modifier.width(6.dp))
                        Text("引擎初始化中", fontSize = 11.sp, color = pillColor, fontWeight = FontWeight.Medium)
                    } else if (engineStatus.ready) {
                        Box(Modifier.size(7.dp).clip(CircleShape).background(pillColor))
                        Spacer(Modifier.width(6.dp))
                        Text("引擎就绪", fontSize = 11.sp, color = pillColor, fontWeight = FontWeight.SemiBold)
                    } else {
                        Text("引擎异常", fontSize = 11.sp, color = pillColor, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }

        // URL Input Card
        item {
            GlassCard(settings = settings) {
                Text(
                    text = "视频链接队列",
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = palette.textPrimary
                )
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = urlInput,
                    onValueChange = vm::updateUrlInput,
                    modifier = Modifier.fillMaxWidth().height(112.dp),
                    placeholder = {
                        Text(
                            text = "粘贴一个或多个视频链接（每行一条），或直接粘贴包含链接的分享文案...",
                            fontSize = 13.sp,
                            color = palette.textMuted
                        )
                    },
                    shape = RoundedCornerShape(12.dp),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = palette.accentCyan,
                        unfocusedBorderColor = palette.border,
                        focusedTextColor = palette.textPrimary,
                        unfocusedTextColor = palette.textPrimary
                    )
                )
                Spacer(Modifier.height(10.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    FilledTonalButton(
                        onClick = {
                            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                            val clip = cm?.primaryClip?.getItemAt(0)?.coerceToText(context)?.toString().orEmpty()
                            if (clip.isNotBlank()) {
                                vm.updateUrlInput(clip)
                                vm.probeFirstUrlQuality()
                            }
                        },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp)
                    ) {
                        Icon(Icons.Rounded.ContentPaste, null, Modifier.size(16.dp))
                        Spacer(Modifier.width(5.dp))
                        Text("粘贴并探测", fontSize = 12.sp, maxLines = 1)
                    }

                    FilledTonalButton(
                        onClick = { vm.probeFirstUrlQuality() },
                        enabled = !probingQuality && urlInput.isNotBlank(),
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp)
                    ) {
                        if (probingQuality) {
                            CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                        } else {
                            Icon(Icons.Rounded.HighQuality, null, Modifier.size(16.dp))
                        }
                        Spacer(Modifier.width(5.dp))
                        Text(if (probingQuality) "探测中..." else "探测画质", fontSize = 12.sp, maxLines = 1)
                    }

                    OutlinedButton(
                        onClick = { vm.updateUrlInput("") },
                        enabled = urlInput.isNotBlank(),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp)
                    ) {
                        Icon(Icons.Rounded.Clear, null, Modifier.size(16.dp))
                    }
                }
            }
        }

        // Quality & Convert Mode Card
        item {
            GlassCard(settings = settings) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Tune, null, tint = palette.accentCyan, modifier = Modifier.size(17.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("画质与 MP4 转换配置", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                }
                Spacer(Modifier.height(10.dp))

                // Quality selector
                Text("目标画质与帧率", fontSize = 12.sp, color = palette.textSecondary)
                Spacer(Modifier.height(4.dp))
                Box(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(palette.subCardBase.copy(alpha = 0.85f))
                            .clickable { qualityExpanded = true }
                            .padding(horizontal = 12.dp, vertical = 11.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = selectedQuality.label,
                            fontSize = 13.sp,
                            color = palette.textPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f)
                        )
                        Icon(Icons.Rounded.ArrowDropDown, null, tint = palette.textSecondary)
                    }
                    DropdownMenu(
                        expanded = qualityExpanded,
                        onDismissRequest = { qualityExpanded = false },
                        modifier = Modifier.fillMaxWidth(0.86f)
                    ) {
                        qualityOptions.forEach { opt ->
                            DropdownMenuItem(
                                text = { Text(opt.label, fontSize = 13.sp) },
                                onClick = {
                                    vm.selectQuality(opt)
                                    qualityExpanded = false
                                }
                            )
                        }
                    }
                }
                if (probeNote.isNotBlank()) {
                    Spacer(Modifier.height(4.dp))
                    Text(probeNote, fontSize = 11.sp, color = palette.accentCyan, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }

                Spacer(Modifier.height(10.dp))

                // Convert mode selector
                Text("MP4 转码方案", fontSize = 12.sp, color = palette.textSecondary)
                Spacer(Modifier.height(4.dp))
                Box(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(palette.subCardBase.copy(alpha = 0.85f))
                            .clickable { modeExpanded = true }
                            .padding(horizontal = 12.dp, vertical = 11.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.weight(1f)) {
                            Icon(Icons.Rounded.AutoAwesome, null, tint = palette.accentIndigo, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = settings.convertMode.label,
                                fontSize = 12.5.sp,
                                color = palette.textPrimary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                        Icon(Icons.Rounded.ArrowDropDown, null, tint = palette.textSecondary)
                    }
                    DropdownMenu(
                        expanded = modeExpanded,
                        onDismissRequest = { modeExpanded = false },
                        modifier = Modifier.fillMaxWidth(0.86f)
                    ) {
                        ConvertMode.entries.forEach { mode ->
                            DropdownMenuItem(
                                text = {
                                    Column {
                                        Text(mode.shortTitle, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                                        Text(mode.label, fontSize = 11.sp, color = palette.textSecondary)
                                    }
                                },
                                onClick = {
                                    vm.setConvertMode(mode)
                                    modeExpanded = false
                                }
                            )
                        }
                    }
                }

                Spacer(Modifier.height(14.dp))

                // Start / Stop primary button
                if (!isRunning) {
                    Button(
                        onClick = { vm.startDownloadQueue() },
                        enabled = engineStatus.ready && urlInput.isNotBlank(),
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accentCyan,
                            contentColor = Color(0xFF082F49)
                        )
                    ) {
                        Icon(Icons.Rounded.Download, null, Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("开始下载并自动转 MP4", fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    }
                } else {
                    Button(
                        onClick = { vm.cancelDownloadQueue() },
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.danger,
                            contentColor = Color.White
                        )
                    ) {
                        Icon(Icons.Rounded.Stop, null, Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("停止当前队列", fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }

        // Active / Recent Task Queue
        if (tasks.isNotEmpty()) {
            item {
                Text(
                    text = "任务进度队列 (${tasks.count { it.stage == TaskStage.COMPLETED }}/${tasks.size})",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = palette.textSecondary,
                    modifier = Modifier.padding(top = 4.dp, start = 2.dp)
                )
            }
            items(tasks, key = { it.id }) { task ->
                TaskProgressCard(task = task, settings = settings)
            }
        }
    }
}

@Composable
private fun TaskProgressCard(task: VideoTask, settings: AppSettings) {
    val palette = LocalAuraPalette.current
    val context = LocalContext.current

    val stageColor = when (task.stage) {
        TaskStage.COMPLETED -> palette.success
        TaskStage.FAILED -> palette.danger
        TaskStage.CANCELLED -> palette.textMuted
        TaskStage.CONVERTING -> palette.warning
        else -> palette.accentCyan
    }

    GlassCard(
        settings = settings,
        isSubCard = true,
        accentBorderColor = if (task.stage == TaskStage.DOWNLOADING || task.stage == TaskStage.CONVERTING) stageColor else null
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text(
                text = "#${task.index}  ${task.title.ifBlank { task.url }}",
                fontSize = 13.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = palette.textPrimary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
            Spacer(Modifier.width(8.dp))
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(8.dp))
                    .background(stageColor.copy(alpha = 0.16f))
                    .padding(horizontal = 8.dp, vertical = 3.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                if (task.stage == TaskStage.COMPLETED) {
                    Icon(Icons.Rounded.CheckCircle, null, tint = stageColor, modifier = Modifier.size(13.dp))
                    Spacer(Modifier.width(4.dp))
                } else if (task.stage == TaskStage.FAILED) {
                    Icon(Icons.Rounded.ErrorOutline, null, tint = stageColor, modifier = Modifier.size(13.dp))
                    Spacer(Modifier.width(4.dp))
                }
                Text(task.stage.displayName, fontSize = 11.sp, color = stageColor, fontWeight = FontWeight.SemiBold)
            }
        }

        Spacer(Modifier.height(8.dp))

        // Dual progress bar 1: Download progress
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(
                text = "下载进度${if (task.downloadDetail.isNotBlank()) " · ${task.downloadDetail}" else ""}",
                fontSize = 11.sp,
                color = palette.textSecondary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
            Spacer(Modifier.width(6.dp))
            Text("${task.downloadPercent.toInt()}%", fontSize = 11.sp, color = palette.accentCyan, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(4.dp))
        LinearProgressIndicator(
            progress = { (task.downloadPercent / 100f).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
            color = palette.accentCyan,
            trackColor = palette.border
        )

        Spacer(Modifier.height(8.dp))

        // Dual progress bar 2: MP4 Convert progress
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(
                text = "MP4 转换${if (task.convertDetail.isNotBlank()) " · ${task.convertDetail}" else ""}",
                fontSize = 11.sp,
                color = palette.textSecondary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
            Spacer(Modifier.width(6.dp))
            Text("${task.convertPercent.toInt()}%", fontSize = 11.sp, color = palette.warning, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(4.dp))
        LinearProgressIndicator(
            progress = { (task.convertPercent / 100f).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
            color = if (task.stage == TaskStage.COMPLETED) palette.success else palette.warning,
            trackColor = palette.border
        )

        if (task.errorMessage.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Text(task.errorMessage, fontSize = 11.5.sp, color = palette.danger, maxLines = 4, overflow = TextOverflow.Ellipsis)
        }

        if (task.stage == TaskStage.COMPLETED && !task.outputContentUri.isNullOrBlank()) {
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = task.outputDisplayPath.orEmpty(),
                    fontSize = 11.sp,
                    color = palette.success,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                FilledTonalButton(
                    onClick = {
                        runCatching {
                            val intent = Intent(Intent.ACTION_VIEW).apply {
                                setDataAndType(Uri.parse(task.outputContentUri), "video/mp4")
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            }
                            context.startActivity(Intent.createChooser(intent, "选择播放器"))
                        }
                    },
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    modifier = Modifier.height(32.dp)
                ) {
                    Icon(Icons.Rounded.PlayArrow, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(3.dp))
                    Text("播放", fontSize = 11.5.sp)
                }
                OutlinedButton(
                    onClick = {
                        runCatching {
                            val intent = Intent(Intent.ACTION_SEND).apply {
                                type = "video/mp4"
                                putExtra(Intent.EXTRA_STREAM, Uri.parse(task.outputContentUri))
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            }
                            context.startActivity(Intent.createChooser(intent, "分享视频"))
                        }
                    },
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    modifier = Modifier.height(32.dp)
                ) {
                    Icon(Icons.Rounded.Share, null, Modifier.size(14.dp))
                }
            }
        }
    }
}
