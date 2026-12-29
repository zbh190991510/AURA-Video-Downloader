package com.aura.videodownloader.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddTask
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.aura.videodownloader.MainViewModel
import com.aura.videodownloader.engine.AppSettings
import com.aura.videodownloader.ui.components.GlassCard
import com.aura.videodownloader.ui.theme.LocalAuraPalette
import kotlin.math.roundToInt

@Composable
fun CrawlScreen(
    vm: MainViewModel,
    settings: AppSettings,
    contentPadding: PaddingValues,
    onImportedJumpToDownload: () -> Unit
) {
    val palette = LocalAuraPalette.current
    val crawlUrl by vm.crawlUrl.collectAsState()
    val maxPages by vm.crawlMaxPages.collectAsState()
    val isCrawling by vm.isCrawling.collectAsState()
    val crawlStatus by vm.crawlStatus.collectAsState()
    val entries by vm.crawledEntries.collectAsState()
    val selectedUrls by vm.selectedCrawlUrls.collectAsState()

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
                Text("整页视频批量嗅探", fontSize = 21.sp, fontWeight = FontWeight.Bold, color = palette.textPrimary)
                Text("自动翻页识别列表页、分类页与合集中的全部视频", fontSize = 12.sp, color = palette.textSecondary)
            }
        }

        item {
            GlassCard(settings = settings) {
                OutlinedTextField(
                    value = crawlUrl,
                    onValueChange = vm::updateCrawlUrl,
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    placeholder = { Text("输入视频列表页或合集页 URL...", fontSize = 13.sp, color = palette.textMuted) },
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
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("自动翻页深度", fontSize = 12.5.sp, color = palette.textSecondary)
                    Text("最多 $maxPages 页", fontSize = 13.sp, color = palette.accentCyan, fontWeight = FontWeight.Bold)
                }
                Slider(
                    value = maxPages.toFloat(),
                    onValueChange = { vm.updateCrawlMaxPages(it.roundToInt()) },
                    valueRange = 1f..10f,
                    steps = 8
                )
                Spacer(Modifier.height(4.dp))
                if (!isCrawling) {
                    Button(
                        onClick = { vm.startPageCrawl() },
                        enabled = crawlUrl.isNotBlank(),
                        modifier = Modifier.fillMaxWidth().height(46.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accentIndigo,
                            contentColor = Color.White
                        )
                    ) {
                        Icon(Icons.Rounded.Search, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("开始整页扫描", fontSize = 14.5.sp, fontWeight = FontWeight.Bold)
                    }
                } else {
                    Button(
                        onClick = { vm.cancelPageCrawl() },
                        modifier = Modifier.fillMaxWidth().height(46.dp),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = palette.danger, contentColor = Color.White)
                    ) {
                        CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = Color.White)
                        Spacer(Modifier.width(8.dp))
                        Icon(Icons.Rounded.Stop, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("停止扫描", fontSize = 14.5.sp, fontWeight = FontWeight.Bold)
                    }
                }
                Spacer(Modifier.height(8.dp))
                Text(crawlStatus, fontSize = 12.sp, color = palette.textSecondary)
            }
        }

        if (entries.isNotEmpty()) {
            item {
                GlassCard(settings = settings, contentPadding = 10.dp) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        OutlinedButton(
                            onClick = { vm.selectAllCrawled(selectedUrls.size < entries.size) },
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                        ) {
                            Text(if (selectedUrls.size < entries.size) "全选" else "取消全选", fontSize = 12.sp)
                        }
                        Button(
                            onClick = {
                                val count = vm.importSelectedCrawledToQueue()
                                if (count > 0) onImportedJumpToDownload()
                            },
                            enabled = selectedUrls.isNotEmpty(),
                            modifier = Modifier.weight(1f),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = palette.success,
                                contentColor = Color.White
                            ),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp)
                        ) {
                            Icon(Icons.Rounded.AddTask, null, Modifier.size(17.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("导入所选 (${selectedUrls.size}) 到下载队列", fontSize = 12.5.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }

            items(entries, key = { it.url }) { item ->
                val checked = item.url in selectedUrls
                GlassCard(
                    settings = settings,
                    isSubCard = true,
                    contentPadding = 10.dp,
                    accentBorderColor = if (checked) palette.accentCyan.copy(alpha = 0.65f) else null
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { vm.toggleCrawlSelection(item.url) },
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Checkbox(checked = checked, onCheckedChange = { vm.toggleCrawlSelection(item.url) })
                        Spacer(Modifier.width(4.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = item.title,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Medium,
                                color = palette.textPrimary,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis
                            )
                            Spacer(Modifier.height(3.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    text = "第 ${item.sourcePage} 页",
                                    fontSize = 10.5.sp,
                                    color = palette.accentCyan,
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(6.dp))
                                        .background(palette.accentCyan.copy(alpha = 0.14f))
                                        .padding(horizontal = 6.dp, vertical = 2.dp)
                                )
                                if (item.duration.isNotBlank()) {
                                    Text(
                                        text = item.duration,
                                        fontSize = 10.5.sp,
                                        color = palette.textSecondary,
                                        modifier = Modifier
                                            .clip(RoundedCornerShape(6.dp))
                                            .background(palette.border.copy(alpha = 0.6f))
                                            .padding(horizontal = 6.dp, vertical = 2.dp)
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
