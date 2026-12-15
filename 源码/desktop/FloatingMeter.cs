using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// One visible layered strip. A small owned hit target keeps only the lock
// clickable while the entire content surface passes through across processes.
internal sealed partial class FloatingMeter : Form
{
    internal event Action OpenMain;
    internal event Action<Point> MovedByUser;
    internal event Action ToggleBoost;
    internal event Action Dismiss;
    internal event Action LockRequested;
    internal string DockPreset { get; private set; }

    internal event Action PinDetails;
    internal event Action RequestRefresh;
    internal event Action<bool> ChooseTool;
    internal MeterPalette Palette = MeterPalette.Default;
    internal Rectangle StripBounds { get { return new Rectangle(anchor.X,anchor.Y,Px(StripWidth),Px(Header)); } }
    private bool Dual { get { return !String.IsNullOrEmpty(Summary.peerName); } }
    internal StripReading Summary = new StripReading();
    // Switching between tools or metrics must never change the dock or unlock target.
    private const int W = 454, Header = 46, Extra = 272;
    private const int ToolEnd = 116, FocusToolEnd = 135, PeerStart = 304;
    private string dualLeft = "quota", dualRight = "quota", dualRate = "both", singleRate = "both";
    private bool ShowRate { get { return Dual || primary == "rate" || secondary == "rate"; } }
    private bool RateFirst { get { return !Dual && primary == "rate" && singleRate != "number"; } }
    private int StripWidth { get { return W; } }
    private string primary = "quota", secondary = "smart";
    private bool sessions, selecting;
    internal void FinishSelection()
    {
        selecting=false;
        if (locked||!Visible||!compact)return;
        // Native menus can consume the MouseLeave that would normally dismiss this popup.
        entered=StripBounds.Contains(Cursor.Position);
        shrinkAt=expandAt=0;
        Expand(false);
        RefreshSurface();
    }
    private UnlockTarget unlock;
    private readonly Timer frames = new Timer();
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly Font valueFont = new Font("Segoe UI Semibold", 17, FontStyle.Regular, GraphicsUnit.Pixel);
    private readonly Font rateFont = new Font("Segoe UI Semibold", 18, FontStyle.Regular, GraphicsUnit.Pixel);
    private readonly Font smallFont = new Font("Microsoft YaHei UI", 12, FontStyle.Regular, GraphicsUnit.Pixel);
    private readonly Font metricFont = new Font("Segoe UI Semibold", 14, FontStyle.Regular, GraphicsUnit.Pixel);
    private readonly Font actionFont = new Font("Microsoft YaHei UI", 13, FontStyle.Regular, GraphicsUnit.Pixel);

    private string rate = "—", quota = "—", provider = "暂无快照";
    private double oldRate, oldQuota;
    private long rateStart = -1000, quotaStart = -1000, shrinkAt, expandAt;
    private bool boost, compact = true, reduced, snap = true, upward, entered, dragging, pressed;
    private bool locked, placing;
    private int zoom = 100;
    private float dpi = 96, scale = 1, detailRatio = 1, expansion, origin, target;
    private long travel = -1000;
    private byte alpha = 255;
    // Always save the reading strip, not the temporarily expanded bounds.
    private Rectangle workArea;
    private Point anchor, preferred, downScreen, downAnchor;
    private enum Zone { Body, Open, Close, Boost, Plot, Lock, SummaryTab, RecentTab, SignalTab, Pin, Refresh, Tool, Peer }
    private Zone hover, down;

    internal FloatingMeter()
    {
        SetStyle(ControlStyles.StandardClick | ControlStyles.StandardDoubleClick, true);
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        Text = "Infinite Token · 悬浮窗";
        ClientSize = new Size(W, Header);
        frames.Tick += (s, e) => RefreshSurface();
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams p = base.CreateParams;
            p.ExStyle |= 0x08000000 | 0x00080000 | 0x00000080; // NOACTIVATE | LAYERED | TOOLWINDOW
            if (locked) p.ExStyle |= 0x20; // WS_EX_TRANSPARENT passes input to other applications.
            if (TopMost) p.ExStyle |= 0x00000008; // honor pinning before the handle exists
            return p;
        }
    }

    internal void Configure(bool pinned, int opacityPercent, bool compact, bool reducedMotion, bool snap,
                            bool locked = false, int scalePercent = 100, string first = "quota", string last = "smart",
                            string singleRate = "both", string dualLeft = "quota", string dualRight = "quota", string dualRate = "both")
    {
        int nextZoom = Math.Max(85, Math.Min(130, scalePercent));
        bool resize = this.locked != locked || zoom != nextZoom;
        zoom = nextZoom;
        primary = first; secondary = last;
        this.singleRate = singleRate;
        this.dualLeft = dualLeft;
        this.dualRight = dualRight;
        this.dualRate = dualRate;
        if (this.locked != locked)
        {
            this.locked = locked;
            pressed = dragging = false;
            if (!locked && unlock != null) unlock.Hide();
            if (Capture) Capture = false;
            entered = false;
            hover = down = Zone.Body;
            Cursor = Cursors.Default;
            expansion = target = origin = 0;
            if (IsHandleCreated) UpdateStyles();
            if (locked) sessions = false;
        }
        TopMost = pinned;
        alpha = (byte)Math.Round(255 * Math.Max(1, Math.Min(100, opacityPercent)) / 100.0);
        this.snap = snap;
        this.compact = compact;
        reduced = reducedMotion;
        if (locked || !compact) expandAt = shrinkAt = 0;
        Expand(!locked && (!compact || (!selecting && entered && expandAt == 0)));
        if (resize && !workArea.IsEmpty) Place(preferred, DockPreset);
        else RefreshSurface();
    }

    private int Px(float value) { return (int)Math.Round(value * scale); }

    internal void Place(Point? saved, string preset = null)
    {
        if (placing) return;
        Rectangle area = Screen.FromPoint(saved ?? Cursor.Position).WorkingArea;
        using (Graphics g = CreateGraphics()) dpi = g.DpiX;
        Position(saved ?? area.Location, area, false, preset ?? (saved.HasValue ? "custom" : "top-right"));
        RefreshSurface();
    }

    private static int Clamp(int value, int low, int high)
    {
        return Math.Max(low, Math.Min(high, value));
    }

    // Anchor the visible strip, not the temporary expanded panel. Preserve the
    // requested point when changing size so shrinking can reverse any clamping.
    private void Position(Point proposed, Rectangle area, bool magnet, string preset)
    {
        if (area.Width < 1 || area.Height < 1) return;
        workArea = area;
        // The persistent strip keeps its user-selected scale. Only the open
        // details have to fit above OR below it, never both at the same time.
        scale = Math.Min(dpi / 96f * zoom / 100f,
            Math.Min(area.Width / (float)StripWidth, area.Height / (float)Header));
        int right = area.Right - Px(StripWidth), bottom = area.Bottom - Px(Header);
        int cx = area.Left + (right - area.Left) / 2, cy = area.Top + (bottom - area.Top) / 2;
        int x = Clamp(proposed.X, area.Left, right), y = Clamp(proposed.Y, area.Top, bottom);
        int near = Px(18), margin = Px(5);
        if (magnet && snap)
        {
            string horizontal = x - area.Left <= near ? "left" : right - x <= near ? "right" : null;
            string vertical = y - area.Top <= near ? "top" : bottom - y <= near ? "bottom" : null;
            if (horizontal != null) x = horizontal == "left" ? area.Left + margin : right - margin;
            if (vertical != null) y = vertical == "top" ? area.Top + margin : bottom - margin;
            if (horizontal != null && vertical != null) preset = vertical + "-" + horizontal;
            else if (horizontal != null && Math.Abs(y - cy) <= near) preset = horizontal;
            else if (vertical != null && Math.Abs(x - cx) <= near) preset = vertical;
        }
        switch (preset)
        {
            case "top": case "bottom": case "left": case "right":
            case "top-left": case "top-right": case "bottom-left": case "bottom-right":
                x = preset.Contains("left") ? area.Left + margin : preset.Contains("right") ? right - margin : cx;
                y = preset.Contains("top") ? area.Top + margin : preset.Contains("bottom") ? bottom - margin : cy;
                break;
            default: preset = "custom"; break;
        }
        DockPreset = preset;
        // An arbitrary point snapped along an edge is not a named preset.
        // Persist its monitor's last work-area pixel on the snapped axis:
        // it remains on the same display and aligned after a lock or resize.
        if (!magnet && preset == "custom")
        {
            if (proposed.X == area.Right - 1) x = right - margin;
            if (proposed.Y == area.Bottom - 1) y = bottom - margin;
        }
        anchor = new Point(Clamp(x, area.Left, right), Clamp(y, area.Top, bottom));
        preferred = magnet || preset != "custom" ? anchor : proposed;
        if (magnet && snap && preset == "custom")
        {
            if (x == right - margin) preferred.X = area.Right - 1;
            if (y == bottom - margin) preferred.Y = area.Bottom - 1;
        }
        int above = anchor.Y - area.Top, below = area.Bottom - anchor.Y - Px(Header);
        upward = below < Px(Extra) && above > below;
        // At side-centre on a short screen, scale only the details with
        // their hit targets. Opening must not push the strip off the pointer.
        detailRatio = Math.Min(1f, Math.Max(above,below) / (scale * Extra));
        LayoutSurface();
    }

    private void LayoutSurface()
    {
        if (placing || workArea.IsEmpty) return;
        int height = Px(Header + expansion * Extra * detailRatio);
        int y = Clamp(anchor.Y - (upward ? height - Px(Header) : 0), workArea.Top, workArea.Bottom - height);
        placing = true;
        try { Bounds = new Rectangle(anchor.X, y, Px(StripWidth), height); }
        finally { placing = false; }
        SyncUnlock();

    }

    private static double Number(string s)
    {
        double v;
        return Double.TryParse(s.Trim('≈', '%', ' '), NumberStyles.Number, CultureInfo.InvariantCulture, out v)
            ? v : Double.NaN;
    }

    private static double Ease(double t)
    {
        t = Math.Min(1, Math.Max(0, t));
        return 1 - (1 - t) * (1 - t) * (1 - t);
    }

    private double Tween(double start, string end, long since)
    {
        double v = Number(end);
        if (reduced || Double.IsNaN(start)) return v;
        return start + (v - start) * Ease((clock.ElapsedMilliseconds - since) / 500.0);
    }

    internal void UpdateReading(string rate, string quota, string provider, string today, string cost, bool boost)
    {
        long now = clock.ElapsedMilliseconds;
        if (rate != this.rate)
        {
            oldRate = Tween(oldRate, this.rate, rateStart);
            rateStart = now;
        }
        if (quota != this.quota || provider != this.provider)
        {
            oldQuota = provider == this.provider ? Tween(oldQuota, this.quota, quotaStart) : Double.NaN;
            quotaStart = now;
        }
        this.rate = rate;
        this.quota = quota;
        this.provider = provider;
        this.boost = boost;
        AccessibleName = String.Format("全部工具总速率 {0} Token/秒，{1} 剩余 {2}，{3} 今日 {4} Token，API折算 {5}",
            rate, provider, quota, Summary.sourceName, Summary.toolTokens, Summary.toolCost);
        UpdateSignals(now);
        if (Dual) AccessibleName += "，" + Summary.peerName + " " + Summary.peerPeriod + " 剩余 " + Summary.peerQuota
            + "，今日 " + Summary.peerTokens + " Token，API折算 " + Summary.peerCost;
        if (Dual && Summary.leftLabel!="" && Summary.rightLabel!="")
            AccessibleName += "，左侧副标题 " + Summary.leftLabel + "，右侧副标题 " + Summary.rightLabel;
        if (LowBalance(false)) AccessibleName += "，" + Summary.sourceName + " 额度不足";
        if (Dual && LowBalance(true)) AccessibleName += "，" + Summary.peerName + " 额度不足";
        RefreshSurface();
    }

    private void Expand(bool show)
    {
        shrinkAt = 0;
        float to = show ? 1 : 0;
        if (target == to) return;
        if (show && signals && (Summary.activity.waiting > 0 || (Dual && Summary.peerActivity.waiting > 0))) {
            signalTab = true;
            sessions = false;
        }
        origin = expansion;
        target = to;
        travel = clock.ElapsedMilliseconds;
    }

    protected override void OnVisibleChanged(EventArgs e)
    {
        base.OnVisibleChanged(e);
        if (!Visible)
        {
            if (unlock != null) unlock.Hide();
            frames.Stop();
            selecting = entered = dragging = pressed = false;
            hover = Zone.Body;
            expandAt = shrinkAt = 0;
            return;
        }
        expansion = target = origin = compact || locked ? 0 : 1;
        LayoutSurface();
        RefreshSurface();
    }

    private void RefreshSurface()
    {
        if (!Visible || !IsHandleCreated || IsDisposed) return;
        long now = clock.ElapsedMilliseconds;
        if (expandAt > 0 && now >= expandAt && !Capture)
        {
            expandAt = 0;
            if (entered && !locked) Expand(true);
        }
        if (shrinkAt > 0 && now >= shrinkAt && !Capture && (ContextMenuStrip == null || !ContextMenuStrip.Visible))
            Expand(false);
        if (expansion != target)
        {
            expansion = reduced ? target : origin + (target - origin) * (float)Ease((now - travel) / 210.0);
            LayoutSurface();
        }
        Present();
        SyncUnlock();
        // Hidden rate changes must not spin up the animation loop on every sample.
        bool tweening = !reduced && (expansion != target ||
            (ShowRate && (Dual?dualRate:singleRate)!="curve" && !Double.IsNaN(oldRate) && now - rateStart < 500) ||
            (!Double.IsNaN(oldQuota) && now - quotaStart < 500));
        bool glow = boost && !reduced && Number(rate) > 0;
        // No background animation clock when idle, hidden or using reduced motion.
        int interval = tweening ? 24 : 85;
        if (frames.Interval != interval) frames.Interval = interval;
        frames.Enabled = tweening || glow || shrinkAt > 0 || expandAt > 0 || SignalsAnimating();
    }

    private Zone Hit(Point client)
    {
        if (locked) return Zone.Body;
        float x = client.X / scale;
        float y = client.Y / scale - (upward ? Extra * expansion * detailRatio : 0);
        if (y >= 0 && y <= Header)
        {
            if (x >= W - 38) return Zone.Lock;
            // Keep both readouts available for dragging and double-clicking.
            if (Dual && x >= PeerStart && x < PeerStart+45) return Zone.Peer;
            if (RateFirst && y >= Header/2 && x >= 45) return Zone.Body;
            if (x < (Dual ? 45 : RateFirst ? FocusToolEnd : ToolEnd)) return Zone.Tool;
            return Zone.Body;
        }
        if (expansion > .95f && detailRatio > 0)
        {
            x = (x - (1 - detailRatio) * W / 2) / detailRatio;
            if (x < 0 || x > W) return Zone.Body;
            float dy = upward ? y / detailRatio + Extra : (y - Header) / detailRatio;
            if (dy >= 0 && dy < 42)
            {
                if (x >= W - 42) return Zone.Close;
                if (x >= W - 74) return Zone.Refresh;
                if (x >= W - 106) return Zone.Pin;
                if (x > 9 && x < 86) return Zone.SummaryTab;
                if (x >= 86 && x < 168) return Zone.RecentTab;
                if (signals && x >= 168 && x < 243) return Zone.SignalTab;
            }
            if (dy >= 230 && dy <= 270) return x >= W - 92 ? Zone.Boost : Zone.Open;
            if (dy >= 42 && dy < 230) return Zone.Plot;
        }
        return Zone.Body;
    }

    protected override void OnMouseEnter(EventArgs e)
    {
        if (locked) return;
        base.OnMouseEnter(e);
        entered = true;
        shrinkAt = 0;
        if (compact && !Capture && !selecting)
        {
            if (expansion > 0) Expand(true);
            else expandAt = clock.ElapsedMilliseconds + 320;
        }
        RefreshSurface();
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        if (locked) return;
        base.OnMouseLeave(e);
        entered = false;
        expandAt = 0;
        hover = Zone.Body;
        if (compact && target > 0) shrinkAt = clock.ElapsedMilliseconds + 240;
        RefreshSurface();
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (locked) return;
        base.OnMouseDown(e);
        pressed = e.Button == MouseButtons.Left && e.Clicks == 1;
        if (!pressed) return;
        downScreen = Cursor.Position;
        downAnchor = anchor;
        down = Hit(e.Location);
        expandAt = 0;
        Capture = true;
        RefreshSurface();
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (locked) return;
        base.OnMouseMove(e);
        if (pressed && Capture && e.Button == MouseButtons.Left)
        {
            Point p = Cursor.Position;
            int dx = p.X - downScreen.X, dy = p.Y - downScreen.Y;
            if (!dragging && (Math.Abs(dx) > Px(4) || Math.Abs(dy) > Px(4)))
            {
                dragging = true;
                Cursor = Cursors.SizeAll;
            }
            if (dragging)
            {
                bool wasUpward = upward;
                float previousScale = scale, previousDetails = detailRatio;
                Position(new Point(downAnchor.X + dx, downAnchor.Y + dy), Screen.FromPoint(p).WorkingArea, true, "custom");
                if (upward != wasUpward || previousScale != scale || previousDetails != detailRatio) RefreshSurface();
            }
            return;
        }
        Zone z = Hit(e.Location);
        if (hover == z) return;
        hover = z;
        Cursor = z == Zone.Body || z == Zone.Plot ? Cursors.Default : Cursors.Hand;
        RefreshSurface();
    }

    protected override void OnMouseCaptureChanged(EventArgs e)
    {
        base.OnMouseCaptureChanged(e);
        if (!pressed || Capture) return;
        // Another window took capture before a mouse-up. Never let a stale
        // drag suppress the next click or move the strip on re-entry.
        pressed = dragging = false;
        Cursor = Cursors.Default;
        entered = Bounds.Contains(Cursor.Position);
        if (!entered && compact) Expand(false);
        RefreshSurface();
    }

    protected override void OnMouseDoubleClick(MouseEventArgs e)
    {
        if (locked) return;
        base.OnMouseDoubleClick(e);
        if (e.Button == MouseButtons.Left && (Hit(e.Location) == Zone.Body || Hit(e.Location) == Zone.Plot)
            && OpenMain != null) OpenMain();
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        if (locked) return;
        base.OnMouseUp(e);
        if (e.Button != MouseButtons.Left || !pressed) return;
        pressed = false;
        Capture = false;
        if (dragging)
        {
            dragging = false;
            Cursor = Cursors.Default;
            if (MovedByUser != null) MovedByUser(preferred);
            entered = Bounds.Contains(Cursor.Position);
            if (!entered && compact) Expand(false);
            RefreshSurface();
            return;
        }
        RefreshSurface();
        if (Hit(e.Location) != down) return;
        if ((down == Zone.Tool || down == Zone.Peer) && ChooseTool != null)
        {
            if (compact) { expandAt = 0; Expand(false); RefreshSurface(); }
            selecting=true;
            ChooseTool(down==Zone.Peer);
            return;
        }
        if (down == Zone.Refresh && RequestRefresh != null) RequestRefresh();
        if (down == Zone.Pin && PinDetails != null) PinDetails();
        if (down == Zone.RecentTab || down == Zone.SummaryTab || down == Zone.SignalTab) {
            sessions = down == Zone.RecentTab;
            signalTab = down == Zone.SignalTab;
            RefreshSurface();
        }
        if (down == Zone.Body && compact) { Expand(true); RefreshSurface(); }
        if (down == Zone.Lock && LockRequested != null) LockRequested();
        if (down == Zone.Open && OpenMain != null) OpenMain();
        if (down == Zone.Close && Dismiss != null) Dismiss();
        if (down == Zone.Boost && ToggleBoost != null) ToggleBoost();
    }

    // WS_EX_TRANSPARENT on a layered HWND reliably passes through even to
    // other applications. HTTRANSPARENT alone only works on the same thread.
    // This owned, non-activating 32px hit area sits exactly on the drawn lock.
    private sealed class UnlockTarget : Form
    {
        private readonly FloatingMeter strip;
        internal UnlockTarget(FloatingMeter owner)
        {
            strip = owner;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            AutoScaleMode = AutoScaleMode.None;
            AccessibleRole = AccessibleRole.PushButton;
            AccessibleName = Text = "解锁悬浮窗";
            Cursor = Cursors.Hand;
            Opacity = .01;
            BackColor = Color.Gray;
        }
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get {
                CreateParams p = base.CreateParams;
                p.ExStyle |= 0x08000000 | 0x80;
                return p;
            }
        }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == 0x0021) { m.Result = (IntPtr)3; return; }
            base.WndProc(ref m);
        }
        protected override void OnMouseEnter(EventArgs e)
        {
            base.OnMouseEnter(e);
            strip.hover = Zone.Lock;
            strip.RefreshSurface();
        }
        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            strip.hover = Zone.Body;
            strip.RefreshSurface();
        }
        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (e.Button == MouseButtons.Left && ClientRectangle.Contains(e.Location)
                && strip.locked && strip.LockRequested != null) strip.LockRequested();
        }
    }

    private void SyncUnlock()
    {
        if (!Visible || !locked || placing || IsDisposed || Disposing || workArea.IsEmpty) return;
        if (unlock == null || unlock.IsDisposed) unlock = new UnlockTarget(this);
        if (unlock.TopMost != TopMost) unlock.TopMost = TopMost;
        Rectangle r = new Rectangle(Left + Px(W-37), Top + Px(6), Px(32), Px(34));
        if (unlock.Bounds != r) unlock.Bounds = r;
        if (!unlock.Visible) unlock.Show(this);
    }

    private static GraphicsPath Rounded(float x, float y, float w, float h, float radius)
    {
        GraphicsPath path = new GraphicsPath();
        float d = radius * 2;
        path.AddArc(x, y, d, d, 180, 90);
        path.AddArc(x + w - d, y, d, d, 270, 90);
        path.AddArc(x + w - d, y + h - d, d, d, 0, 90);
        path.AddArc(x, y + h - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    private static void Label(Graphics g, string s, Font font, Color color, float x, float y, float width)
    {
        using (Brush brush = new SolidBrush(color))
        using (StringFormat format = new StringFormat(StringFormat.GenericTypographic))
        {
            format.FormatFlags |= StringFormatFlags.NoWrap;
            format.Trimming = StringTrimming.EllipsisCharacter;
            float w = g.MeasureString(s, font, 1000, format).Width;
            float squeeze = Math.Max(.74f, Math.Min(1, width / Math.Max(w, 1)));
            GraphicsState state = g.Save();
            g.TranslateTransform(x, y + font.Size * (1 - squeeze) * .6f);
            g.ScaleTransform(squeeze, squeeze);
            // GDI+ may wrap the last CJK glyph at fractional DPI even with NoWrap set.
            // Fit once, then draw at a point so the last glyph never overprints the previous one.
            if(w * squeeze > width + .5f) {
                int count=s.Length;
                while(count>0 && g.MeasureString(s.Substring(0,count)+"…",font,1000,format).Width*squeeze>width)count--;
                if(count>0 && Char.IsHighSurrogate(s[count-1]))count--;
                s=s.Substring(0,count)+"…";
            }
            g.DrawString(s,font,brush,PointF.Empty,format);
            g.Restore(state);
        }
    }

    // Preserve exact readings at ordinary rates. Abbreviate only when the
    // number would otherwise render as a partial, misleading numeric value.
    private static string ShortNumber(double n)
    {
        if (n >= 1e16) return n.ToString("0.##E+0", CultureInfo.InvariantCulture);
        if (n >= 1e12) return (n / 1e12).ToString("0.#", CultureInfo.InvariantCulture) + "万亿";
        if (n >= 1e8) return (n / 1e8).ToString("0.##", CultureInfo.InvariantCulture) + "亿";
        return (n / 1e4).ToString("0.##", CultureInfo.InvariantCulture) + "万";
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct Blend
    {
        public byte operation, flags, opacity, perPixel;
    }

    [DllImport("user32.dll")]
    private static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr dest, ref Point at, ref Size size,
        IntPtr src, ref Point offset, int key, ref Blend blend, int flags);
    [DllImport("gdi32.dll")] private static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] private static extern IntPtr SelectObject(IntPtr dc, IntPtr obj);
    [DllImport("gdi32.dll")] private static extern bool DeleteObject(IntPtr obj);
    [DllImport("gdi32.dll")] private static extern bool DeleteDC(IntPtr dc);

    private void Present()
    {
        using (Bitmap bmp = new Bitmap(Width, Height, PixelFormat.Format32bppPArgb))
        {
            using (Graphics g = Graphics.FromImage(bmp)) DrawSurface(g);
            IntPtr dc = CreateCompatibleDC(IntPtr.Zero);
            IntPtr bits = IntPtr.Zero, previous = IntPtr.Zero;
            try
            {
                bits = bmp.GetHbitmap(Color.FromArgb(0));
                previous = SelectObject(dc, bits);
                Point position = Location, zero = Point.Empty;
                Size size = Size;
                // The reading surface becomes opaque on expansion to keep background text out of the labels.
                Blend blend = new Blend { opacity = (byte)Math.Round(alpha+(255-alpha)*expansion), perPixel = 1 };
                UpdateLayeredWindow(Handle, IntPtr.Zero, ref position, ref size, dc, ref zero, 0, ref blend, 2);
            }
            finally
            {
                if (previous != IntPtr.Zero) SelectObject(dc, previous);
                if (bits != IntPtr.Zero) DeleteObject(bits);
                if (dc != IntPtr.Zero) DeleteDC(dc);
            }
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        // PrintWindow and accessibility previews paint into their own device context.
        DrawSurface(e.Graphics);
    }

    protected override void WndProc(ref Message m)
    {
        if (locked)
        {
            if (m.Msg == 0x0084) { m.Result = (IntPtr)(-1); return; } // HTTRANSPARENT
            if (m.Msg == 0x007B || (m.Msg >= 0x0200 && m.Msg <= 0x020E)) return;
        }
        if (m.Msg == 0x0021) { m.Result = (IntPtr)3; return; } // MA_NOACTIVATE
        base.WndProc(ref m);
        if (Visible && (m.Msg == 0x007E || m.Msg == 0x02E0 || (m.Msg == 0x001A && m.WParam == (IntPtr)47)))
            Place(preferred, DockPreset); // display topology, DPI or work-area changes
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            if (unlock != null) unlock.Dispose();
            foreach (Image image in marks.Values) image.Dispose();
            frames.Dispose();
            smallFont.Dispose();
            valueFont.Dispose();
            rateFont.Dispose();
            metricFont.Dispose();
            actionFont.Dispose();
        }
        base.Dispose(disposing);
    }
}
