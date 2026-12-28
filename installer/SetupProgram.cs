using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

[assembly: AssemblyTitle("AURA Video Downloader Setup")]
[assembly: AssemblyDescription("AURA视频下载器 Setup Installer")]
[assembly: AssemblyProduct("AURA视频下载器")]
[assembly: AssemblyCompany("AURA Studio")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace AuroraSetup
{
    #region Modern Windows Explorer Folder Picker (IFileOpenDialog COM Interop)
    internal static class ModernFolderPicker
    {
        [ComImport]
        [Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
        private class FileOpenDialogRCW { }

        [ComImport]
        [Guid("d57c7288-d4ad-4768-be02-9d969532d960")]
        [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IFileOpenDialog
        {
            [PreserveSig] int Show([In] IntPtr parent);
            void SetFileTypes();
            void SetFileTypeIndex([In] uint iFileType);
            void GetFileTypeIndex(out uint piFileType);
            void Advise();
            void Unadvise();
            void SetOptions([In] uint fos);
            void GetOptions(out uint pfos);
            void SetDefaultFolder([In, MarshalAs(UnmanagedType.Interface)] IShellItem psi);
            void SetFolder([In, MarshalAs(UnmanagedType.Interface)] IShellItem psi);
            void GetFolder([MarshalAs(UnmanagedType.Interface)] out IShellItem ppsi);
            void GetCurrentSelection([MarshalAs(UnmanagedType.Interface)] out IShellItem ppsi);
            void SetFileName([In, MarshalAs(UnmanagedType.LPWStr)] string pszName);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
            void SetTitle([In, MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
            void SetOkButtonLabel([In, MarshalAs(UnmanagedType.LPWStr)] string pszText);
            void SetFileNameLabel([In, MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
            void GetResult([MarshalAs(UnmanagedType.Interface)] out IShellItem ppsi);
        }

        [ComImport]
        [Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
        [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IShellItem
        {
            void BindToHandler();
            void GetParent();
            void GetDisplayName([In] uint sigdnName, [MarshalAs(UnmanagedType.LPWStr)] out string ppszName);
            void GetAttributes();
            void Compare();
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
        private static extern int SHCreateItemFromParsingName(
            [In, MarshalAs(UnmanagedType.LPWStr)] string pszPath,
            [In] IntPtr pbc,
            [In, MarshalAs(UnmanagedType.LPStruct)] Guid riid,
            [Out, MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);

        private const uint FOS_PICKFOLDERS = 0x00000020;
        private const uint FOS_FORCEFILESYSTEM = 0x00000040;
        private const uint FOS_PATHMUSTEXIST = 0x00000800;
        private const uint SIGDN_FILESYSPATH = 0x80058000;

        public static string PickFolder(Window owner, string title, string initialPath)
        {
            try
            {
                IFileOpenDialog dlg = (IFileOpenDialog)new FileOpenDialogRCW();
                dlg.SetOptions(FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST);
                if (!string.IsNullOrEmpty(title))
                    dlg.SetTitle(title);

                string seedDir = initialPath;
                while (!string.IsNullOrEmpty(seedDir) && !Directory.Exists(seedDir))
                    seedDir = Path.GetDirectoryName(seedDir);

                if (!string.IsNullOrEmpty(seedDir) && Directory.Exists(seedDir))
                {
                    IShellItem item;
                    Guid shellItemGuid = new Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE");
                    if (SHCreateItemFromParsingName(seedDir, IntPtr.Zero, shellItemGuid, out item) == 0 && item != null)
                        dlg.SetFolder(item);
                }

                IntPtr hwnd = owner != null ? new WindowInteropHelper(owner).Handle : IntPtr.Zero;
                int hr = dlg.Show(hwnd);
                if (hr == 0)
                {
                    IShellItem res;
                    dlg.GetResult(out res);
                    if (res != null)
                    {
                        string selected;
                        res.GetDisplayName(SIGDN_FILESYSPATH, out selected);
                        return selected;
                    }
                }
                return null;
            }
            catch
            {
                using (var fb = new System.Windows.Forms.FolderBrowserDialog())
                {
                    fb.Description = title;
                    fb.ShowNewFolderButton = true;
                    if (fb.ShowDialog() == System.Windows.Forms.DialogResult.OK)
                        return fb.SelectedPath;
                }
                return null;
            }
        }
    }

    internal static class ShellInterop
    {
        [DllImport("shell32.dll")]
        public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);
    }
    #endregion

    #region Zero-Copy SubStream for Embedded Payload Archive
    internal sealed class ReadOnlySubStream : Stream
    {
        private readonly Stream _baseStream;
        private readonly long _start;
        private readonly long _length;
        private long _pos;

        public ReadOnlySubStream(Stream baseStream, long start, long length)
        {
            _baseStream = baseStream;
            _start = start;
            _length = length;
            _pos = 0;
            _baseStream.Seek(_start, SeekOrigin.Begin);
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return _length; } }

        public override long Position
        {
            get { return _pos; }
            set { Seek(value, SeekOrigin.Begin); }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            long remaining = _length - _pos;
            if (remaining <= 0) return 0;
            if (count > remaining) count = (int)remaining;
            _baseStream.Seek(_start + _pos, SeekOrigin.Begin);
            int read = _baseStream.Read(buffer, offset, count);
            _pos += read;
            return read;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long target;
            if (origin == SeekOrigin.Begin) target = offset;
            else if (origin == SeekOrigin.Current) target = _pos + offset;
            else target = _length + offset;

            if (target < 0) target = 0;
            if (target > _length) target = _length;
            _pos = target;
            _baseStream.Seek(_start + _pos, SeekOrigin.Begin);
            return _pos;
        }

        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }
    #endregion

    public sealed class InstallOptions
    {
        public string InstallDir;
        public string Language; // "zh" or "en"
        public bool CreateDesktopShortcut = true;
        public bool CreateStartMenuShortcut = true;
        public bool RegisterUninstall = true;
        public string CustomDesktopDir = null;
    }

    public class SetupWindow : Window
    {
        private string _lang;
        private readonly string _selfExePath;
        private readonly long _estimatedBytes;

        // Header controls
        private TextBlock _topBadge;
        private Button _langZhBtn;
        private Button _langEnBtn;
        private Button _minBtn;
        private Button _closeBtn;

        // Hero controls
        private TextBlock _appTitle;
        private TextBlock _appSubtitle;

        // Stage panels
        private StackPanel _configPanel;
        private StackPanel _progressPanel;
        private StackPanel _completePanel;

        // Config controls
        private TextBlock _locTitle;
        private TextBlock _spaceInfo;
        private TextBox _pathBox;
        private Button _browseBtn;
        private TextBlock _dataDirHint;
        private TextBlock _optTitle;
        private CheckBox _desktopCheck;
        private CheckBox _startMenuCheck;

        // Progress controls
        private TextBlock _progStageTitle;
        private TextBlock _progPctText;
        private ProgressBar _progBar;
        private TextBlock _progDetailText;

        // Complete controls
        private TextBlock _doneTitle;
        private TextBlock _doneDesc;
        private TextBlock _doneSummaryPaths;
        private CheckBox _launchNowCheck;

        // Footer controls
        private TextBlock _footerNote;
        private Button _secondaryBtn;
        private Button _primaryBtn;

        private enum UiStep { Configure, Installing, Completed }
        private UiStep _step = UiStep.Configure;

        public SetupWindow(string selfExePath, string initialLang, long estimatedBytes)
        {
            _selfExePath = selfExePath;
            _lang = initialLang;
            _estimatedBytes = estimatedBytes > 0 ? estimatedBytes : (240L * 1024 * 1024);

            Width = 650;
            Height = 510;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            UseLayoutRounding = true;
            FontFamily = new FontFamily("Microsoft YaHei UI, Segoe UI");

            BuildUi();
            ApplyLanguage();
            UpdateDiskSpaceInfo();
        }

        public void EnableSmokeAutoClose()
        {
            var t1 = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(300) };
            t1.Tick += (s, e) => { t1.Stop(); _lang = (_lang == "zh") ? "en" : "zh"; ApplyLanguage(); UpdateDiskSpaceInfo(); };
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
                CornerRadius = new CornerRadius(16),
                Background = BrushHex("#FFFFFF"),
                BorderBrush = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(1),
                Effect = new DropShadowEffect
                {
                    Color = Colors.Black,
                    BlurRadius = 24,
                    ShadowDepth = 5,
                    Opacity = 0.22
                }
            };

            Grid root = new Grid();
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(46) });   // Top bar
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(86) });   // Brand hero
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // Content
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(66) });   // Footer

            // ==================== 1. TOP BAR ====================
            Border topBar = new Border
            {
                Background = BrushHex("#F8FAFC"),
                CornerRadius = new CornerRadius(16, 16, 0, 0),
                BorderBrush = BrushHex("#F1F5F9"),
                BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(20, 0, 12, 0)
            };
            topBar.MouseLeftButtonDown += (s, e) =>
            {
                if (e.ButtonState == MouseButtonState.Pressed) DragMove();
            };

            DockPanel topDock = new DockPanel { LastChildFill = false };
            _topBadge = new TextBlock
            {
                FontSize = 11,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#64748B"),
                VerticalAlignment = VerticalAlignment.Center
            };
            DockPanel.SetDock(_topBadge, Dock.Left);
            topDock.Children.Add(_topBadge);

            _closeBtn = CreateWindowIconButton("✕", "#64748B");
            _closeBtn.Click += (s, e) => { if (_step != UiStep.Installing) Close(); };
            DockPanel.SetDock(_closeBtn, Dock.Right);
            topDock.Children.Add(_closeBtn);

            _minBtn = CreateWindowIconButton("—", "#64748B");
            _minBtn.Margin = new Thickness(0, 0, 2, 0);
            _minBtn.Click += (s, e) => { WindowState = WindowState.Minimized; };
            DockPanel.SetDock(_minBtn, Dock.Right);
            topDock.Children.Add(_minBtn);

            // Segmented Language Switcher Pill (简体中文 | English)
            Border langPill = new Border
            {
                CornerRadius = new CornerRadius(13),
                Background = BrushHex("#E2E8F0"),
                Padding = new Thickness(2),
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            StackPanel langRow = new StackPanel { Orientation = Orientation.Horizontal };
            _langZhBtn = CreateLangTabButton("简体中文");
            _langEnBtn = CreateLangTabButton("English");
            _langZhBtn.Click += (s, e) => { _lang = "zh"; ApplyLanguage(); UpdateDiskSpaceInfo(); };
            _langEnBtn.Click += (s, e) => { _lang = "en"; ApplyLanguage(); UpdateDiskSpaceInfo(); };
            langRow.Children.Add(_langZhBtn);
            langRow.Children.Add(_langEnBtn);
            langPill.Child = langRow;
            DockPanel.SetDock(langPill, Dock.Right);
            topDock.Children.Add(langPill);

            topBar.Child = topDock;
            Grid.SetRow(topBar, 0);
            root.Children.Add(topBar);

            // ==================== 2. HERO HEADER ====================
            Border heroBorder = new Border
            {
                Padding = new Thickness(26, 14, 26, 10),
                BorderBrush = BrushHex("#F1F5F9"),
                BorderThickness = new Thickness(0, 0, 0, 1)
            };
            DockPanel heroDock = new DockPanel();
            BitmapImage logo = LoadEmbeddedLogo();
            if (logo != null)
            {
                Image logoImg = new Image
                {
                    Source = logo,
                    Width = 56,
                    Height = 56,
                    Margin = new Thickness(0, 0, 16, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                RenderOptions.SetBitmapScalingMode(logoImg, BitmapScalingMode.HighQuality);
                DockPanel.SetDock(logoImg, Dock.Left);
                heroDock.Children.Add(logoImg);
            }

            StackPanel heroTitles = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            StackPanel titleLine = new StackPanel { Orientation = Orientation.Horizontal };
            _appTitle = new TextBlock
            {
                FontSize = 20,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#0F172A"),
                VerticalAlignment = VerticalAlignment.Center
            };
            Border verBadge = new Border
            {
                Background = BrushHex("#EFF6FF"),
                BorderBrush = BrushHex("#BFDBFE"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(7, 1, 7, 1),
                Margin = new Thickness(10, 2, 0, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Child = new TextBlock
                {
                    Text = "v1.0.0  x64",
                    FontSize = 10.5,
                    FontWeight = FontWeights.Bold,
                    Foreground = BrushHex("#2563EB")
                }
            };
            titleLine.Children.Add(_appTitle);
            titleLine.Children.Add(verBadge);

            _appSubtitle = new TextBlock
            {
                FontSize = 12,
                Foreground = BrushHex("#64748B"),
                Margin = new Thickness(0, 4, 0, 0)
            };
            heroTitles.Children.Add(titleLine);
            heroTitles.Children.Add(_appSubtitle);
            heroDock.Children.Add(heroTitles);
            heroBorder.Child = heroDock;
            Grid.SetRow(heroBorder, 1);
            root.Children.Add(heroBorder);

            // ==================== 3. MAIN STAGE CONTAINER ====================
            Grid stageHost = new Grid { Margin = new Thickness(26, 16, 26, 12) };

            // --- Stage A: Configure Panel ---
            _configPanel = new StackPanel();

            DockPanel locHeader = new DockPanel { Margin = new Thickness(0, 0, 0, 7) };
            _locTitle = new TextBlock
            {
                FontSize = 12.5,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#1E293B")
            };
            DockPanel.SetDock(_locTitle, Dock.Left);
            locHeader.Children.Add(_locTitle);

            _spaceInfo = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#64748B"),
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Center
            };
            locHeader.Children.Add(_spaceInfo);
            _configPanel.Children.Add(locHeader);

            Grid pathRow = new Grid();
            pathRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            pathRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            pathRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            string defaultCPath = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                "AURAVideoDownloader");

            Border pathBoxBorder = new Border
            {
                Background = BrushHex("#F8FAFC"),
                BorderBrush = BrushHex("#CBD5E1"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Height = 36,
                Padding = new Thickness(8, 0, 8, 0)
            };
            _pathBox = new TextBox
            {
                Text = defaultCPath,
                FontSize = 12.5,
                Foreground = BrushHex("#0F172A"),
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                VerticalContentAlignment = VerticalAlignment.Center
            };
            _pathBox.TextChanged += (s, e) => UpdateDiskSpaceInfo();
            pathBoxBorder.Child = _pathBox;
            Grid.SetColumn(pathBoxBorder, 0);
            pathRow.Children.Add(pathBoxBorder);

            _browseBtn = CreateStyledButton("", "#F1F5F9", "#E2E8F0", "#1E293B", 94, 36, "#CBD5E1");
            _browseBtn.Click += OnBrowseFolderClicked;
            Grid.SetColumn(_browseBtn, 2);
            pathRow.Children.Add(_browseBtn);
            _configPanel.Children.Add(pathRow);

            // Auto-created user data folders preview chip
            Border dataChip = new Border
            {
                Background = BrushHex("#F0FDF4"),
                BorderBrush = BrushHex("#BBF7D0"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(11, 7, 11, 7),
                Margin = new Thickness(0, 9, 0, 16)
            };
            _dataDirHint = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#166534"),
                TextWrapping = TextWrapping.NoWrap,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            dataChip.Child = _dataDirHint;
            _configPanel.Children.Add(dataChip);

            _optTitle = new TextBlock
            {
                FontSize = 12.5,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#1E293B"),
                Margin = new Thickness(0, 0, 0, 9)
            };
            _configPanel.Children.Add(_optTitle);

            _desktopCheck = new CheckBox
            {
                IsChecked = true,
                FontSize = 12.5,
                Foreground = BrushHex("#334155"),
                VerticalContentAlignment = VerticalAlignment.Center,
                Margin = new Thickness(2, 0, 0, 9),
                Cursor = Cursors.Hand
            };
            _startMenuCheck = new CheckBox
            {
                IsChecked = true,
                FontSize = 12.5,
                Foreground = BrushHex("#334155"),
                VerticalContentAlignment = VerticalAlignment.Center,
                Margin = new Thickness(2, 0, 0, 4),
                Cursor = Cursors.Hand
            };
            _configPanel.Children.Add(_desktopCheck);
            _configPanel.Children.Add(_startMenuCheck);

            stageHost.Children.Add(_configPanel);

            // --- Stage B: Installing Progress Panel ---
            _progressPanel = new StackPanel
            {
                Visibility = Visibility.Collapsed,
                VerticalAlignment = VerticalAlignment.Center
            };
            DockPanel progTop = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
            _progStageTitle = new TextBlock
            {
                FontSize = 14,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#0F172A"),
                VerticalAlignment = VerticalAlignment.Bottom
            };
            DockPanel.SetDock(_progStageTitle, Dock.Left);
            progTop.Children.Add(_progStageTitle);

            _progPctText = new TextBlock
            {
                Text = "0%",
                FontSize = 22,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#2563EB"),
                HorizontalAlignment = HorizontalAlignment.Right
            };
            progTop.Children.Add(_progPctText);
            _progressPanel.Children.Add(progTop);

            _progBar = new ProgressBar
            {
                Height = 10,
                Minimum = 0,
                Maximum = 1000,
                Value = 0,
                Foreground = BrushHex("#2563EB"),
                Background = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(0)
            };
            _progressPanel.Children.Add(_progBar);

            _progDetailText = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#64748B"),
                Margin = new Thickness(0, 10, 0, 0),
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            _progressPanel.Children.Add(_progDetailText);
            stageHost.Children.Add(_progressPanel);

            // --- Stage C: Completion Panel ---
            _completePanel = new StackPanel
            {
                Visibility = Visibility.Collapsed,
                VerticalAlignment = VerticalAlignment.Center
            };

            StackPanel doneHdr = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
            Border checkCircle = new Border
            {
                Width = 28,
                Height = 28,
                CornerRadius = new CornerRadius(14),
                Background = BrushHex("#10B981"),
                Margin = new Thickness(0, 0, 10, 0),
                Child = new TextBlock
                {
                    Text = "✓",
                    Foreground = Brushes.White,
                    FontWeight = FontWeights.Bold,
                    FontSize = 15,
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center
                }
            };
            _doneTitle = new TextBlock
            {
                FontSize = 16.5,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex("#0F172A"),
                VerticalAlignment = VerticalAlignment.Center
            };
            doneHdr.Children.Add(checkCircle);
            doneHdr.Children.Add(_doneTitle);
            _completePanel.Children.Add(doneHdr);

            _doneDesc = new TextBlock
            {
                FontSize = 12.5,
                Foreground = BrushHex("#475569"),
                Margin = new Thickness(0, 0, 0, 12)
            };
            _completePanel.Children.Add(_doneDesc);

            Border summaryCard = new Border
            {
                Background = BrushHex("#F8FAFC"),
                BorderBrush = BrushHex("#E2E8F0"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(9),
                Padding = new Thickness(13, 10, 13, 10),
                Margin = new Thickness(0, 0, 0, 14)
            };
            _doneSummaryPaths = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#334155"),
                LineHeight = 19,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            summaryCard.Child = _doneSummaryPaths;
            _completePanel.Children.Add(summaryCard);

            _launchNowCheck = new CheckBox
            {
                IsChecked = true,
                FontSize = 13,
                FontWeight = FontWeights.SemiBold,
                Foreground = BrushHex("#0F172A"),
                VerticalContentAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand
            };
            _completePanel.Children.Add(_launchNowCheck);
            stageHost.Children.Add(_completePanel);

            Grid.SetRow(stageHost, 2);
            root.Children.Add(stageHost);

            // ==================== 4. FOOTER ACTION BAR ====================
            Border footer = new Border
            {
                Background = BrushHex("#F8FAFC"),
                CornerRadius = new CornerRadius(0, 0, 16, 16),
                BorderBrush = BrushHex("#F1F5F9"),
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(26, 0, 26, 0)
            };
            DockPanel footerDock = new DockPanel();
            _footerNote = new TextBlock
            {
                FontSize = 11.5,
                Foreground = BrushHex("#94A3B8"),
                VerticalAlignment = VerticalAlignment.Center
            };
            DockPanel.SetDock(_footerNote, Dock.Left);
            footerDock.Children.Add(_footerNote);

            StackPanel actionBtns = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Center
            };
            _secondaryBtn = CreateStyledButton("", "#FFFFFF", "#F1F5F9", "#334155", 92, 36, "#CBD5E1");
            _secondaryBtn.Margin = new Thickness(0, 0, 10, 0);
            _secondaryBtn.Click += (s, e) => { if (_step != UiStep.Installing) Close(); };

            _primaryBtn = CreateStyledButton("", "#2563EB", "#1D4ED8", "#FFFFFF", 142, 36, null);
            _primaryBtn.Click += OnPrimaryButtonClicked;

            actionBtns.Children.Add(_secondaryBtn);
            actionBtns.Children.Add(_primaryBtn);
            footerDock.Children.Add(actionBtns);
            footer.Child = footerDock;
            Grid.SetRow(footer, 3);
            root.Children.Add(footer);

            outerCard.Child = root;
            Content = outerCard;
        }

        private Button CreateWindowIconButton(string glyph, string fgHex)
        {
            Button b = new Button
            {
                Content = glyph,
                Width = 30,
                Height = 26,
                FontSize = 12,
                Foreground = BrushHex(fgHex),
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                Cursor = Cursors.Hand
            };
            return b;
        }

        private Button CreateLangTabButton(string text)
        {
            Button btn = new Button
            {
                Content = text,
                FontSize = 11,
                FontWeight = FontWeights.SemiBold,
                Padding = new Thickness(11, 3, 11, 3),
                BorderThickness = new Thickness(0),
                Cursor = Cursors.Hand
            };
            FrameworkElementFactory border = new FrameworkElementFactory(typeof(Border));
            border.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
            border.SetValue(Border.CornerRadiusProperty, new CornerRadius(11));
            border.SetValue(Border.PaddingProperty, new TemplateBindingExtension(Button.PaddingProperty));
            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            border.AppendChild(cp);
            btn.Template = new ControlTemplate(typeof(Button)) { VisualTree = border };
            return btn;
        }

        private Button CreateStyledButton(
            string text, string bgHex, string hoverHex, string fgHex, double w, double h, string borderHex)
        {
            Button btn = new Button
            {
                Content = text,
                Width = w,
                Height = h,
                FontSize = 13,
                FontWeight = FontWeights.Bold,
                Foreground = BrushHex(fgHex),
                Background = BrushHex(bgHex),
                Cursor = Cursors.Hand
            };

            FrameworkElementFactory border = new FrameworkElementFactory(typeof(Border));
            border.Name = "btnBorder";
            border.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
            border.SetValue(Border.CornerRadiusProperty, new CornerRadius(9));
            if (!string.IsNullOrEmpty(borderHex))
            {
                border.SetValue(Border.BorderBrushProperty, BrushHex(borderHex));
                border.SetValue(Border.BorderThicknessProperty, new Thickness(1));
            }

            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            border.AppendChild(cp);

            ControlTemplate tmpl = new ControlTemplate(typeof(Button)) { VisualTree = border };

            Trigger hoverTrig = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
            hoverTrig.Setters.Add(new Setter(Border.BackgroundProperty, BrushHex(hoverHex), "btnBorder"));
            tmpl.Triggers.Add(hoverTrig);

            Trigger disTrig = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
            disTrig.Setters.Add(new Setter(UIElement.OpacityProperty, 0.55));
            tmpl.Triggers.Add(disTrig);

            btn.Template = tmpl;
            return btn;
        }

        private void ApplyLanguage()
        {
            bool zh = _lang == "zh";

            Title = zh ? "AURA视频下载器 安装向导" : "AURA Video Downloader Setup";
            _topBadge.Text = zh ? "AURA 安装向导  ·  WINDOWS 64-BIT" : "AURA INSTALLER  ·  WINDOWS 64-BIT";

            _langZhBtn.Background = zh ? BrushHex("#FFFFFF") : Brushes.Transparent;
            _langZhBtn.Foreground = zh ? BrushHex("#2563EB") : BrushHex("#64748B");
            _langEnBtn.Background = !zh ? BrushHex("#FFFFFF") : Brushes.Transparent;
            _langEnBtn.Foreground = !zh ? BrushHex("#2563EB") : BrushHex("#64748B");

            _appTitle.Text = zh ? "AURA视频下载器" : "AURA Video Downloader";
            _appSubtitle.Text = zh
                ? "全平台视频嗅探下载  ·  独立显卡硬件加速转码  ·  B站扫码高画质直连"
                : "Universal Video Crawler  ·  GPU-Accelerated MP4 Converter  ·  HD Stream Engine";

            _locTitle.Text = zh ? "选择安装位置" : "Installation Directory";
            _browseBtn.Content = zh ? "浏览..." : "Browse...";

            UpdateDataHintText();

            _optTitle.Text = zh ? "安装选项" : "Shortcut & Integration Options";
            _desktopCheck.Content = zh
                ? "在桌面自动创建快捷方式（AURA视频下载器）"
                : "Create Desktop shortcut (AURA Video Downloader)";
            _startMenuCheck.Content = zh
                ? "创建「开始」菜单快捷方式与卸载入口"
                : "Create Windows Start Menu shortcuts";

            if (_step == UiStep.Configure)
            {
                _footerNote.Text = zh
                    ? "默认安装于 C 盘，可自由修改至任意磁盘文件夹"
                    : "Defaults to C: drive; select any folder freely";
                _secondaryBtn.Content = zh ? "取消" : "Cancel";
                _primaryBtn.Content = zh ? "立即安装" : "Install Now";
            }
            else if (_step == UiStep.Installing)
            {
                _footerNote.Text = zh
                    ? "正在写入程序与创建用户数据文件夹，请稍候..."
                    : "Extracting files and preparing user data folders...";
                _secondaryBtn.Content = zh ? "取消" : "Cancel";
                _primaryBtn.Content = zh ? "安装中..." : "Installing...";
            }
            else if (_step == UiStep.Completed)
            {
                string dir = (_pathBox.Text ?? "").Trim();
                _doneTitle.Text = zh ? "安装成功！" : "Installation Complete!";
                _doneDesc.Text = zh
                    ? "软件及用户专属数据文件夹已准备就绪，桌面快捷方式已创建。"
                    : "Application, user data folders, and shortcuts are ready to use.";
                _doneSummaryPaths.Text = zh
                    ? string.Format(
                        "• 程序安装目录：{0}\n• 用户配置目录：{1}  （存放主题/壁纸/B站登录态）\n• 默认下载目录：{2}",
                        dir, Path.Combine(dir, "UserData"), Path.Combine(dir, "Downloads"))
                    : string.Format(
                        "• Installed to: {0}\n• User Data folder: {1}  (settings, cookies & wallpapers)\n• Default Downloads: {2}",
                        dir, Path.Combine(dir, "UserData"), Path.Combine(dir, "Downloads"));
                _launchNowCheck.Content = zh ? "立即运行 AURA视频下载器" : "Launch AURA Video Downloader now";
                _footerNote.Text = zh ? "感谢使用 AURA视频下载器" : "Ready to launch";
                _secondaryBtn.Visibility = Visibility.Collapsed;
                _primaryBtn.Content = zh ? "完成" : "Finish";
                _primaryBtn.Background = BrushHex("#10B981");
            }
        }

        private void UpdateDataHintText()
        {
            if (_dataDirHint == null || _pathBox == null) return;
            bool zh = _lang == "zh";
            string raw = (_pathBox.Text ?? "").Trim();
            string ud = string.IsNullOrEmpty(raw) ? "UserData" : Path.Combine(raw, "UserData");
            string dl = string.IsNullOrEmpty(raw) ? "Downloads" : Path.Combine(raw, "Downloads");
            _dataDirHint.Text = zh
                ? string.Format("✓ 将自动创建用户数据目录：{0}  与  {1}", ud, dl)
                : string.Format("✓ Will auto-create user data folders: {0}  &  {1}", ud, dl);
        }

        private void UpdateDiskSpaceInfo()
        {
            if (_spaceInfo == null || _pathBox == null) return;
            UpdateDataHintText();

            bool zh = _lang == "zh";
            string reqStr = FormatSize(_estimatedBytes);
            string freeStr = "--";
            try
            {
                string raw = (_pathBox.Text ?? "").Trim();
                if (!string.IsNullOrEmpty(raw))
                {
                    string root = Path.GetPathRoot(Path.GetFullPath(raw));
                    if (!string.IsNullOrEmpty(root))
                    {
                        DriveInfo di = new DriveInfo(root);
                        if (di.IsReady)
                            freeStr = FormatSize(di.AvailableFreeSpace);
                    }
                }
            }
            catch { }

            _spaceInfo.Text = zh
                ? string.Format("所需空间: {0}  ·  磁盘可用: {1}", reqStr, freeStr)
                : string.Format("Required: {0}  ·  Available: {1}", reqStr, freeStr);
        }

        private static string FormatSize(long bytes)
        {
            double mb = bytes / (1024.0 * 1024.0);
            if (mb >= 1024.0)
                return string.Format("{0:F1} GB", mb / 1024.0);
            return string.Format("{0:F0} MB", Math.Max(1.0, mb));
        }

        private void OnBrowseFolderClicked(object sender, RoutedEventArgs e)
        {
            bool zh = _lang == "zh";
            string title = zh ? "选择软件安装文件夹" : "Select Installation Folder";
            string picked = ModernFolderPicker.PickFolder(this, title, _pathBox.Text);
            if (!string.IsNullOrWhiteSpace(picked))
            {
                string clean = picked.Trim();
                string leaf = Path.GetFileName(clean.TrimEnd('\\', '/'));
                if (!leaf.Equals("AURAVideoDownloader", StringComparison.OrdinalIgnoreCase) &&
                    !leaf.Equals("AURA视频下载器", StringComparison.OrdinalIgnoreCase) &&
                    !leaf.Equals("AuroraVideoDownloader", StringComparison.OrdinalIgnoreCase) &&
                    !leaf.Equals("视频下载转MP4工具", StringComparison.OrdinalIgnoreCase))
                {
                    clean = Path.Combine(clean, "AURAVideoDownloader");
                }
                _pathBox.Text = clean;
            }
        }

        private async void OnPrimaryButtonClicked(object sender, RoutedEventArgs e)
        {
            if (_step == UiStep.Completed)
            {
                if (_launchNowCheck.IsChecked == true)
                {
                    string targetExe = Path.Combine((_pathBox.Text ?? "").Trim(), "AURA视频下载器.exe");
                    if (File.Exists(targetExe))
                    {
                        try
                        {
                            // Launch via explorer.exe so the app starts under normal interactive user token
                            Process.Start("explorer.exe", "\"" + targetExe + "\"");
                        }
                        catch
                        {
                            try { Process.Start(targetExe); } catch { }
                        }
                    }
                }
                Close();
                return;
            }

            if (_step != UiStep.Configure) return;

            bool zh = _lang == "zh";
            string targetDir = (_pathBox.Text ?? "").Trim();
            try
            {
                if (string.IsNullOrWhiteSpace(targetDir) || !Path.IsPathRooted(targetDir))
                    throw new ArgumentException(zh ? "请输入有效的完整磁盘安装路径。" : "Please enter a valid absolute installation path.");
                targetDir = Path.GetFullPath(targetDir);
                string root = Path.GetPathRoot(targetDir).TrimEnd('\\');
                if (string.Equals(targetDir.TrimEnd('\\'), root, StringComparison.OrdinalIgnoreCase))
                {
                    targetDir = Path.Combine(targetDir, "AURAVideoDownloader");
                    _pathBox.Text = targetDir;
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(ex.Message, zh ? "安装路径无效" : "Invalid Path", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            InstallOptions opts = new InstallOptions
            {
                InstallDir = targetDir,
                Language = _lang,
                CreateDesktopShortcut = _desktopCheck.IsChecked == true,
                CreateStartMenuShortcut = _startMenuCheck.IsChecked == true,
                RegisterUninstall = true
            };

            _step = UiStep.Installing;
            _configPanel.Visibility = Visibility.Collapsed;
            _progressPanel.Visibility = Visibility.Visible;
            _primaryBtn.IsEnabled = false;
            _secondaryBtn.IsEnabled = false;
            _closeBtn.IsEnabled = false;
            ApplyLanguage();

            try
            {
                await Task.Run(() =>
                {
                    InstallerEngine.PerformInstall(_selfExePath, opts, (pct, titleZh, titleEn, detail) =>
                    {
                        Dispatcher.Invoke(() =>
                        {
                            double clamped = Math.Max(0.0, Math.Min(100.0, pct));
                            _progBar.Value = clamped * 10.0;
                            _progPctText.Text = string.Format("{0:F0}%", clamped);
                            _progStageTitle.Text = (_lang == "zh") ? titleZh : titleEn;
                            _progDetailText.Text = detail;
                        });
                    });
                });

                _step = UiStep.Completed;
                _progressPanel.Visibility = Visibility.Collapsed;
                _completePanel.Visibility = Visibility.Visible;
                _primaryBtn.IsEnabled = true;
                _closeBtn.IsEnabled = true;
                ApplyLanguage();
            }
            catch (Exception ex)
            {
                _step = UiStep.Configure;
                _progressPanel.Visibility = Visibility.Collapsed;
                _configPanel.Visibility = Visibility.Visible;
                _primaryBtn.IsEnabled = true;
                _secondaryBtn.IsEnabled = true;
                _closeBtn.IsEnabled = true;
                ApplyLanguage();
                MessageBox.Show(
                    ex.Message,
                    (_lang == "zh") ? "安装失败" : "Installation Failed",
                    MessageBoxButton.OK,
                    MessageBoxImage.Error);
            }
        }
    }

    internal static class InstallerEngine
    {
        public const string MagicFooter = "AVD3PK01";
        public const string RegistryKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AURAVideoDownloader";
        public const string LegacyRegistryKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AuroraVideoDownloader";

        public static bool TryLocateEmbeddedArchive(string exePath, out long zipStart, out long zipLength)
        {
            zipStart = 0;
            zipLength = 0;
            using (FileStream fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (fs.Length < 32) return false;
                fs.Seek(-16, SeekOrigin.End);
                byte[] footer = new byte[16];
                int read = fs.Read(footer, 0, 16);
                if (read != 16) return false;

                long startOffset = BitConverter.ToInt64(footer, 0);
                string magic = Encoding.ASCII.GetString(footer, 8, 8);
                if (magic != MagicFooter) return false;
                long len = (fs.Length - 16) - startOffset;
                if (startOffset <= 0 || len <= 0) return false;

                zipStart = startOffset;
                zipLength = len;
                return true;
            }
        }

        public static long EstimateUncompressedBytes(string exePath)
        {
            try
            {
                long start, len;
                if (!TryLocateEmbeddedArchive(exePath, out start, out len))
                    return 240L * 1024 * 1024;
                using (FileStream fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read))
                using (ReadOnlySubStream sub = new ReadOnlySubStream(fs, start, len))
                using (ZipArchive za = new ZipArchive(sub, ZipArchiveMode.Read))
                {
                    long total = 0;
                    foreach (ZipArchiveEntry e in za.Entries)
                        total += e.Length;
                    return total > 0 ? total : (240L * 1024 * 1024);
                }
            }
            catch
            {
                return 240L * 1024 * 1024;
            }
        }

        public static void PerformInstall(
            string selfExePath,
            InstallOptions opts,
            Action<double, string, string, string> progress)
        {
            long zipStart, zipLength;
            if (!TryLocateEmbeddedArchive(selfExePath, out zipStart, out zipLength))
                throw new InvalidOperationException("安装包数据区校验失败（未找到内嵌程序压缩包）。 / Embedded installer payload not found.");

            string installDir = Path.GetFullPath(opts.InstallDir);
            string userDataDir = Path.Combine(installDir, "UserData");
            string wallpapersDir = Path.Combine(userDataDir, "wallpapers");
            string downloadsDir = Path.Combine(installDir, "Downloads");

            if (progress != null)
                progress(2.0, "正在检查运行环境与创建目录...", "Preparing installation & user data folders...", installDir);

            StopExistingRunningInstance(installDir);

            // 1. Create installation directory + dedicated UserData & Downloads folders
            Directory.CreateDirectory(installDir);
            Directory.CreateDirectory(userDataDir);
            Directory.CreateDirectory(wallpapersDir);
            Directory.CreateDirectory(downloadsDir);

            // 2. Grant standard Windows Users full Modify permissions on UserData and Downloads
            //    so non-elevated launches inside C:\Program Files\AuroraVideoDownloader can always read/write freely
            GrantUsersModifyAccess(userDataDir);
            GrantUsersModifyAccess(downloadsDir);

            // 3. Stream-extract embedded ZIP payload directly from Setup.exe
            long extractedBytes = 0;
            using (FileStream fs = new FileStream(selfExePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (ReadOnlySubStream sub = new ReadOnlySubStream(fs, zipStart, zipLength))
            using (ZipArchive za = new ZipArchive(sub, ZipArchiveMode.Read))
            {
                long totalBytes = 1;
                foreach (ZipArchiveEntry entry in za.Entries)
                    totalBytes += entry.Length;

                byte[] buffer = new byte[131072];
                foreach (ZipArchiveEntry entry in za.Entries)
                {
                    string relPath = entry.FullName.Replace('/', '\\').TrimStart('\\');
                    if (string.IsNullOrEmpty(relPath)) continue;

                    string destPath = Path.GetFullPath(Path.Combine(installDir, relPath));
                    if (!destPath.StartsWith(installDir, StringComparison.OrdinalIgnoreCase))
                        continue;

                    if (entry.FullName.EndsWith("/") || entry.FullName.EndsWith("\\"))
                    {
                        Directory.CreateDirectory(destPath);
                        continue;
                    }

                    string parent = Path.GetDirectoryName(destPath);
                    if (!string.IsNullOrEmpty(parent))
                        Directory.CreateDirectory(parent);

                    using (Stream inStream = entry.Open())
                    using (FileStream outStream = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        int read;
                        while ((read = inStream.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            outStream.Write(buffer, 0, read);
                            extractedBytes += read;
                            if (progress != null)
                            {
                                double pct = 5.0 + (extractedBytes / (double)totalBytes) * 83.0;
                                progress(pct, "正在解压核心组件与 FFmpeg 引擎...", "Extracting application & FFmpeg engine...", relPath);
                            }
                        }
                    }
                }
            }

            // 4. Write install_meta.json so Uninstaller knows the chosen language & metadata
            bool zh = opts.Language == "zh";
            string displayName = zh ? "AURA视频下载器" : "AURA Video Downloader";
            string metaJson = string.Format(
                "{{\n  \"language\": \"{0}\",\n  \"display_name\": \"{1}\",\n  \"version\": \"1.0.0\",\n  \"installed_at\": \"{2}\"\n}}\n",
                zh ? "zh-CN" : "en-US",
                displayName,
                DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"));
            File.WriteAllText(Path.Combine(installDir, "install_meta.json"), metaJson, Encoding.UTF8);

            // Clean up legacy main executable if upgrading an older installation folder in-place
            string legacyMainExe = Path.Combine(installDir, "视频下载转MP4工具.exe");
            try { if (File.Exists(legacyMainExe)) File.Delete(legacyMainExe); } catch { }

            string mainExePath = Path.Combine(installDir, "AURA视频下载器.exe");
            string uninstallExePath = Path.Combine(installDir, "Uninstall.exe");

            // 5. Create Desktop & Start Menu shortcuts
            if (opts.CreateDesktopShortcut)
            {
                if (progress != null)
                    progress(92.0, "正在创建桌面快捷方式...", "Creating Desktop shortcut...", displayName);

                string desktopDir = !string.IsNullOrEmpty(opts.CustomDesktopDir)
                    ? opts.CustomDesktopDir
                    : Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                if (!string.IsNullOrEmpty(desktopDir))
                    Directory.CreateDirectory(desktopDir);
                if (!string.IsNullOrEmpty(desktopDir) && Directory.Exists(desktopDir))
                {
                    // Remove stale opposite-language or legacy shortcuts if re-installing/upgrading
                    string[] staleNames = new[]
                    {
                        zh ? "AURA Video Downloader.lnk" : "AURA视频下载器.lnk",
                        "视频下载转MP4工具.lnk",
                        "Aurora Video Downloader.lnk"
                    };
                    foreach (string sName in staleNames)
                    {
                        string stalePath = Path.Combine(desktopDir, sName);
                        try { if (File.Exists(stalePath)) File.Delete(stalePath); } catch { }
                    }

                    string lnkPath = Path.Combine(desktopDir, displayName + ".lnk");
                    string desc = zh
                        ? "AURA视频下载器 · 全网视频嗅探下载与显卡加速 MP4 转换"
                        : "AURA Video Downloader · Universal Video Crawler & GPU MP4 Converter";
                    CreateShellShortcut(lnkPath, mainExePath, installDir, mainExePath + ",0", desc);
                }
            }

            if (opts.CreateStartMenuShortcut)
            {
                if (progress != null)
                    progress(95.0, "正在创建开始菜单快捷方式...", "Creating Start Menu shortcuts...", displayName);

                string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms);
                if (string.IsNullOrEmpty(programsDir) || !Directory.Exists(programsDir))
                    programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);

                if (!string.IsNullOrEmpty(programsDir))
                {
                    foreach (string legacyFolder in new[] { "视频下载转MP4工具", "Aurora Video Downloader" })
                    {
                        string lf = Path.Combine(programsDir, legacyFolder);
                        try { if (Directory.Exists(lf)) Directory.Delete(lf, true); } catch { }
                    }

                    string folderDir = Path.Combine(programsDir, displayName);
                    Directory.CreateDirectory(folderDir);
                    CreateShellShortcut(
                        Path.Combine(folderDir, displayName + ".lnk"),
                        mainExePath,
                        installDir,
                        mainExePath + ",0",
                        displayName);
                    if (File.Exists(uninstallExePath))
                    {
                        string unName = zh ? "卸载 AURA视频下载器.lnk" : "Uninstall AURA Video Downloader.lnk";
                        CreateShellShortcut(
                            Path.Combine(folderDir, unName),
                            uninstallExePath,
                            installDir,
                            uninstallExePath + ",0",
                            unName);
                    }
                }
            }

            // 6. Register in Windows Installed Apps (Add/Remove Programs)
            if (opts.RegisterUninstall && File.Exists(uninstallExePath))
            {
                if (progress != null)
                    progress(98.0, "正在注册系统应用与卸载信息...", "Registering application in Windows...", displayName);
                RegisterWindowsUninstaller(installDir, mainExePath, uninstallExePath, displayName, extractedBytes);
            }

            ShellInterop.SHChangeNotify(0x08000000, 0x0000, IntPtr.Zero, IntPtr.Zero);

            if (progress != null)
                progress(100.0, "安装完成！", "Installation completed!", installDir);
        }

        private static void StopExistingRunningInstance(string installDir)
        {
            foreach (string procName in new[] { "AURA视频下载器", "视频下载转MP4工具" })
            {
                try
                {
                    foreach (Process p in Process.GetProcessesByName(procName))
                    {
                        try
                        {
                            string fn = p.MainModule.FileName;
                            if (fn.StartsWith(installDir, StringComparison.OrdinalIgnoreCase))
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

        private static void GrantUsersModifyAccess(string folderPath)
        {
            try
            {
                DirectoryInfo di = new DirectoryInfo(folderPath);
                DirectorySecurity sec = di.GetAccessControl();
                InheritanceFlags inh = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;

                SecurityIdentifier usersSid = new SecurityIdentifier(WellKnownSidType.BuiltinUsersSid, null);
                sec.AddAccessRule(new FileSystemAccessRule(
                    usersSid, FileSystemRights.Modify, inh, PropagationFlags.None, AccessControlType.Allow));

                SecurityIdentifier authSid = new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null);
                sec.AddAccessRule(new FileSystemAccessRule(
                    authSid, FileSystemRights.Modify, inh, PropagationFlags.None, AccessControlType.Allow));

                di.SetAccessControl(sec);
            }
            catch { }
        }

        private static void CreateShellShortcut(
            string shortcutLnkPath, string targetExe, string workingDir, string iconLocation, string description)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null) return;
            object shell = Activator.CreateInstance(shellType);
            try
            {
                object sc = shellType.InvokeMember(
                    "CreateShortcut",
                    BindingFlags.InvokeMethod,
                    null,
                    shell,
                    new object[] { shortcutLnkPath });
                Type scType = sc.GetType();
                scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { targetExe });
                scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workingDir });
                scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { iconLocation });
                scType.InvokeMember("Description", BindingFlags.SetProperty, null, sc, new object[] { description });
                scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
                Marshal.FinalReleaseComObject(sc);
            }
            finally
            {
                Marshal.FinalReleaseComObject(shell);
            }
        }

        private static void RegisterWindowsUninstaller(
            string installDir, string mainExePath, string uninstallExePath, string displayName, long sizeBytes)
        {
            try
            {
                try { Registry.LocalMachine.DeleteSubKeyTree(LegacyRegistryKeyPath, false); } catch { }
                using (RegistryKey key = Registry.LocalMachine.CreateSubKey(RegistryKeyPath))
                {
                    if (key == null) return;
                    key.SetValue("DisplayName", displayName, RegistryValueKind.String);
                    key.SetValue("DisplayIcon", mainExePath + ",0", RegistryValueKind.String);
                    key.SetValue("DisplayVersion", "1.0.0", RegistryValueKind.String);
                    key.SetValue("Publisher", "AURA Studio", RegistryValueKind.String);
                    key.SetValue("InstallLocation", installDir, RegistryValueKind.String);
                    key.SetValue("UninstallString", "\"" + uninstallExePath + "\"", RegistryValueKind.String);
                    key.SetValue("QuietUninstallString", "\"" + uninstallExePath + "\" --silent", RegistryValueKind.String);
                    key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                    key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                    int sizeKb = (int)Math.Max(1024L, sizeBytes / 1024L);
                    key.SetValue("EstimatedSize", sizeKb, RegistryValueKind.DWord);
                }
            }
            catch { }
        }
    }

    internal static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            string selfExe = Process.GetCurrentProcess().MainModule.FileName;
            string sysLang = CultureInfo.CurrentUICulture.Name.StartsWith("zh", StringComparison.OrdinalIgnoreCase)
                ? "zh"
                : "en";

            bool silent = false;
            bool smokeGui = false;
            string cliDir = null;
            string cliDesktopDir = null;
            string cliLang = sysLang;
            bool createDesktop = true;
            bool createStartMenu = true;
            bool registerReg = true;

            foreach (string raw in args)
            {
                string a = (raw ?? "").Trim();
                if (a.Equals("--silent", StringComparison.OrdinalIgnoreCase) || a.Equals("/S", StringComparison.OrdinalIgnoreCase))
                    silent = true;
                else if (a.Equals("--smoke-gui", StringComparison.OrdinalIgnoreCase))
                    smokeGui = true;
                else if (a.StartsWith("--dir=", StringComparison.OrdinalIgnoreCase))
                    cliDir = a.Substring(6).Trim('"');
                else if (a.StartsWith("--desktop-dir=", StringComparison.OrdinalIgnoreCase))
                    cliDesktopDir = a.Substring(14).Trim('"');
                else if (a.StartsWith("--lang=", StringComparison.OrdinalIgnoreCase))
                    cliLang = a.Substring(7).StartsWith("en", StringComparison.OrdinalIgnoreCase) ? "en" : "zh";
                else if (a.Equals("--no-desktop-shortcut", StringComparison.OrdinalIgnoreCase))
                    createDesktop = false;
                else if (a.Equals("--no-startmenu-shortcut", StringComparison.OrdinalIgnoreCase))
                    createStartMenu = false;
                else if (a.Equals("--no-registry", StringComparison.OrdinalIgnoreCase))
                    registerReg = false;
            }

            if (silent)
            {
                try
                {
                    string target = string.IsNullOrWhiteSpace(cliDir)
                        ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "AURAVideoDownloader")
                        : cliDir;
                    InstallOptions opts = new InstallOptions
                    {
                        InstallDir = target,
                        Language = cliLang,
                        CreateDesktopShortcut = createDesktop,
                        CreateStartMenuShortcut = createStartMenu,
                        RegisterUninstall = registerReg,
                        CustomDesktopDir = cliDesktopDir
                    };
                    InstallerEngine.PerformInstall(selfExe, opts, null);
                    return 0;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine(ex.ToString());
                    return 1;
                }
            }

            long est = InstallerEngine.EstimateUncompressedBytes(selfExe);
            Application app = new Application();
            SetupWindow win = new SetupWindow(selfExe, cliLang, est);
            if (smokeGui)
                win.EnableSmokeAutoClose();
            app.Run(win);
            return 0;
        }
    }
}
