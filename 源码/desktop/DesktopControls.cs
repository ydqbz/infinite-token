using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Win32;
using Threading = System.Threading;

internal sealed partial class LedgerWindow
{
    // These are per-ledger preferences. Logon is always read from Windows,
    // never enabled by copying a settings file or restoring a backup.
    private sealed class Options
    {
        public bool closeToTray = true, floating = false, hotkeys = false;
        public bool pinned = true, compact = true, snap = true;
        public bool signals = true, signalMotion = true, signalSound = false;
        public string askTone = "system", doneTone = "system";
        public int lowQuota = 10;
        public bool locked = false;
        public int opacity = 96, scale = 100;
        public string tool = "auto", peer = "auto", first = "quota", last = "smart", face = "auto";
        public string dualLeft = "quota", dualRight = "quota";
        public string dualLeftPeriod = "auto", dualRightPeriod = "auto";
        public string dualLeftCaption = "auto", dualRightCaption = "auto";
        public string dualLeftText = "", dualRightText = "";
        public string singleRate = "both", dualRate = "both";
        public string preset;
        public int? x = null, y = null;
    }

    private static readonly string[] Tools = { "auto","Codex","Claude Code","Antigravity","TRAE CN" };
    private static readonly string[] Metrics = { "quota","second","reset","tokens","cost","rate" };
    private static readonly string[] ToolMetrics = { "quota","second","reset","tokens","cost" };
    private static readonly string[] PeriodModes = { "auto","week","five" };
    private static readonly string[] CaptionModes = { "auto","reset","status","name","custom" };
    private static readonly string[] RateModes = { "both","curve","number" };
    private static readonly string[] Faces = { "light","dark","auto" };
    private static readonly int[] LowQuotaLevels = { 0, 5, 10, 15, 20 };

    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 8192, RecursionLimit = 5 };
    private readonly MeterMenu menu = new MeterMenu(), sources = new MeterMenu();
    private readonly NotifyIcon tray = new NotifyIcon();
    private readonly Timer pulse = new Timer { Interval = 1000 };
    private readonly List<int> registered = new List<int>();
    private MeterPalette palette = MeterPalette.Default;
    private FloatingMeter meter;
    private ToolStripMenuItem floatItem, boostItem, pinItem, compactItem, lockItem;
    private Threading.EventWaitHandle showSignal;
    private Threading.RegisteredWaitHandle showWait;
    private Options options;
    private string preferencesPath, startupCommand, keyConflict = "";
    private bool quitting, ready, reducedMotion, boosted, closeHint, minimizedFromMaximized;
    private const string StartupPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string StartupName = "Infinite Token";
    private const int FirstKey = 0x5091;
    private const string KeysByAction = "ITB";

    [DllImport("user32.dll")]
    private static extern bool RegisterHotKey(IntPtr hwnd, int id, uint modifiers, uint key);
    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr hwnd, int id);

    private static readonly string[] Presets = {
        "top-left", "top", "top-right", "left", "right", "bottom-left", "bottom", "bottom-right"
    };

    // The editor limits each side to six Unicode code points, not UTF-16 units.
    // Empty text clears the custom label. Null denotes an invalid value.
    private static string CaptionText(string text)
    {
        if (text == null || Regex.IsMatch(text, @"[\p{Cc}\p{Zl}\p{Zp}]")) return null;
        text = text.Trim();
        int count = 0;
        for (int i = 0; i < text.Length; i++)
        {
            var category = CharUnicodeInfo.GetUnicodeCategory(text, i);
            if (category == UnicodeCategory.Format || category == UnicodeCategory.Surrogate || ++count > 6)
                return null;
            if (Char.IsHighSurrogate(text[i])) i++;
        }
        return text;
    }

    private Options ReadOptions()
    {
        try
        {
            var file = new FileInfo(preferencesPath);
            if (file.Exists && file.Length <= 8192)
            {
                var data = json.Deserialize<Options>(File.ReadAllText(preferencesPath));
                if (data != null)
                {
                    data.opacity = Math.Max(50, Math.Min(100, data.opacity));
                    data.scale = Math.Max(85, Math.Min(130, data.scale));
                    if (Array.IndexOf(Tools, data.tool) < 0) data.tool = "auto";
                    if (Array.IndexOf(Metrics, data.first) < 0) data.first = "quota";
                    if (Array.IndexOf(Metrics, data.last) < 0 || data.first == data.last) data.last = "smart";
                    if (Array.IndexOf(ToolMetrics, data.dualLeft) < 0) data.dualLeft = "quota";
                    if (Array.IndexOf(ToolMetrics, data.dualRight) < 0) data.dualRight = "quota";
                    if (Array.IndexOf(PeriodModes, data.dualLeftPeriod) < 0) data.dualLeftPeriod = "auto";
                    if (Array.IndexOf(PeriodModes, data.dualRightPeriod) < 0) data.dualRightPeriod = "auto";
                    if (Array.IndexOf(CaptionModes, data.dualLeftCaption) < 0) data.dualLeftCaption = "auto";
                    if (Array.IndexOf(CaptionModes, data.dualRightCaption) < 0) data.dualRightCaption = "auto";
                    data.dualLeftText = CaptionText(data.dualLeftText) ?? "";
                    data.dualRightText = CaptionText(data.dualRightText) ?? "";
                    if (Array.IndexOf(RateModes, data.singleRate) < 0) data.singleRate = "both";
                    if (Array.IndexOf(RateModes, data.dualRate) < 0) data.dualRate = "both";
                    if (Array.IndexOf(Faces, data.face) < 0) data.face = "auto";
                    if (!SignalTone.Valid(data.askTone)) data.askTone = "system";
                    if (!SignalTone.Valid(data.doneTone)) data.doneTone = "system";
                    if (Array.IndexOf(LowQuotaLevels, data.lowQuota) < 0) data.lowQuota = 10;
                    if (data.peer != "none" && (Array.IndexOf(Tools,data.peer)<0 || data.peer == data.tool))
                        data.peer = "auto";
                    if (Array.IndexOf(Presets, data.preset) < 0)
                        data.preset = data.x.HasValue && data.y.HasValue ? "custom" : "top-right";
                    return data;
                }
            }
        }
        catch (Exception) { /* Invalid or unreadable settings must not block opening the ledger. */ }
        return new Options { preset = "top-right" };
    }

    private void SaveOptions()
    {
        try
        {
            string data = json.Serialize(options);
            try { WriteOptions(data); }
            catch (IOException e)
            {
                // A Windows reader can briefly hold either file across rapid
                // changes. Retry sharing/lock violations once, still atomically.
                if (e.HResult != unchecked((int)0x80070020) && e.HResult != unchecked((int)0x80070021)) throw;
                Threading.Thread.Sleep(25);
                WriteOptions(data);
            }
        }
        catch (Exception) { Tell("桌面设置只在本次生效，请检查账本目录是否可写。"); }
    }

    private void WriteOptions(string data)
    {
        string temp = preferencesPath + ".tmp";
        File.WriteAllText(temp, data);
        if (File.Exists(preferencesPath)) File.Replace(temp, preferencesPath, null);
        else File.Move(temp, preferencesPath);
    }

    private bool ReadStartup()
    {
        if (startupCommand == null) return false;
        try
        {
            using (var key = Registry.CurrentUser.OpenSubKey(StartupPath))
                return key != null && String.Equals(key.GetValue(StartupName) as string, startupCommand, StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception) { return false; }
    }

    private void ChangeStartup(bool enable)
    {
        if (startupCommand == null) return;
        try
        {
            using (var key = Registry.CurrentUser.CreateSubKey(StartupPath))
            {
                if (enable) key.SetValue(StartupName, startupCommand, RegistryValueKind.String);
                else if (String.Equals(key.GetValue(StartupName) as string, startupCommand, StringComparison.OrdinalIgnoreCase))
                    key.DeleteValue(StartupName, false);
            }
            if (ReadStartup() != enable) Tell("未能保存登录启动设置。");
        }
        catch (Exception) { Tell("Windows未允许更改启动项，请检查当前账户权限。"); }
    }

    private void ReleaseKeys()
    {
        if (IsHandleCreated)
            foreach (int id in registered) UnregisterHotKey(Handle, id);
        registered.Clear();
    }

    private void ConfigureKeys()
    {
        ReleaseKeys();
        var failed = new List<string>();
        if (options.hotkeys)
        {
            for (int i = 0; i < KeysByAction.Length; i++)
            {
                // MOD_ALT | MOD_CONTROL | MOD_NOREPEAT
                if (RegisterHotKey(Handle, FirstKey+i, 0x4003, KeysByAction[i]))
                    registered.Add(FirstKey+i);
                else failed.Add("Ctrl+Alt+" + KeysByAction[i]);
            }
        }
        keyConflict = String.Join("、", failed);
    }

    protected override void WndProc(ref Message msg)
    {
        if (msg.Msg == 0x0312 && registered != null && registered.Contains((int)msg.WParam))
        {
            switch ((int)msg.WParam - FirstKey)
            {
                case 0:
                    if (Visible && WindowState != FormWindowState.Minimized && ContainsFocus) Hide();
                    else RestoreMain();
                    break;
                case 1: SetFloating(!options.floating); break;
                case 2: ToggleBoost(); break;
            }
            return;
        }
        base.WndProc(ref msg);
    }

    private void ApplyMenuColors(MeterPalette colors)
    {
        menu.UseTheme(colors);
        sources.UseTheme(colors);
    }

    private void SetupDesktop(int parentPid, bool silent, string exe)
    {
        preferencesPath = Path.Combine(Path.GetDirectoryName(profile), "desktop.json");
        options = ReadOptions();
        if (exe != "-" && Path.IsPathRooted(exe) && File.Exists(exe) && exe.IndexOf('"') < 0)
            startupCommand = "\"" + Path.GetFullPath(exe) + "\" --tray";

        // Prime the hidden window handle for IPC, hotkeys and WebView2.
        var handle = Handle;
        if (parentPid > 0)
        {
            showSignal = new Threading.EventWaitHandle(false, Threading.EventResetMode.AutoReset,
                @"Local\InfiniteToken.Show." + parentPid);
            showWait = Threading.ThreadPool.RegisterWaitForSingleObject(showSignal, (s, timeout) => {
                try { BeginInvoke(new Action(RestoreMain)); }
                catch (InvalidOperationException) { /* closing */ }
            }, null, Threading.Timeout.Infinite, false);
        }

        ApplyMenuColors(palette);
        menu.Command("打开 Infinite Token", "home", RestoreMain);
        menu.Items.Add(new ToolStripSeparator());
        floatItem = menu.Command("显示悬浮窗", "float", () => SetFloating(!options.floating));
        lockItem = menu.Command("锁定悬浮窗", "lock", () => DesktopCommand("locked:" + (options.locked ? "0" : "1")));
        pinItem = menu.Command("悬浮窗置顶", "pin", () => DesktopCommand("pinned:" + (options.pinned ? "0" : "1")));
        compactItem = menu.Command("悬停时展开", "expand", () => DesktopCommand("compact:" + (options.compact ? "0" : "1")));
        boostItem = menu.Command("开启 Boost", "boost", ToggleBoost);
        menu.Items.Add(new ToolStripSeparator());
        menu.Command("桌面设置", "settings", () => {
            RestoreMain();
            if (ready) Post(new { type = "desktop-settings" });
            else openSettings = true;
        });
        menu.Command("退出 Infinite Token", "exit", Quit);
        menu.Arrange();
        menu.Opening += (s,e) => {
            floatItem.Checked = options.floating;
            lockItem.Text = options.locked ? "解锁悬浮窗" : "锁定悬浮窗";
            lockItem.Tag = options.locked ? "unlock" : "lock";
            lockItem.Enabled = options.floating || options.locked;
            compactItem.Enabled = !options.locked;
            pinItem.Checked = options.pinned;
            compactItem.Checked = options.compact;
            boostItem.Text = boosted ? "退出 Boost" : "开启 Boost";
            boostItem.Enabled = ready || browser == null;
        };
        tray.Icon = Icon;
        tray.Text = "Infinite Token";
        tray.ContextMenuStrip = menu;
        tray.MouseClick += (s,e) => { if (e.Button == MouseButtons.Left) RestoreMain(); };
        tray.Visible = true;

        ConfigureKeys();
        pulse.Tick += (s,e) => {
            if (ready) Post(new { type = "desktop-tick" });
            else PollStrip();
        };
        releaseTimer.Tick += (s,e) => SleepPage();
        VisibleChanged += (s,e) => SendState();
        Resize += (s,e) => {
            if (WindowState != FormWindowState.Minimized)
                minimizedFromMaximized = WindowState == FormWindowState.Maximized;
            SendState();
        };
        SystemEvents.DisplaySettingsChanged += ScreensChanged;
        FormClosed += (s,e) => {
            quitting = true;
            SystemEvents.DisplaySettingsChanged -= ScreensChanged;
            if (showWait != null) showWait.Unregister(null);
            if (showSignal != null) showSignal.Dispose();
            ReleaseKeys();
            pulse.Dispose();
            releaseTimer.Dispose();
            tray.Visible = false;
            tray.Dispose();
            if (meter != null) meter.Dispose();
            sources.Dispose();
            menu.Dispose();
        };
        SyncMeter();
        if (silent) closeHint = true;
    }

    private void ScreensChanged(object sender, EventArgs e)
    {
        if (quitting || !IsHandleCreated) return;
        try { BeginInvoke(new Action(() => { if (!quitting && options.floating) PlaceMeter(); })); }
        catch (InvalidOperationException) { }
    }

    private void PlaceMeter()
    {
        Point? saved = null;
        if (options.x.HasValue && options.y.HasValue)
            saved = new Point(options.x.Value, options.y.Value);
        meter.Place(saved, options.preset);
    }

    private void ConfigureMeter()
    {
        meter.signals = options.signals;
        meter.signalMotion = options.signalMotion;
        meter.signalSound = options.signalSound;
        meter.askTone = options.askTone;
        meter.doneTone = options.doneTone;
        meter.lowQuota = options.lowQuota;
        meter.Configure(options.pinned, options.opacity, options.compact, reducedMotion, options.snap,
            options.locked, options.scale, options.first, options.last, options.singleRate,
            options.dualLeft, options.dualRight, options.dualRate);
    }

    private void SyncMeter()
    {
        if (!options.floating)
        {
            if (meter != null) meter.Hide();
        }
        else
        {
            if (meter == null)
            {
                meter = new FloatingMeter { Icon = Icon, ContextMenuStrip = menu, Palette = palette };
                meter.OpenMain += RestoreMain;
                meter.ToggleBoost += ToggleBoost;
                meter.Dismiss += () => SetFloating(false);
                meter.LockRequested += () => DesktopCommand(options.locked ? "locked:0" : "locked:1");
                meter.PinDetails += () => DesktopCommand(options.compact ? "compact:0" : "compact:1");
                meter.RequestRefresh += () => {
                    if (ready) Post(new { type = "desktop-refresh" });
                    else PollStrip(true);
                };
                sources.SetTools(Tools, (secondary, tool) => DesktopCommand((secondary ? "peer:" : "tool:") + tool));
                sources.Closed += (sender,args) => meter.FinishSelection();
                meter.ChooseTool += secondary =>
                    sources.ShowTools(meter, meter.StripBounds, secondary, options.tool, options.peer);
                meter.MovedByUser += p => {
                    options.x = p.X; options.y = p.Y;
                    options.preset = meter.DockPreset;
                    SaveOptions();
                    SendState(true);
                };
            }
            ConfigureMeter();
            if (!meter.Visible)
            {
                PlaceMeter();
                meter.Show();
            }
        }
        SendState(true);
    }

    private void SetFloating(bool enabled)
    {
        options.floating = enabled;
        SyncMeter();
        SaveOptions();
    }

    private void ToggleBoost()
    {
        if (ready) Post(new { type = "desktop-boost" });
        else {
            boosted = !boosted;
            SendState(true);
        }
    }

    private void RestoreMain()
    {
        if (quitting || IsDisposed) return;
        if (!Visible) Show();
        if (WindowState == FormWindowState.Minimized)
            WindowState = minimizedFromMaximized ? FormWindowState.Maximized : FormWindowState.Normal;
        Activate();
        Initialize();
        if (ready) browser.Focus();
        SendState();
    }

    private void Quit()
    {
        quitting = true;
        Close();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!quitting && e.CloseReason == CloseReason.UserClosing && options.closeToTray)
        {
            e.Cancel = true;
            Hide();
            if (!closeHint)
            {
                closeHint = true;
                tray.ShowBalloonTip(2500, "Infinite Token仍在运行", "单击托盘图标可以恢复窗口，右键菜单可完全退出。", ToolTipIcon.None);
            }
            return;
        }
        quitting = true;
        base.OnFormClosing(e);
    }

    private void Post(object data)
    {
        if (quitting || !ready || IsDisposed) return;
        try
        {
            var web = browser.CoreWebView2;
            if (web != null && IsAppPage(web.Source)) web.PostWebMessageAsJson(json.Serialize(data));
        }
        catch (InvalidOperationException) { /* page is being reloaded */ }
        catch (COMException) { /* WebView2 is shutting down */ }
    }

    private void Tell(string text) { Post(new { type = "desktop-notice", text }); }

    private bool? lastHidden, lowMemory;
    private void SendState(bool force = false)
    {
        if (quitting || !desktopStarted) return;
        bool hidden = !Visible || WindowState == FormWindowState.Minimized;
        if (!hidden)
        {
            releaseTimer.Stop();
            // Restoring from the taskbar can bypass RestoreMain entirely.
            if (browser == null) Initialize();
        }
        if (hidden && ready && !releaseTimer.Enabled && !releasing) releaseTimer.Start();
        pulse.Interval = options.floating ? 1000 : 30000;
        pulse.Enabled = options.floating || !ready;
        if (!ready)
        {
            if (force) { ++revision; PollStrip(); }
            return;
        }
        if (!force && lastHidden == hidden) return;
        ++revision;
        lastHidden = hidden;
        bool idle = hidden;
        if (lowMemory != idle)
        {
            try
            {
                browser.CoreWebView2.MemoryUsageTargetLevel = idle
                    ? CoreWebView2MemoryUsageTargetLevel.Low : CoreWebView2MemoryUsageTargetLevel.Normal;
                lowMemory = idle;
            }
            catch (NotImplementedException) { } // Older WebView2 runtimes
            catch (InvalidOperationException) { }
            catch (COMException) { }
        }
        if (resumePage != null) { resumePage.main = lastMain; resumePage.peer = lastPeer; }
        Post(new { type = "desktop", hidden, options, keyConflict,
            canStart = startupCommand != null, startup = ReadStartup(),
            resume = resumePage, monitor = stripMonitor, boost = boosted });
        resumePage = null;
        stripMonitor = null;
    }

    private void DesktopCommand(string command)
    {
        if (quitting) return;
        if (command == "ready") {
            ready = true;
            ++revision;
            SendState(true);
            if (openSettings) { openSettings = false; Post(new { type = "desktop-settings" }); }
            return;
        }
        switch (command)
        {
            case "import-quota": BeginInvoke(new Action(PickQuotaImage)); return;
            case "toggle": SetFloating(!options.floating); return;
            case "boost": ToggleBoost(); return;
            // Audition is explicit. Never change the master switch, create a
            // meter, or mark a notification as received for a preview.
            case "previewTone:ask": SignalTone.Play(options.askTone, true, true); return;
            case "previewTone:done": SignalTone.Play(options.doneTone, false, true); return;
            case "position":
                options.x = options.y = null;
                options.preset = "top-right";
                if (options.floating) PlaceMeter();
                SaveOptions(); SendState(true); return;
        }
        // Only the first colon separates a command from its value.
        string[] fields = command.Split(new[] { ':' }, 2);
        if (fields.Length != 2) return;
        if (fields[0] == "preset")
        {
            if (Array.IndexOf(Presets, fields[1]) < 0) return;
            options.preset = fields[1];
            if (options.floating) PlaceMeter();
        }
        else if (fields[0] == "tool" && Array.IndexOf(Tools, fields[1]) >= 0)
        {
            if (fields[1] != "auto" && fields[1] == options.peer) return;
            options.tool = fields[1];
        }
        else if (fields[0] == "peer" && (fields[1]=="none" || Array.IndexOf(Tools,fields[1])>=0))
        {
            if (fields[1] != "auto" && fields[1] == options.tool) return;
            options.peer = fields[1];
        }
        else if (fields[0] == "face" && Array.IndexOf(Faces, fields[1]) >= 0)
            options.face = fields[1];
        else if (fields[0] == "askTone" && SignalTone.Valid(fields[1]))
            options.askTone = fields[1];
        else if (fields[0] == "doneTone" && SignalTone.Valid(fields[1]))
            options.doneTone = fields[1];
        else if (fields[0] == "lowQuota")
        {
            int value;
            if (!Int32.TryParse(fields[1], NumberStyles.None, CultureInfo.InvariantCulture, out value) ||
                Array.IndexOf(LowQuotaLevels, value) < 0) return;
            options.lowQuota = value;
        }
        else if (fields[0] == "first" && Array.IndexOf(Metrics, fields[1]) >= 0)
        {
            options.first = fields[1];
            if (options.first == options.last) options.last = "smart";
        }
        else if (fields[0] == "last" && fields[1] != options.first &&
                 (fields[1] == "smart" || Array.IndexOf(Metrics, fields[1]) >= 0))
            options.last = fields[1];
        else if (fields[0] == "dualLeft" && Array.IndexOf(ToolMetrics, fields[1]) >= 0)
            options.dualLeft = fields[1];
        else if (fields[0] == "dualRight" && Array.IndexOf(ToolMetrics, fields[1]) >= 0)
            options.dualRight = fields[1];
        else if (fields[0] == "dualLeftPeriod" && Array.IndexOf(PeriodModes, fields[1]) >= 0)
            options.dualLeftPeriod = fields[1];
        else if (fields[0] == "dualRightPeriod" && Array.IndexOf(PeriodModes, fields[1]) >= 0)
            options.dualRightPeriod = fields[1];
        else if (fields[0] == "dualLeftCaption" && Array.IndexOf(CaptionModes, fields[1]) >= 0)
            options.dualLeftCaption = fields[1];
        else if (fields[0] == "dualRightCaption" && Array.IndexOf(CaptionModes, fields[1]) >= 0)
            options.dualRightCaption = fields[1];
        else if (fields[0] == "dualLeftText" || fields[0] == "dualRightText")
        {
            string text = CaptionText(fields[1]);
            if (text == null) return;
            if (fields[0] == "dualLeftText") options.dualLeftText = text;
            else options.dualRightText = text;
        }
        else if (fields[0] == "singleRate" && Array.IndexOf(RateModes, fields[1]) >= 0)
            options.singleRate = fields[1];
        else if (fields[0] == "dualRate" && Array.IndexOf(RateModes, fields[1]) >= 0)
            options.dualRate = fields[1];
        else if (fields[0] == "scale")
        {
            int value;
            if (!Int32.TryParse(fields[1], out value) || value < 85 || value > 130) return;
            options.scale = value;
        }
        else if (fields[0] == "opacity")
        {
            int value;
            if (!Int32.TryParse(fields[1], out value) || value < 50 || value > 100) return;
            options.opacity = value;
        }
        else
        {
            if (fields[1] != "0" && fields[1] != "1") return;
            bool on = fields[1] == "1";
            switch (fields[0])
            {
                case "locked": options.locked = on; break;
                case "pinned": options.pinned = on; break;
                case "compact": options.compact = on; break;
                case "snap": options.snap = on; break;
                case "signals": options.signals = on; break;
                case "signalMotion": options.signalMotion = on; break;
                case "signalSound": options.signalSound = on; break;
                case "closeToTray": options.closeToTray = on; break;
                case "hotkeys": options.hotkeys = on; ConfigureKeys(); break;
                case "startup": ChangeStartup(on); SendState(true); return;
                default: return;
            }
        }
        if (options.floating) ConfigureMeter();
        SaveOptions();
        SendState(true);
    }

    private bool ReceiveReading(string data)
    {
        if (quitting) return false;
        StripReading r;
        try { r = json.Deserialize<StripReading>(data); }
        catch (Exception) { return false; }
        if (r == null || !r.Valid()) return false;
        foreach (string text in new[] { r.provider, r.rate, r.quota, r.cost, r.today })
            if (String.IsNullOrEmpty(text) || text.Length > 48 || Regex.IsMatch(text, @"\p{Cc}")) return false;
        if (palette.Key != r.bg+r.panel+r.accent)
        {
            palette = new MeterPalette(r.bg,r.panel,r.accent);
            ApplyMenuColors(palette);
        }
        boosted = r.boost;
        lastMain = r.sourceName;
        lastPeer = r.peerName;
        r.reduced |= !SystemInformation.IsMenuAnimationEnabled;
        if (meter != null && options.floating)
        {
            if (reducedMotion != r.reduced)
            {
                reducedMotion = r.reduced;
                ConfigureMeter();
            }
            meter.Palette = palette;
            meter.Summary = r;
            meter.UpdateReading(r.rate, r.quota, r.provider, r.today, r.cost, boosted);
        }
        string hint = "今日合计 " + r.today + " Token · " + r.cost;
        if (!String.IsNullOrEmpty(r.peerName))
            hint += "\n" + r.sourceName + " " + r.quota + " · " + r.peerName + " " + r.peerQuota;
        else if (r.quota != "—") hint += "\n" + r.provider + " " + r.quota;
        if (hint.Length > 63) hint = hint.Substring(0, 62) + "…";
        if (tray.Text != hint) tray.Text = hint;
        return true;
    }
}
