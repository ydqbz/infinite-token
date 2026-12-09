using System;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class LedgerWindow : Form
{
    private readonly Uri endpoint;
    private readonly string profile;
    private readonly WebView2 browser = new WebView2();

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    private LedgerWindow(Uri endpoint, string profile, int parentPid)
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
        BackColor = Color.FromArgb(16, 17, 19);
        browser.DefaultBackgroundColor = BackColor;
        browser.Dock = DockStyle.Fill;
        Controls.Add(browser);
        Shown += Initialize;
        if (parentPid > 0)
        {
            var timer = new Timer { Interval = 400 };
            Process parent;
            try { parent = Process.GetProcessById(parentPid); }
            catch (ArgumentException) { Shown += (s, e) => Close(); return; }
            timer.Tick += (s, e) => { if (parent.HasExited) Close(); };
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

    private async void Initialize(object sender, EventArgs args)
    {
        try
        {
            int dark = 1;
            DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, profile);
            await browser.EnsureCoreWebView2Async(env);
            browser.CoreWebView2.NewWindowRequested += (s, e) => {
                e.Handled = true;
                if (e.IsUserInitiated) OpenOfficial(e.Uri);
            };
            browser.CoreWebView2.NavigationStarting += (s, e) => {
                Uri target;
                if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out target) ||
                    !String.Equals(target.GetLeftPart(UriPartial.Authority), endpoint.GetLeftPart(UriPartial.Authority), StringComparison.Ordinal))
                {
                    e.Cancel = true;
                    if (e.IsUserInitiated) OpenOfficial(e.Uri);
                }
            };
            browser.CoreWebView2.Navigate(endpoint.AbsoluteUri);
        }
        catch (Exception)
        {
            // The portable app still opens on Windows systems without a WebView2 runtime.
            Process.Start(new ProcessStartInfo(endpoint.AbsoluteUri) { UseShellExecute = true });
            Close();
        }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        Uri uri;
        if ((args.Length != 2 && args.Length != 3) || !Uri.TryCreate(args[0], UriKind.Absolute, out uri) ||
            uri.Scheme != Uri.UriSchemeHttp || uri.Host != "127.0.0.1") return;
        SetCurrentProcessExplicitAppUserModelID("InfiniteToken.Ledger");
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int parentPid = 0;
        if (args.Length == 3 && !Int32.TryParse(args[2], out parentPid)) return;
        Application.Run(new LedgerWindow(uri, args[1], parentPid));
    }
}

