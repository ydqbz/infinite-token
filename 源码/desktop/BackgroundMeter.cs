using System;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed partial class LedgerWindow
{
    // Keep quick Alt+Tab trips warm. A hidden dashboard can release the entire
    // WebView process group once the native strip has a valid replacement feed.
    private readonly Timer releaseTimer = new Timer { Interval = 20000 };
    private bool desktopStarted, releasing, polling, refreshPending, openSettings;
    private string stripMonitor, lastMain = "", lastPeer = "";
    private int revision, failedReads;

    private sealed class ReturnPoint
    {
        public string view { get; set; }
        public string monitor { get; set; }
        public string context { get; set; }
        public string main { get; set; }
        public string peer { get; set; }
    }
    private ReturnPoint resumePage;

    private void StartDesktop()
    {
        desktopStarted = true;
        if (Visible) Initialize();
        else
        {
            resumePage = new ReturnPoint { view = "overview" };
            SendState(true);
        }
    }

    private string RequestBody(string monitor, bool refresh, bool handoff)
    {
        return json.Serialize(new { monitor, options, refresh, handoff, boost = boosted,
                                    main = lastMain, peer = lastPeer });
    }

    // No browser profile, credentials, proxy or remote navigation in tray mode.
    private string ReadStrip(string body)
    {
        var request = (HttpWebRequest)WebRequest.Create(new Uri(endpoint,"/api/strip"));
        request.Method = "POST";
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.KeepAlive = false;
        request.Timeout = request.ReadWriteTimeout = 6000;
        request.ServicePoint.Expect100Continue = false;
        request.ContentType = "application/json";
        request.Headers["X-Infinite-Token"] = "1";
        byte[] bytes = Encoding.UTF8.GetBytes(body);
        request.ContentLength = bytes.Length;
        using (var stream = request.GetRequestStream()) stream.Write(bytes,0,bytes.Length);
        using (var response = (HttpWebResponse)request.GetResponse())
        {
            if (response.StatusCode != HttpStatusCode.OK || response.ContentLength <= 0 ||
                response.ContentLength > 32768) return null;
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                return reader.ReadToEnd();
        }
    }

    private async Task<string> QueryStrip(string monitor, bool refresh, bool handoff)
    {
        string body = RequestBody(monitor,refresh,handoff);
        try { return await Task.Run(() => ReadStrip(body)); }
        catch (WebException e) { if (e.Response != null) e.Response.Close(); }
        catch (IOException) { }
        return null;
    }

    private async void SleepPage()
    {
        releaseTimer.Stop();
        if (!ready || quitting || releasing || lastHidden != true) return;
        releasing = true;
        int generation = revision;
        try
        {
            var page = await browser.CoreWebView2.ExecuteScriptAsync("window.InfiniteDesktop.prepareSleep()");
            if (quitting || revision != generation || lastHidden != true || page == "null") return;
            var saved = json.Deserialize<ReturnPoint>(page);
            if (saved == null || !Regex.IsMatch(saved.view ?? "", @"\A[a-z]{1,32}\z")) return;
            string id = saved.monitor;
            if (options.floating && !Regex.IsMatch(id ?? "", @"\A[a-f0-9]{32}\z")) return;
            string data = await QueryStrip(id,false,true);
            if (quitting || revision != generation || lastHidden != true || data == null ||
                !ReceiveReading(data)) return;
            stripMonitor = options.floating ? id : null;
            resumePage = saved;
            ReleasePage();
            pulse.Enabled = true;
        }
        catch (InvalidOperationException) { }
        catch (System.Runtime.InteropServices.COMException) { }
        catch (ArgumentException) { }
        finally
        {
            releasing = false;
            if (ready && !quitting && lastHidden == true) releaseTimer.Start();
        }
    }

    private async void PollStrip(bool refresh = false)
    {
        if (quitting || ready || resumePage == null) return;
        refreshPending |= refresh;
        if (polling) return;
        polling = true;
        int generation = revision;
        if (!options.floating) stripMonitor = null;
        else if (stripMonitor == null) stripMonitor = Guid.NewGuid().ToString("N");
        bool force = refreshPending;
        refreshPending = false;
        try
        {
            string data = await QueryStrip(stripMonitor,force,false);
            if (quitting || ready || revision != generation) return;
            if (data != null && ReceiveReading(data)) failedReads = 0;
            // Recover through the normal page on a persistent backend error.
            else if (++failedReads >= 3 && browser == null) { failedReads = 0; Initialize(); }
        }
        finally
        {
            polling = false;
            if (!quitting && !ready && (generation != revision || refreshPending)) PollStrip();
        }
    }
}
