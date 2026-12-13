using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Reflection;
using System.Windows.Forms;

// Keep WinForms menu tracking, accessibility, arrow keys, Esc and outside clicks.
// Only the source picker also dismisses on pointer departure.
internal sealed class MeterMenu : ContextMenuStrip
{
    private readonly Timer departure = new Timer { Interval = 65 };
    private readonly Dictionary<string,Image> logos = new Dictionary<string,Image>();
    private readonly Font body, glyph;
    private readonly float scale;
    private MeterPalette theme;
    private ToolStripMenuItem tabs;
    private Control strip;
    private bool second;
    private string primary, peer;
    private int away;
    private Point? keyboardAt;
    private bool? pressedTab;

    internal MeterMenu()
    {
        using (var dc = Graphics.FromHwnd(IntPtr.Zero)) scale = dc.DpiX / 96f;
        body = new Font("Microsoft YaHei UI", Math.Max(9.5f, SystemFonts.MenuFont.SizeInPoints));
        glyph = new Font("Segoe MDL2 Assets", 12f);
        Font = body;
        ShowCheckMargin = ShowImageMargin = ShowItemToolTips = false;
        Renderer = new Painter(this);
        departure.Tick += (s,e) => TrackPointer(Cursor.Position);
    }

    private int Px(float n) { return (int)Math.Round(n * scale); }

    internal void UseTheme(MeterPalette colors)
    {
        if (theme == colors) return;
        theme = colors;
        if (Visible) Invalidate();
    }

    internal ToolStripMenuItem Command(string title, string icon, Action action)
    {
        var row = new ToolStripMenuItem(title) { Tag = icon };
        if (action != null) row.Click += (s,e) => action();
        Items.Add(row);
        return row;
    }

    // ToolStripDropDownMenu reserves a left check gutter even when both
    // margins are off. Use explicit row insets so selection is centred.
    internal void Arrange()
    {
        int pad = Px(6), width = Px(194);
        foreach (ToolStripItem item in Items)
            width = Math.Max(width, TextRenderer.MeasureText(item.Text, body).Width + Px(72));
        MinimumSize = new Size(width + 2*pad, 0);
        for (int i = 0; i < Items.Count; i++)
        {
            var row = Items[i];
            row.Margin = new Padding(pad, i == 0 ? pad - Padding.Top : 0,
                pad, i == Items.Count-1 ? pad - Padding.Bottom : 0);
            row.AutoSize = false;
            row.Size = new Size(width, row is ToolStripSeparator ? Px(9) : Math.Max(Px(34), body.Height + Px(10)));
        }
    }

    internal void SetTools(string[] tools, Action<bool,string> choose)
    {
        tabs = Command("切换显示工具", "tabs", null);
        tabs.MouseDown += (s,e) => pressedTab = e.X >= tabs.Width / 2;
        foreach (string tool in tools)
        {
            string id = tool;
            Command(id == "auto" ? "自动选择" : id, id, () => choose(second, id));
            string name = id == "Codex" ? "codex" : id == "Claude Code" ? "claude" :
                          id == "Antigravity" ? "antigravity" : id == "TRAE CN" ? "trae" : null;
            if (name != null)
                using (var file = Assembly.GetExecutingAssembly().GetManifestResourceStream(name + ".png"))
                if (file != null) using (var image = Image.FromStream(file)) logos[id] = new Bitmap(image);
        }
        Items.Add(new ToolStripSeparator());
        Command("只显示一个工具", "none", () => choose(true, "none"));
        Arrange();
    }

    private void SwitchTo(bool secondary)
    {
        second = secondary;
        tabs.AccessibleName = second ? "第二个工具，切换到主工具" : "主工具，切换到第二个工具";
        foreach (ToolStripItem item in Items)
        {
            var row = item as ToolStripMenuItem;
            if (row == null || row == tabs) continue;
            string id = (string)row.Tag;
            row.Checked = id == (second ? peer : primary);
            row.Enabled = id == "auto" || id != (second ? primary : peer);
            if (id == "none") row.Enabled = second;
        }
        Invalidate();
    }

    internal void ShowTools(Control owner, Rectangle anchor, bool secondary, string first, string last)
    {
        if (Visible) Close();
        strip = owner;
        primary = first;
        peer = last;
        SwitchTo(secondary);
        var area = Screen.FromRectangle(anchor).WorkingArea;
        var size = GetPreferredSize(Size.Empty);
        int x = secondary ? anchor.Right - size.Width : anchor.Left;
        int y = anchor.Bottom + Px(4);
        if (y + size.Height > area.Bottom) y = anchor.Top - Px(4) - size.Height;
        x = Math.Max(area.Left, Math.Min(area.Right - size.Width, x));
        Show(owner, owner.PointToClient(new Point(x, Math.Max(area.Top, y))));
        if (Visible) departure.Start();
    }

    // Keep the selector open when switching slots. A real choice completes
    // normally, so it closes just like a regular keyboard or pointer menu.
    protected override void OnItemClicked(ToolStripItemClickedEventArgs e)
    {
        if (e.ClickedItem == tabs)
        {
            SwitchTo(pressedTab ?? !second);
            pressedTab = null;
            return;
        }
        base.OnItemClicked(e);
    }

    protected override bool ProcessDialogKey(Keys keyData)
    {
        keyboardAt = Cursor.Position;
        if (strip != null)
        {
            pressedTab = null;
            if (keyData == Keys.Left || keyData == Keys.Right)
            {
                SwitchTo(keyData == Keys.Right);
                return true;
            }
        }
        return base.ProcessDialogKey(keyData);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (keyboardAt.HasValue && keyboardAt != Cursor.Position) keyboardAt = null;
        base.OnMouseMove(e);
    }

    private void TrackPointer(Point p)
    {
        if (strip == null || !strip.Visible) { Close(); return; }
        if (keyboardAt == p) return;
        keyboardAt = null;
        if (Rectangle.Inflate(Bounds, Px(4), Px(4)).Contains(p) || strip.Bounds.Contains(p)) away = 0;
        else if (++away >= 3) Close();
    }

    protected override void OnClosed(ToolStripDropDownClosedEventArgs e)
    {
        departure.Stop();
        strip = null;
        away = 0;
        keyboardAt = null;
        pressedTab = null;
        base.OnClosed(e);
    }

    private static GraphicsPath Outline(Rectangle r, int radius)
    {
        var path = new GraphicsPath();
        int d = Math.Min(Math.Min(r.Width, r.Height), 2 * radius);
        path.AddArc(r.Left, r.Top, d, d, 180, 90);
        path.AddArc(r.Right - d, r.Top, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        path.AddArc(r.Left, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    protected override void OnSizeChanged(EventArgs e)
    {
        base.OnSizeChanged(e);
        if (scale > 0 && Width > 1 && Height > 1)
            using (var path = Outline(ClientRectangle, Px(12))) Region = new Region(path);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            departure.Dispose();
            foreach (Image logo in logos.Values) logo.Dispose();
            body.Dispose();
            glyph.Dispose();
        }
        base.Dispose(disposing);
    }

    private sealed class Painter : ToolStripRenderer
    {
        private readonly MeterMenu menu;
        private bool system { get { return SystemInformation.HighContrast || menu.theme == null; } }
        private Color bg { get { return system ? SystemColors.Menu : menu.theme.Panel; } }
        private Color ink { get { return system ? SystemColors.MenuText : menu.theme.Ink; } }
        private Color line { get { return system ? SystemColors.MenuText : menu.theme.Line; } }
        private Color accent { get { return system ? SystemColors.MenuText : menu.theme.Accent; } }
        private int P(float n) { return menu.Px(n); }

        internal Painter(MeterMenu target) { menu = target; }

        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
        {
            e.Graphics.Clear(bg);
        }

        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            Rectangle r = menu.ClientRectangle;
            r.Inflate(-1,-1);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (var edge = new Pen(line))
            using (var path = Outline(r,P(12))) e.Graphics.DrawPath(edge,path);
        }

        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            int y = e.Item.Height / 2;
            using (var pen = new Pen(line)) e.Graphics.DrawLine(pen,P(10),y,e.Item.Width-P(10),y);
        }

        private static void Box(Graphics g, Color color, Rectangle r, int radius)
        {
            using (var path = Outline(r,radius))
            using (var brush = new SolidBrush(color)) g.FillPath(brush,path);
        }

        private static void Text(Graphics g, string text, Font font, Rectangle bounds, Color ink, bool centered = true)
        {
            using (var style = new StringFormat(StringFormat.GenericTypographic))
            using (var fill = new SolidBrush(ink))
            {
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                style.LineAlignment = StringAlignment.Center;
                if (centered) style.Alignment = StringAlignment.Center;
                style.FormatFlags |= StringFormatFlags.NoWrap;
                g.DrawString(text,font,fill,bounds,style);
            }
        }

        private void Tabs(Graphics g, Rectangle r, bool focused)
        {
            r.Inflate(-P(1), -P(2));
            Box(g, system ? bg : menu.theme.Track, r, P(8));
            r.Inflate(-P(2), -P(2));
            r.Width /= 2;
            for(int i=0; i<2; i++)
            {
                bool active = (i == 1) == menu.second;
                if (active) Box(g,system ? SystemColors.Highlight : bg,r,P(6));
                Color text = active ? (system ? SystemColors.HighlightText : accent) : ink;
                Text(g, i==0 ? "主工具" : "第二个工具", menu.body, r, text);
                if (focused && active)
                    using (var edge = new Pen(accent))
                    using (var path = Outline(r,P(6))) g.DrawPath(edge,path);
                r.X += r.Width;
            }
        }

        private void IconAt(Graphics g, string key, Color color, Rectangle area)
        {
            Image logo;
            if (menu.logos.TryGetValue(key,out logo))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.DrawImage(logo,area);
                return;
            }
            string icon;
            switch (key)
            {
                case "home": icon="\uE80F"; break;
                case "lock": icon="\uE72E"; break;
                case "unlock": icon="\uE785"; break;
                case "exit": icon="\uE7E8"; break;
                case "settings": icon="\uE713"; break;
                case "auto": icon="\uE895"; break;
                case "expand": icon="\uE740"; break;
                default:
                    var restore = g.Save();
                    g.TranslateTransform(area.Left,area.Top);
                    g.ScaleTransform(area.Width/18f, area.Height/18f);
                    using (var pen = new Pen(color,1.15f) { LineJoin = LineJoin.Round })
                    {
                        if (key == "boost") g.DrawPolygon(pen,new Point[]{new Point(10,1),new Point(3,10),
                            new Point(8,10),new Point(7,17),new Point(15,7),new Point(10,7)});
                        else if (key == "pin") {
                            g.DrawPolygon(pen,new Point[]{new Point(5,2),new Point(13,2),new Point(12,8),
                                new Point(15,11),new Point(3,11),new Point(6,8)});
                            g.DrawLine(pen,9,11,9,17);
                        }
                        else {
                            using (var frame = Outline(new Rectangle(1,2,16,14),2)) g.DrawPath(pen,frame);
                            if (key == "none") g.DrawLine(pen,1,6,17,6);
                            else using (var fill = new SolidBrush(color)) g.FillRectangle(fill,8,8,7,6);
                        }
                    }
                    g.Restore(restore);
                    return;
            }
            Text(g, icon, menu.glyph, area, color);
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e) { }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            var g = e.Graphics;
            var item = (ToolStripMenuItem)e.Item;
            string key = item.Tag as string;
            bool hot = item.Enabled && item.Selected;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            var r = new Rectangle(0,0,item.Width,item.Height);
            if (item == menu.tabs) { Tabs(g,r,hot); return; }
            Color active = system && hot ? SystemColors.HighlightText : accent;
            Color text = !item.Enabled ? (system ? SystemColors.GrayText : menu.theme.Muted)
                : system && hot ? SystemColors.HighlightText : ink;
            if (hot)
            {
                Box(g,system ? SystemColors.Highlight : menu.theme.Hover,r,P(7));
                if (menu.keyboardAt != null)
                    using (var edge = new Pen(active))
                    using (var path = Outline(Rectangle.Inflate(r,-1,-1),P(7))) g.DrawPath(edge,path);
            }
            int y = (r.Height - P(18)) / 2;
            IconAt(g,key,hot || (item.Checked && item.Enabled) ? active : text,new Rectangle(P(10),y,P(18),P(18)));
            Text(g,item.Text,menu.body,new Rectangle(P(38),0,r.Width-P(66),r.Height),text,false);
            if (item.Checked)
                Text(g,"\uE73E",menu.glyph,new Rectangle(r.Width-P(30),0,P(20),r.Height),item.Enabled ? active : text);
        }
    }
}
