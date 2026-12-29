package com.aura.videodownloader

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.FolderCopy
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.TravelExplore
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import com.aura.videodownloader.ui.components.AuraWallpaperBackdrop
import com.aura.videodownloader.ui.screens.CrawlScreen
import com.aura.videodownloader.ui.screens.DownloadScreen
import com.aura.videodownloader.ui.screens.LibraryLogsScreen
import com.aura.videodownloader.ui.screens.SettingsScreen
import com.aura.videodownloader.ui.theme.AuraVideoDownloaderTheme
import com.aura.videodownloader.ui.theme.LocalAuraPalette

class MainActivity : ComponentActivity() {

    private val vm: MainViewModel by viewModels()

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* non-blocking runtime permission grant */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        requestRuntimePermissionsIfNeeded()
        handleIncomingShareIntent(intent)

        setContent {
            val settings by vm.settings.collectAsState()
            val toastMsg by vm.toastMessage.collectAsState()
            val ctx = LocalContext.current
            var currentTab by rememberSaveable { mutableIntStateOf(0) }

            LaunchedEffect(toastMsg) {
                if (!toastMsg.isNullOrBlank()) {
                    Toast.makeText(ctx, toastMsg, Toast.LENGTH_SHORT).show()
                    vm.consumeToast()
                }
            }

            AuraVideoDownloaderTheme(isDark = settings.isDarkTheme) {
                val palette = LocalAuraPalette.current
                AuraWallpaperBackdrop(settings = settings) {
                    Scaffold(
                        modifier = Modifier.fillMaxSize(),
                        containerColor = Color.Transparent,
                        bottomBar = {
                            NavigationBar(
                                containerColor = if (settings.isDarkTheme) {
                                    Color(0xFF0F172A).copy(alpha = 0.88f)
                                } else {
                                    Color.White.copy(alpha = 0.90f)
                                }
                            ) {
                                NavigationBarItem(
                                    selected = currentTab == 0,
                                    onClick = { currentTab = 0 },
                                    icon = { Icon(Icons.Rounded.Download, null) },
                                    label = { Text("下载") }
                                )
                                NavigationBarItem(
                                    selected = currentTab == 1,
                                    onClick = { currentTab = 1 },
                                    icon = { Icon(Icons.Rounded.TravelExplore, null) },
                                    label = { Text("整页爬取") }
                                )
                                NavigationBarItem(
                                    selected = currentTab == 2,
                                    onClick = { currentTab = 2 },
                                    icon = { Icon(Icons.Rounded.FolderCopy, null) },
                                    label = { Text("已下载") }
                                )
                                NavigationBarItem(
                                    selected = currentTab == 3,
                                    onClick = { currentTab = 3 },
                                    icon = { Icon(Icons.Rounded.Settings, null) },
                                    label = { Text("设置") }
                                )
                            }
                        }
                    ) { innerPadding ->
                        when (currentTab) {
                            0 -> DownloadScreen(vm = vm, settings = settings, contentPadding = innerPadding)
                            1 -> CrawlScreen(
                                vm = vm,
                                settings = settings,
                                contentPadding = innerPadding,
                                onImportedJumpToDownload = { currentTab = 0 }
                            )
                            2 -> LibraryLogsScreen(vm = vm, settings = settings, contentPadding = innerPadding)
                            3 -> SettingsScreen(vm = vm, settings = settings, contentPadding = innerPadding)
                        }
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIncomingShareIntent(intent)
    }

    private fun handleIncomingShareIntent(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val shared = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            if (shared.isNotBlank()) {
                vm.handleSharedText(shared)
            }
        }
    }

    private fun requestRuntimePermissionsIfNeeded() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
        } else if (Build.VERSION.SDK_INT <= Build.VERSION_CODES.P) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.WRITE_EXTERNAL_STORAGE)
            }
        }
        if (perms.isNotEmpty()) {
            permissionLauncher.launch(perms.toTypedArray())
        }
    }
}
