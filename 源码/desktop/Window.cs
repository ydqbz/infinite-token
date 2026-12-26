using System;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed partial class LedgerWindow : Form
{
    private readonly Uri endpoint;
    private readonly string profile;
    private WebView2 browser;

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    private const int DwmUseImmersiveDarkMode = 20;
    private const int DwmCaptionColor = 35;
    private const int DwmTextColor = 36;

    private void ApplyTitleBar(Color background, Color foreground)
    {
        if (SystemInformation.HighContrast || IsDisposed || !IsHandleCreated) return;
        int dark = foreground.GetBrightness() > .5f ? 1 : 0;
        int caption = ColorTranslator.ToWin32(background);
        int text = ColorTranslator.ToWin32(foreground);
        try
        {
            DwmSetWindowAttribute(Handle, DwmUseImmersiveDarkMode, ref dark, sizeof(int));
            // Older Windows builds can support the dark flag without custom colors.
            if (DwmSetWindowAttribute(Handle, DwmCaptionColor, ref caption, sizeof(int)) < 0) return;
            if (DwmSetWindowAttribute(Handle, DwmTextColor, ref text, sizeof(int)) < 0)
            {
                int systemDefault = -1;
                DwmSetWindowAttribute(Handle, DwmCaptionColor, ref systemDefault, sizeof(int));
            }
        }
        catch (DllNotFoundException) { }
        catch (EntryPointNotFoundException) { }
    }

    private bool IsAppPage(string address)
    {
        // Hash navigation changes the active view without changing the document.
        Uri source;
        return Uri.TryCreate(address, UriKind.Absolute, out source) &&
            source.GetLeftPart(UriPartial.Query) == endpoint.GetLeftPart(UriPartial.Query);
    }

    private void ReceiveMessage(object sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        if (browser == null || sender != browser.CoreWebView2 ||
            !IsAppPage(args.Source) || !IsAppPage(browser.CoreWebView2.Source)) return;
        string message;
        try { message = args.TryGetWebMessageAsString(); }
        catch (ArgumentException) { return; }
        if (String.IsNullOrEmpty(message) || message.Length > 4096) return;
        if (message.StartsWith("desktop:", StringComparison.Ordinal)) { DesktopCommand(message.Substring(8)); return; }
        if (message.StartsWith("reading:", StringComparison.Ordinal)) { ReceiveReading(message.Substring(8)); return; }
        Match theme = Regex.Match(message, @"\Acaption:(#[0-9a-fA-F]{6}):(#f5f3f0|#111214)\z");
        if (!theme.Success) return;
        ApplyTitleBar(ColorTranslator.FromHtml(theme.Groups[1].Value), ColorTranslator.FromHtml(theme.Groups[2].Value));
    }

    private LedgerWindow(Uri endpoint, string profile, int parentPid, bool silent, string startupExe, Color background)
    {
        this.endpoint = endpoint;
        this.profile = profile;
        Text = "Infinite Token";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1400, 900);
        Rectangle work = Screen.FromPoint(Cursor.Position).WorkingArea;
        Size = new Size(Math.Min(Width, work.Width), Math.Min(Height, work.Height));
        MinimumSize = new Size(600, 420);
        BackColor = background;
        SetupDesktop(parentPid, silent, startupExe);
        ApplyTitleBar(BackColor, BackColor.GetBrightness() > .5f ? Color.Black : Color.White);
        if (parentPid > 0)
        {
            var timer = new Timer { Interval = 400 };
            Process parent;
            try { parent = Process.GetProcessById(parentPid); }
            catch (ArgumentException) { BeginInvoke(new Action(Quit)); return; }
            timer.Tick += (s, e) => { if (parent.HasExited) Quit(); };
            FormClosed += (s, e) => { timer.Dispose(); parent.Dispose(); };
            timer.Start();
        }
    }

    private void OpenOfficial(string address)
    {
        Uri target;
        if (Uri.TryCreate(address, UriKind.Absolute, out target) && target.Scheme == Uri.UriSchemeHttps)
            Process.Start(new ProcessStartInfo(target.AbsoluteUri) { UseShellExecute = true });
    }

    private async void Initialize()
    {
        if (browser != null || quitting || IsDisposed) return;
        var view = browser = new WebView2 { DefaultBackgroundColor = BackColor, Dock = DockStyle.Fill };
        Controls.Add(view);
        try
        {
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, profile);
            if (view != browser || quitting) return;
            await view.EnsureCoreWebView2Async(env);
            if (view != browser || quitting) return;
            var core = view.CoreWebView2;
            core.WebMessageReceived += ReceiveMessage;
            core.NewWindowRequested += NewWindow;
            core.NavigationStarting += Navigating;
            core.NavigationCompleted += Navigated;
            core.Navigate(endpoint.AbsoluteUri + (resumePage == null ? "" : "#" + resumePage.view));
        }
        catch (Exception) { if (view == browser && !IsDisposed && !quitting) Fallback(); }
    }

    private void NewWindow(object sender, CoreWebView2NewWindowRequestedEventArgs e)
    {
        e.Handled = true;
        if (e.IsUserInitiated) OpenOfficial(e.Uri);
    }

    private void Navigating(object sender, CoreWebView2NavigationStartingEventArgs e)
    {
        Uri target;
        if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out target) ||
            !String.Equals(target.GetLeftPart(UriPartial.Authority), endpoint.GetLeftPart(UriPartial.Authority), StringComparison.Ordinal))
        {
            e.Cancel = true;
            if (e.IsUserInitiated) OpenOfficial(e.Uri);
        }
    }

    private void Navigated(object sender, CoreWebView2NavigationCompletedEventArgs e)
    {
        if (!e.IsSuccess && !IsDisposed && !quitting && browser != null && sender == browser.CoreWebView2)
            Fallback();
    }

    private void ReleasePage()
    {
        var view = browser;
        var core = view.CoreWebView2;
        core.WebMessageReceived -= ReceiveMessage;
        core.NewWindowRequested -= NewWindow;
        core.NavigationStarting -= Navigating;
        core.NavigationCompleted -= Navigated;
        ready = false;
        lastHidden = lowMemory = null;
        browser = null;
        Controls.Remove(view);
        view.Dispose();
    }

    private void Fallback()
    {
        if (Visible)
        {
            try
            {
                Process.Start(new ProcessStartInfo(endpoint.AbsoluteUri) { UseShellExecute = true });
                Environment.ExitCode = 2;
            }
            catch (System.ComponentModel.Win32Exception) { }
        }
        Quit();
    }

    [STAThread]
    private static void Main(string[] args)
    {
        Uri uri;
        if ((args.Length != 2 && args.Length != 3 && args.Length != 5 && args.Length != 6) || !Uri.TryCreate(args[0], UriKind.Absolute, out uri) ||
            uri.Scheme != Uri.UriSchemeHttp || uri.Host != "127.0.0.1" || uri.PathAndQuery != "/") return;
        SetCurrentProcessExplicitAppUserModelID("InfiniteToken.Ledger");
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int parentPid = 0;
        if (args.Length >= 3 && !Int32.TryParse(args[2], out parentPid)) return;
        bool silent = args.Length >= 5 && args[3] == "tray";
        Color background = args.Length == 6 && Regex.IsMatch(args[5], @"\A#[0-9a-fA-F]{6}\z")
            ? ColorTranslator.FromHtml(args[5]) : Color.FromArgb(17, 19, 21);
        using (var window = new LedgerWindow(uri, args[1], parentPid, silent, args.Length >= 5 ? args[4] : "-", background))
        {
            // WinForms shows ApplicationContext.MainForm on startup. Leave it
            // unset for a tray-only launch and explicitly end the message loop.
            using (var context = new ApplicationContext())
            {
                window.FormClosed += (s,e) => context.ExitThread();
                if (!silent) window.Show();
                window.BeginInvoke(new Action(window.StartDesktop));
                Application.Run(context);
            }
        }
    }
}

