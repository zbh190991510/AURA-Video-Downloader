package com.aura.videodownloader.ui.screens

import android.content.ContentValues
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.QrCode2
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.SystemUpdate
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aura.videodownloader.BuildConfig
import com.aura.videodownloader.MainViewModel
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.ui.components.GlassCard
import com.aura.videodownloader.ui.theme.LocalAuraPalette
import java.io.File
import kotlin.math.roundToInt

@Composable
fun SettingsScreen(
    vm: MainViewModel,
    settings: AppSettings,
    contentPadding: PaddingValues
) {
    val palette = LocalAuraPalette.current
    val context = LocalContext.current
    val biliUser by vm.biliUser.collectAsState()
    val engineStatus by vm.engineStatus.collectAsState()
    val updatingCore by vm.updatingCore.collectAsState()

    val showQrDialog by vm.showQrDialog.collectAsState()
    val qrSession by vm.qrSession.collectAsState()
    val qrStatusMsg by vm.qrStatusMsg.collectAsState()
    val qrLoading by vm.qrLoading.collectAsState()

    val photoPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia()
    ) { uri ->
        if (uri != null) vm.importWallpaper(uri)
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
            Column(modifier = Modifier.padding(vertical = 4.dp)) {
                Text("外观、账号与引擎", fontSize = 21.sp, fontWeight = FontWeight.Bold, color = palette.textPrimary)
                Text("所有主题配置、自定义壁纸与登录凭证仅保存在本机应用私有目录", fontSize = 12.sp, color = palette.textSecondary)
            }
        }

        // Theme & Frosted Glass Wallpaper Card
        item {
            GlassCard(settings = settings) {
                Text("界面主题（自动记忆持久化）", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                Spacer(Modifier.height(10.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    val darkSelected = settings.isDarkTheme
                    Button(
                        onClick = { vm.setDarkTheme(true) },
                        modifier = Modifier.weight(1f),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (darkSelected) palette.accentCyan else palette.subCardBase,
                            contentColor = if (darkSelected) Color(0xFF082F49) else palette.textSecondary
                        )
                    ) {
                        Icon(Icons.Rounded.DarkMode, null, Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("深色极光", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    }
                    Button(
                        onClick = { vm.setDarkTheme(false) },
                        modifier = Modifier.weight(1f),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (!darkSelected) palette.accentCyan else palette.subCardBase,
                            contentColor = if (!darkSelected) Color.White else palette.textSecondary
                        )
                    ) {
                        Icon(Icons.Rounded.LightMode, null, Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("浅色霜白", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    }
                }

                Spacer(Modifier.height(14.dp))
                Text("自定义背景与毛玻璃特效", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                Spacer(Modifier.height(8.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilledTonalButton(
                        onClick = {
                            photoPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                        },
                        modifier = Modifier.weight(1f)
                    ) {
                        Icon(Icons.Rounded.Image, null, Modifier.size(17.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("选择背景壁纸", fontSize = 13.sp)
                    }
                    if (settings.wallpaperPath.isNotBlank()) {
                        OutlinedButton(onClick = { vm.clearWallpaper() }) {
                            Icon(Icons.Rounded.DeleteOutline, null, Modifier.size(17.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("恢复默认", fontSize = 12.5.sp)
                        }
                    }
                }

                Spacer(Modifier.height(10.dp))
                SliderRow(
                    label = "背景明暗",
                    valueText = "${settings.wallpaperBrightness}%",
                    value = settings.wallpaperBrightness.toFloat(),
                    range = 20f..160f,
                    onChange = { vm.updateWallpaperAdjustments(it.roundToInt(), settings.glassOpacity, settings.blurRadius) }
                )
                SliderRow(
                    label = "毛玻璃卡片不透明度",
                    valueText = "${settings.glassOpacity}%",
                    value = settings.glassOpacity.toFloat(),
                    range = 25f..96f,
                    onChange = { vm.updateWallpaperAdjustments(settings.wallpaperBrightness, it.roundToInt(), settings.blurRadius) }
                )
                SliderRow(
                    label = "毛玻璃高斯模糊度",
                    valueText = "${settings.blurRadius} dp",
                    value = settings.blurRadius.toFloat(),
                    range = 0f..36f,
                    onChange = { vm.updateWallpaperAdjustments(settings.wallpaperBrightness, settings.glassOpacity, it.roundToInt()) }
                )
            }
        }

        // Bilibili QR High-Quality Account Card
        item {
            GlassCard(settings = settings) {
                Text("高画质账号登录（扫码解锁 1080P60 / 4K）", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                Spacer(Modifier.height(8.dp))
                val user = biliUser
                if (user != null) {
                    val avatarBmp = remember(user.avatarPath) {
                        user.avatarPath.takeIf { it.isNotBlank() && File(it).isFile }
                            ?.let { runCatching { BitmapFactory.decodeFile(it) }.getOrNull() }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        if (avatarBmp != null) {
                            Image(
                                bitmap = avatarBmp.asImageBitmap(),
                                contentDescription = null,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.size(44.dp).clip(CircleShape)
                            )
                        } else {
                            Box(
                                modifier = Modifier.size(44.dp).clip(CircleShape).background(palette.accentCyan.copy(alpha = 0.2f)),
                                contentAlignment = Alignment.Center
                            ) {
                                Text(user.uname.take(1), fontWeight = FontWeight.Bold, color = palette.accentCyan)
                            }
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(user.uname, fontSize = 14.sp, fontWeight = FontWeight.Bold, color = palette.textPrimary)
                            Text(
                                text = "${user.vipLabel} · UID ${user.mid}",
                                fontSize = 12.sp,
                                color = if (user.isVip) palette.warning else palette.textSecondary
                            )
                        }
                        OutlinedButton(onClick = { vm.logoutBilibili() }) {
                            Icon(Icons.AutoMirrored.Rounded.Logout, null, Modifier.size(16.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("退出", fontSize = 12.sp)
                        }
                    }
                } else {
                    Text(
                        text = "未登录。登录支持高码率与 4K/60 帧的账号后，Cookie 仅加密存放在本机私有沙盒目录，绝不上传。",
                        fontSize = 12.sp,
                        color = palette.textSecondary
                    )
                    Spacer(Modifier.height(10.dp))
                    Button(
                        onClick = { vm.openQrLoginDialog() },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accentIndigo,
                            contentColor = Color.White
                        )
                    ) {
                        Icon(Icons.Rounded.QrCode2, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("B站扫码登录解锁高画质", fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }

        // Core Engine Card
        item {
            GlassCard(settings = settings) {
                Text("内置核心引擎状态", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "解析引擎版本：${engineStatus.ytDlpVersion.ifBlank { "初始化中..." }}",
                    fontSize = 12.5.sp,
                    color = palette.textSecondary
                )
                Text(
                    text = "FFmpeg 状态：${if (engineStatus.ffmpegPath.isNotBlank()) "已就绪（支持智能秒封装 / H.264 / HEVC）" else "加载中..."}",
                    fontSize = 12.5.sp,
                    color = palette.textSecondary
                )
                Spacer(Modifier.height(10.dp))
                FilledTonalButton(
                    onClick = { vm.updateYtDlpCore() },
                    enabled = !updatingCore && engineStatus.ready,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    if (updatingCore) {
                        CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text("正在在线更新解析内核...", fontSize = 13.sp)
                    } else {
                        Icon(Icons.Rounded.SystemUpdate, null, Modifier.size(17.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("检查并在线更新解析内核", fontSize = 13.sp)
                    }
                }
            }
        }

        // About & Legal Disclaimer Card
        item {
            GlassCard(settings = settings) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Info, null, tint = palette.accentCyan, modifier = Modifier.size(17.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("关于 AURA视频下载器 v${BuildConfig.VERSION_NAME}", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = palette.textPrimary)
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "开源许可：MIT + Non-Commercial + No Claude (MITNC-1.0) + No Capture (MITNC-1.1) 三合一叠加授权。\n免责声明：本软件仅供个人学习、离线备份合法授权媒体及技术研究使用，请勿用于侵犯版权或违反目标网站服务条款的行为，一切后果由使用者自行承担。",
                    fontSize = 11.5.sp,
                    color = palette.textSecondary,
                    lineHeight = 17.sp
                )
            }
        }
    }

    // QR Login Dialog
    if (showQrDialog) {
        AlertDialog(
            onDismissRequest = { vm.closeQrLoginDialog() },
            title = { Text("B站扫码登录", fontWeight = FontWeight.Bold) },
            text = {
                Column(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    val bmp = qrSession?.qrBitmap
                    if (qrLoading || bmp == null) {
                        Box(Modifier.size(210.dp), contentAlignment = Alignment.Center) {
                            CircularProgressIndicator()
                        }
                    } else {
                        Image(
                            bitmap = bmp.asImageBitmap(),
                            contentDescription = "登录二维码",
                            modifier = Modifier
                                .size(210.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color.White)
                                .padding(8.dp)
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(
                        text = qrStatusMsg,
                        fontSize = 12.5.sp,
                        textAlign = TextAlign.Center,
                        color = palette.textSecondary
                    )
                    if (bmp != null) {
                        Spacer(Modifier.height(10.dp))
                        FilledTonalButton(
                            onClick = {
                                val ok = saveQrBitmapToPictures(context, bmp)
                                Toast.makeText(
                                    context,
                                    if (ok) "二维码已保存到系统相册，可在手机端直接识别" else "保存二维码失败",
                                    Toast.LENGTH_SHORT
                                ).show()
                            }
                        ) {
                            Icon(Icons.Rounded.Download, null, Modifier.size(16.dp))
                            Spacer(Modifier.width(5.dp))
                            Text("保存二维码到相册（单机扫码）", fontSize = 12.sp)
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { vm.refreshQrCode() }) {
                    Icon(Icons.Rounded.Refresh, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("刷新二维码")
                }
            },
            dismissButton = {
                TextButton(onClick = { vm.closeQrLoginDialog() }) {
                    Text("关闭")
                }
            }
        )
    }
}

@Composable
private fun SliderRow(
    label: String,
    valueText: String,
    value: Float,
    range: ClosedFloatingPointRange<Float>,
    onChange: (Float) -> Unit
) {
    val palette = LocalAuraPalette.current
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(label, fontSize = 12.sp, color = palette.textSecondary)
        Text(valueText, fontSize = 12.sp, color = palette.accentCyan, fontWeight = FontWeight.SemiBold)
    }
    Slider(value = value, onValueChange = onChange, valueRange = range)
}

private fun saveQrBitmapToPictures(context: android.content.Context, bmp: Bitmap): Boolean {
    return runCatching {
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, "AURA_QR_${System.currentTimeMillis()}.png")
            put(MediaStore.Images.Media.MIME_TYPE, "image/png")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/AURA视频下载器")
            }
        }
        val uri = context.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            ?: return false
        context.contentResolver.openOutputStream(uri)?.use { out ->
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
        }
        true
    }.getOrDefault(false)
}
