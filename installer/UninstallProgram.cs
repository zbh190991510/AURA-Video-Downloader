using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

[assembly: AssemblyTitle("AURA Video Downloader Uninstaller")]
[assembly: AssemblyProduct("AURA视频下载器")]
[assembly: AssemblyCompany("AURA Studio")]
[assembly: AssemblyVersion("3.0.0.0")]
[assembly: AssemblyFileVersion("3.0.0.0")]

namespace AuroraUninstaller
{
    internal static class NativeMethods
    {
        [DllImport("shell32.dll")]
        public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);
    }

    public class UninstallWindow : Window
    {
        private string _lang = "zh"; // "zh" or "en"
        private readonly string _installDir;
        private readonly string _selfPath;

        private Button _langZhBtn;
        private Button _langEnBtn;
        private TextBlock _titleBlock;
        private TextBlock _subtitleBlock;
        private TextBlock _pathLabel;
        private TextBlock _pathValue;
        private CheckBox _purgeDataCheck;
        private ProgressBar _progressBar;
        private TextBlock _statusBlock;
        private Button _cancelBtn;
        private Button _uninstallBtn;

        private bool _isWorking = false;
        private bool _isFinished = false;

        public UninstallWindow(string installDir, string selfPath, string initialLang)
        {
            _installDir = installDir;
            _selfPath = selfPath;
            _lang = initialLang;

            Width = 540;
            Height = 360;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            UseLayoutRounding = true;
            FontFamily = new FontFamily("Microsoft YaHei UI, Segoe UI");

            BuildUi();
            ApplyLanguage();
        }

        public void EnableSmokeAutoClose()
        {
            var t1 = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(300) };
            t1.Tick += (s, e) => { t1.Stop(); _lang = (_lang == "zh") ? "en" : "zh"; ApplyLanguage(); };
            t1.Start();

            var t2 = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(750) };
            t2.Tick += (s, e) => { t2.Stop(); Close(); };
            t2.Start();
        }

        private static SolidColorBrush BrushHex(string hex)
        {
            return (SolidColorBrush)new BrushConverter().ConvertFromString(hex);
        }

        private BitmapImage LoadEmbeddedLogo()
        {
            try
            {
                Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("app_icon.png");
                if (s != null)
                {
                    BitmapImage bmp = new BitmapImage();
                    bmp.BeginInit();
                    bmp.StreamSource = s;
                    bmp.CacheOption = BitmapCacheOption.OnLoad;
                    bmp.EndInit();
                    bmp.Freeze();
                    return bmp;
                }
            }
            catch { }
            return null;
        }

        private void BuildUi()
        {
            Border outerCard = new Border
            {
                Margin = new Thickness(16),
                CornerRadius = new CornerRadius(14),
                Background = BrushHex("#FFFFFF"),
                BorderBrush = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(1),
                Effect = new DropShadowEffect
                {
                    Color = Colors.Black,
                    BlurRadius = 22,
                    ShadowDepth = 4,
                    Opacity = 0.20
                }
            };

            Grid root = new Grid();
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(44) });
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(64) });

            // 1. Top Draggable Title Bar + Language Toggle + Close
            Border topBar = new Border
            {
                Background = BrushHex("#F8FAFC"),
                CornerRadius = new CornerRadius(14, 14, 0, 0),
                BorderBrush = BrushHex("#F1F5F9"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(18, 0, 12, 0)
            };
            topBar.MouseLeftButtonDown += (s, e) =>
            {
                if (e.ButtonState == MouseButtonState.Pressed) DragMove();
            };

            DockPanel topDock = new DockPanel { LastChildFill = false };

            TextBlock badge = new TextBlock
            {
                Text = "AURA UNINSTALLER",
                FontSize = 11,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#64748B"),
                VerticalAlignment = VerticalAlignment.Center
            };
            DockPanel.SetDock(badge, Dock.Left);
            topDock.Children.Add(badge);

            Button closeBtn = CreateFlatButton("✕", 30, 26, "#64748B", "Transparent");
            closeBtn.Click += (s, e) => { if (!_isWorking) Close(); };
            DockPanel.SetDock(closeBtn, Dock.Right);
            topDock.Children.Add(closeBtn);

            Border langPill = new Border
            {
                CornerRadius = new CornerRadius(12),
                Background = BrushHex("#E2E8F0"),
                Padding = new Thickness(2),
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            StackPanel langStack = new StackPanel { Orientation = Orientation.Horizontal };
            _langZhBtn = CreateLangPillButton("简体中文");
            _langEnBtn = CreateLangPillButton("English");
            _langZhBtn.Click += (s, e) => { _lang = "zh"; ApplyLanguage(); };
            _langEnBtn.Click += (s, e) => { _lang = "en"; ApplyLanguage(); };
            langStack.Children.Add(_langZhBtn);
            langStack.Children.Add(_langEnBtn);
            langPill.Child = langStack;
            DockPanel.SetDock(langPill, Dock.Right);
            topDock.Children.Add(langPill);

            topBar.Child = topDock;
            Grid.SetRow(topBar, 0);
            root.Children.Add(topBar);

            // 2. Center Body
            StackPanel body = new StackPanel { Margin = new Thickness(24, 18, 24, 10) };

            DockPanel heroRow = new DockPanel { Margin = new Thickness(0, 0, 0, 16) };
            BitmapImage logo = LoadEmbeddedLogo();
            if (logo != null)
            {
                Image img = new Image
                {
                    Source = logo,
                    Width = 46,
                    Height = 46,
                    Margin = new Thickness(0, 0, 14, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                RenderOptions.SetBitmapScalingMode(img, BitmapScalingMode.HighQuality);
                DockPanel.SetDock(img, Dock.Left);
                heroRow.Children.Add(img);
            }

            StackPanel heroText = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            _titleBlock = new TextBlock
            {
                FontSize = 17,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#0F172A")
            };
            _subtitleBlock = new TextBlock
            {
                FontSize = 12,
                Foreground = BrushHex("#64748B"),
                Margin = new Thickness(0, 3, 0, 0)
            };
            heroText.Children.Add(_titleBlock);
            heroText.Children.Add(_subtitleBlock);
            heroRow.Children.Add(heroText);
            body.Children.Add(heroRow);

            Border infoBox = new Border
            {
                Background = BrushHex("#F8FAFC"),
                BorderBrush = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(9),
                Padding = new Thickness(12, 9, 12, 9),
                Margin = new Thickness(0, 0, 0, 12)
            };
            StackPanel infoStack = new StackPanel();
            _pathLabel = new TextBlock
            {
                FontSize = 11,
                FontWeight = FontWeights.SemiBold,
                Foreground = BrushHex("#64748B")
            };
            _pathValue = new TextBlock
            {
                Text = _installDir,
                FontSize = 12,
                Foreground = BrushHex("#1E293B"),
                Margin = new Thickness(0, 2, 0, 0),
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            infoStack.Children.Add(_pathLabel);
            infoStack.Children.Add(_pathValue);
            infoBox.Child = infoStack;
            body.Children.Add(infoBox);

            _purgeDataCheck = new CheckBox
            {
                IsChecked = false,
                FontSize = 12.5,
                Foreground = BrushHex("#334155"),
                VerticalContentAlignment = VerticalAlignment.Center,
                Margin = new Thickness(2, 0, 0, 14),
                Cursor = Cursors.Hand
            };
            body.Children.Add(_purgeDataCheck);

            _progressBar = new ProgressBar
            {
                Height = 7,
                Minimum = 0,
                Maximum = 100,
                Value = 0,
                Foreground = BrushHex("#EF4444"),
                Background = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(0),
                Visibility = Visibility.Collapsed
            };
            body.Children.Add(_progressBar);

            _statusBlock = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#64748B"),
                Margin = new Thickness(0, 6, 0, 0),
                Visibility = Visibility.Collapsed
            };
            body.Children.Add(_statusBlock);

            Grid.SetRow(body, 1);
            root.Children.Add(body);

            // 3. Footer Bar
            Border footer = new Border
            {
                Background = BrushHex("#F8FAFC"),
                CornerRadius = new CornerRadius(0, 0, 14, 14),
                BorderBrush = BrushHex("#F1F5F9"),
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(24, 0, 24, 0)
            };
            StackPanel btnRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Center
            };

            _cancelBtn = CreateActionButton("", "#E2E8F0", "#1E293B", 96, 34);
            _cancelBtn.Margin = new Thickness(0, 0, 10, 0);
            _cancelBtn.Click += (s, e) => { if (!_isWorking) Close(); };

            _uninstallBtn = CreateActionButton("", "#EF4444", "#FFFFFF", 128, 34);
            _uninstallBtn.Click += OnUninstallClicked;

            btnRow.Children.Add(_cancelBtn);
            btnRow.Children.Add(_uninstallBtn);
            footer.Child = btnRow;
            Grid.SetRow(footer, 2);
            root.Children.Add(footer);

            outerCard.Child = root;
            Content = outerCard;
        }

        private Button CreateLangPillButton(string text)
        {
            return new Button
            {
                Content = text,
                FontSize = 11,
                FontWeight = FontWeights.SemiBold,
                Padding = new Thickness(10, 3, 10, 3),
                BorderThickness = new Thickness(0),
                Cursor = Cursors.Hand
            };
        }

        private Button CreateFlatButton(string text, double w, double h, string fgHex, string bgHex)
        {
            return new Button
            {
                Content = text,
                Width = w,
                Height = h,
                FontSize = 12,
                Foreground = BrushHex(fgHex),
                Background = bgHex == "Transparent" ? Brushes.Transparent : BrushHex(bgHex),
                BorderThickness = new Thickness(0),
                Cursor = Cursors.Hand
            };
        }

        private Button CreateActionButton(string text, string bgHex, string fgHex, double w, double h)
        {
            Button btn = new Button
            {
                Content = text,
                Width = w,
                Height = h,
                FontSize = 12.5,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex(fgHex),
                Background = BrushHex(bgHex),
                BorderThickness = new Thickness(0),
                Cursor = Cursors.Hand
            };
            FrameworkElementFactory border = new FrameworkElementFactory(typeof(Border));
            border.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
            border.SetValue(Border.CornerRadiusProperty, new CornerRadius(8));
            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            border.AppendChild(cp);
            ControlTemplate tmpl = new ControlTemplate(typeof(Button)) { VisualTree = border };
            btn.Template = tmpl;
            return btn;
        }

        private void ApplyLanguage()
        {
            bool zh = _lang == "zh";
            Title = zh ? "卸载 AURA视频下载器" : "Uninstall AURA Video Downloader";

            _langZhBtn.Background = zh ? BrushHex("#FFFFFF") : Brushes.Transparent;
            _langZhBtn.Foreground = zh ? BrushHex("#2563EB") : BrushHex("#64748B");
            _langEnBtn.Background = !zh ? BrushHex("#FFFFFF") : Brushes.Transparent;
            _langEnBtn.Foreground = !zh ? BrushHex("#2563EB") : BrushHex("#64748B");

            if (_isFinished)
            {
                _titleBlock.Text = zh ? "卸载已完成" : "Uninstallation Complete";
                _subtitleBlock.Text = zh ? "程序组件与快捷方式已从您的电脑移除。" : "Application files and shortcuts have been removed.";
                _uninstallBtn.Content = zh ? "完成" : "Finish";
                _uninstallBtn.Background = BrushHex("#10B981");
                _cancelBtn.Visibility = Visibility.Collapsed;
                return;
            }

            _titleBlock.Text = zh ? "卸载 AURA视频下载器" : "Uninstall AURA Video Downloader";
            _subtitleBlock.Text = zh ? "即将从您的电脑中移除软件主程序、桌面快捷方式及系统注册信息。" : "This will remove the application, shortcuts, and registry entries.";
            _pathLabel.Text = zh ? "当前安装目录" : "Installed Location";
            _purgeDataCheck.Content = zh
                ? "同时彻底删除用户数据与已下载视频（UserData 与 Downloads 文件夹）"
                : "Also delete user data & downloaded videos (UserData & Downloads)";
            _cancelBtn.Content = zh ? "取消" : "Cancel";
            _uninstallBtn.Content = zh ? "立即卸载" : "Uninstall";
        }

        private async void OnUninstallClicked(object sender, RoutedEventArgs e)
        {
            if (_isFinished)
            {
                Close();
                return;
            }
            if (_isWorking) return;

            _isWorking = true;
            _uninstallBtn.IsEnabled = false;
            _cancelBtn.IsEnabled = false;
            _purgeDataCheck.IsEnabled = false;
            _progressBar.Visibility = Visibility.Visible;
            _statusBlock.Visibility = Visibility.Visible;

            bool purgeData = _purgeDataCheck.IsChecked == true;
            bool zh = _lang == "zh";

            try
            {
                await Task.Run(() =>
                {
                    Program.PerformUninstall(_installDir, _selfPath, purgeData, (pct, msgZh, msgEn) =>
                    {
                        Dispatcher.Invoke(() =>
                        {
                            _progressBar.Value = pct;
                            _statusBlock.Text = (_lang == "zh") ? msgZh : msgEn;
                        });
                    });
                });

                _isWorking = false;
                _isFinished = true;
                _progressBar.Foreground = BrushHex("#10B981");
                _progressBar.Value = 100;
                _statusBlock.Text = zh ? "✓ 所有选中组件已成功清理。" : "✓ All selected components were cleanly removed.";
                _uninstallBtn.IsEnabled = true;
                ApplyLanguage();
            }
            catch (Exception ex)
            {
                _isWorking = false;
                _uninstallBtn.IsEnabled = true;
                _cancelBtn.IsEnabled = true;
                MessageBox.Show(ex.Message, zh ? "卸载错误" : "Uninstall Error", MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }
    }

    internal static class Program
    {
        public const string RegistryKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AURAVideoDownloader";
        public const string LegacyRegistryKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AuroraVideoDownloader";
        public static bool ScheduleSelfDeleteOnExit = false;
        public static string SelfDeleteTargetDir = "";
        public static string SelfDeleteExePath = "";

        [STAThread]
        public static int Main(string[] args)
        {
            string selfPath = Process.GetCurrentProcess().MainModule.FileName;
            string installDir = Path.GetDirectoryName(selfPath) ?? AppDomain.CurrentDomain.BaseDirectory;

            bool silent = false;
            bool smokeGui = false;
            bool purgeData = false;
            string lang = DetectInitialLanguage(installDir);

            foreach (string raw in args)
            {
                string a = (raw ?? "").Trim();
                if (a.Equals("--silent", StringComparison.OrdinalIgnoreCase) || a.Equals("/S", StringComparison.OrdinalIgnoreCase))
                    silent = true;
                else if (a.Equals("--smoke-gui", StringComparison.OrdinalIgnoreCase))
                    smokeGui = true;
                else if (a.Equals("--purge-data", StringComparison.OrdinalIgnoreCase))
                    purgeData = true;
                else if (a.StartsWith("--lang=", StringComparison.OrdinalIgnoreCase))
                {
                    string v = a.Substring(7).ToLowerInvariant();
                    lang = v.StartsWith("en") ? "en" : "zh";
                }
            }

            if (silent)
            {
                try
                {
                    PerformUninstall(installDir, selfPath, purgeData, null);
                    TriggerDeferredSelfCleanup();
                    return 0;
                }
                catch
                {
                    return 1;
                }
            }

            Application app = new Application();
            UninstallWindow win = new UninstallWindow(installDir, selfPath, lang);
            if (smokeGui)
                win.EnableSmokeAutoClose();
            app.Run(win);

            if (ScheduleSelfDeleteOnExit)
            {
                TriggerDeferredSelfCleanup();
            }
            return 0;
        }

        private static string DetectInitialLanguage(string installDir)
        {
            try
            {
                string metaPath = Path.Combine(installDir, "install_meta.json");
                if (File.Exists(metaPath))
                {
                    string txt = File.ReadAllText(metaPath);
                    if (txt.IndexOf("\"en", StringComparison.OrdinalIgnoreCase) >= 0)
                        return "en";
                    if (txt.IndexOf("\"zh", StringComparison.OrdinalIgnoreCase) >= 0)
                        return "zh";
                }
            }
            catch { }
            return CultureInfo.CurrentUICulture.Name.StartsWith("zh", StringComparison.OrdinalIgnoreCase) ? "zh" : "en";
        }

        public static void PerformUninstall(
            string installDir,
            string selfPath,
            bool purgeUserData,
            Action<int, string, string> progress)
        {
            if (string.IsNullOrWhiteSpace(installDir) || !Directory.Exists(installDir))
                return;

            string fullInstallDir = Path.GetFullPath(installDir).TrimEnd('\\');
            string rootDrive = Path.GetPathRoot(fullInstallDir).TrimEnd('\\');
            if (string.Equals(fullInstallDir, rootDrive, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Refusing to uninstall from a root drive directory.");

            if (progress != null) progress(10, "正在关闭运行中的主程序...", "Closing running application instances...");
            StopRunningAppInDirectory(fullInstallDir);

            if (progress != null) progress(30, "正在移除桌面与开始菜单快捷方式...", "Removing Desktop & Start Menu shortcuts...");
            RemoveShortcuts();

            if (progress != null) progress(50, "正在清理系统注册表卸载项...", "Cleaning Windows Registry entries...");
            try { Registry.LocalMachine.DeleteSubKeyTree(RegistryKeyPath, false); } catch { }
            try { Registry.LocalMachine.DeleteSubKeyTree(LegacyRegistryKeyPath, false); } catch { }
            try { Registry.CurrentUser.DeleteSubKeyTree(RegistryKeyPath, false); } catch { }
            try { Registry.CurrentUser.DeleteSubKeyTree(LegacyRegistryKeyPath, false); } catch { }

            if (progress != null) progress(75, "正在移除程序核心文件...", "Removing application files...");

            HashSet<string> protectedDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (!purgeUserData)
            {
                protectedDirs.Add(Path.Combine(fullInstallDir, "UserData"));
                protectedDirs.Add(Path.Combine(fullInstallDir, "Downloads"));
            }

            foreach (string subDir in Directory.GetDirectories(fullInstallDir))
            {
                if (protectedDirs.Contains(Path.GetFullPath(subDir).TrimEnd('\\')))
                    continue;
                try { Directory.Delete(subDir, true); } catch { }
            }

            foreach (string file in Directory.GetFiles(fullInstallDir))
            {
                if (string.Equals(Path.GetFullPath(file), Path.GetFullPath(selfPath), StringComparison.OrdinalIgnoreCase))
                    continue;
                try
                {
                    File.SetAttributes(file, FileAttributes.Normal);
                    File.Delete(file);
                }
                catch { }
            }

            NativeMethods.SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero);

            ScheduleSelfDeleteOnExit = true;
            SelfDeleteTargetDir = fullInstallDir;
            SelfDeleteExePath = selfPath;

            if (progress != null) progress(100, "卸载清理完成", "Uninstallation completed");
        }

        private static void StopRunningAppInDirectory(string fullInstallDir)
        {
            foreach (string procName in new[] { "AURA视频下载器", "视频下载转MP4工具" })
            {
                try
                {
                    foreach (Process p in Process.GetProcessesByName(procName))
                    {
                        try
                        {
                            string pFile = p.MainModule.FileName;
                            if (pFile.StartsWith(fullInstallDir, StringComparison.OrdinalIgnoreCase))
                            {
                                p.Kill();
                                p.WaitForExit(3000);
                            }
                        }
                        catch { }
                    }
                }
                catch { }
            }
        }

        private static void RemoveShortcuts()
        {
            string[] shortcutNames = new[]
            {
                "AURA视频下载器.lnk",
                "AURA Video Downloader.lnk",
                "视频下载转MP4工具.lnk",
                "Aurora Video Downloader.lnk"
            };
            string[] desktopDirs = new[]
            {
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory)
            };
            foreach (string d in desktopDirs)
            {
                if (string.IsNullOrEmpty(d) || !Directory.Exists(d)) continue;
                foreach (string name in shortcutNames)
                {
                    string lnk = Path.Combine(d, name);
                    try { if (File.Exists(lnk)) File.Delete(lnk); } catch { }
                }
            }

            string[] startMenuParents = new[]
            {
                Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms),
                Environment.GetFolderPath(Environment.SpecialFolder.Programs)
            };
            string[] folderNames = new[]
            {
                "AURA视频下载器",
                "AURA Video Downloader",
                "视频下载转MP4工具",
                "Aurora Video Downloader"
            };
            foreach (string parent in startMenuParents)
            {
                if (string.IsNullOrEmpty(parent) || !Directory.Exists(parent)) continue;
                foreach (string fn in folderNames)
                {
                    string dir = Path.Combine(parent, fn);
                    try { if (Directory.Exists(dir)) Directory.Delete(dir, true); } catch { }
                }
            }
        }

        private static void TriggerDeferredSelfCleanup()
        {
            if (string.IsNullOrEmpty(SelfDeleteExePath)) return;
            try
            {
                string cmdArgs = string.Format(
                    "/c ping 127.0.0.1 -n 2 > nul & del /f /q \"{0}\" & rmdir \"{1}\" 2>nul",
                    SelfDeleteExePath,
                    SelfDeleteTargetDir);
                ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", cmdArgs)
                {
                    CreateNoWindow = true,
                    UseShellExecute = false,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                Process.Start(psi);
            }
            catch { }
        }
    }
}
