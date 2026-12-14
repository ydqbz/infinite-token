using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Media;

internal sealed partial class FloatingMeter
{
    internal bool signals = true, signalMotion = true, signalSound = false;
    private bool signalTab;
    // The same alert can arrive in several consecutive samples, or switch sides.
    private readonly Dictionary<string,long> receivedSignals = new Dictionary<string,long>();
    private readonly Dictionary<string,long> flashedAt = new Dictionary<string,long>();
    internal Action<bool> PlaySignal = question => {
        (question ? SystemSounds.Exclamation : SystemSounds.Asterisk).Play();
    };

    private bool FreshSignal(string source, string kind, string id, long now)
    {
        if (String.IsNullOrEmpty(id)) return false;
        string key = source + kind + id;
        if (receivedSignals.ContainsKey(key)) return false;
        receivedSignals[key] = now;
        if (signals && signalMotion && !reduced) flashedAt[source] = now;
        return true;
    }

    private void UpdateSignals(long now)
    {
        if (receivedSignals.Count > 32)
            foreach (string key in new List<string>(receivedSignals.Keys))
                if (now - receivedSignals[key] > 30000) receivedSignals.Remove(key);
        bool ask = false, done = false;
        for (int i = 0; i < (Dual ? 2 : 1); ++i) {
            var a = i == 0 ? Summary.activity : Summary.peerActivity;
            string source = i == 0 ? Summary.sourceName : Summary.peerName;
            ask |= a.waiting > 0 && FreshSignal(source, ":a", a.askId, now);
            done |= a.completed > 0 && FreshSignal(source, ":d", a.doneId, now);
            if (signals && a.details.Length > 0) AccessibleName += "，" + source + " " + String.Join("，",a.details);
        }
        // One sound per update. A question takes precedence over a completion.
        if (Visible && signals && signalSound && (ask || done)) {
            try { PlaySignal(ask); }
            catch (InvalidOperationException) { } // Missing system sound device.
        }
    }

    private double Pulse(bool peer)
    {
        long start;
        if (!signalMotion || reduced || !flashedAt.TryGetValue(peer ? Summary.peerName : Summary.sourceName, out start)) return 0;
        long elapsed = clock.ElapsedMilliseconds - start;
        return elapsed >= 1800 ? 0 : .5 - .5 * Math.Cos(elapsed * Math.PI / 450);
    }

    private bool SignalsAnimating()
    {
        if (!signals || reduced || !signalMotion) return false;
        for (int i = 0; i < (Dual ? 2 : 1); ++i) {
            var a = i == 0 ? Summary.activity : Summary.peerActivity;
            long start;
            if (a.running > 0 || ((a.completed > 0 || a.waiting > 0) &&
                flashedAt.TryGetValue(i == 0 ? Summary.sourceName : Summary.peerName, out start) &&
                clock.ElapsedMilliseconds - start < 1800)) return true;
        }
        return false;
    }

    private static Color BadgeColor(bool waiting)
    {
        return waiting ? Color.FromArgb(255,193,84) : Color.FromArgb(94,227,175);
    }

    private void DrawSignalHalo(Graphics g, bool peer)
    {
        var a = peer ? Summary.peerActivity : Summary.activity;
        double pulse = a.waiting + a.completed > 0 ? Pulse(peer) : 0;
        if (a.running == 0 && pulse == 0) return;
        double breath = !signalMotion || reduced ? .85 : .68 + .32*Math.Cos(clock.ElapsedMilliseconds*Math.PI/1230);
        double strength = a.running > 0 ? Math.Max(breath,pulse) : pulse;
        Color badge = BadgeColor(a.waiting > 0);
        double mix = a.running == 0 ? 1 : pulse;
        Color tint = Color.FromArgb((int)(Highlight.R*(1-mix)+badge.R*mix),
            (int)(Highlight.G*(1-mix)+badge.G*mix),(int)(Highlight.B*(1-mix)+badge.B*mix));
        // Limit the painted area to the logo. The 28px gauge still shows real quota.
        using (var brush = new SolidBrush(Color.FromArgb((int)(strength*62),tint)))
            g.FillEllipse(brush,12,9,28,28);
        using (var pen = new Pen(tint,1.6f)) {
            for (int r = 18; r >= 16; --r) {
                pen.Color = Color.FromArgb((int)(strength * (19-r)*(19-r)*21),tint);
                g.DrawEllipse(pen,26-r,23-r,r*2,r*2);
            }
        }
    }

    private void DrawSignalBadge(Graphics g, bool peer)
    {
        var a = peer ? Summary.peerActivity : Summary.activity;
        if (a.waiting == 0 && a.completed == 0) return;
        float r = 6.3f + (float)Pulse(peer)*.65f;
        Badge(g,a.waiting > 0,r);
        if (a.waiting > 0 && a.completed > 0) {
            g.TranslateTransform(0,-20);
            Badge(g,false,r);
            g.TranslateTransform(0,20);
        }
    }

    private static void Badge(Graphics g, bool waiting, float r)
    {
        Color dark = Color.FromArgb(31,26,39);
        using (var fill = new SolidBrush(BadgeColor(waiting)))
        using (var outline = new Pen(dark,1.1f))
        using (var pen = new Pen(dark,1.65f) { StartCap=LineCap.Round,EndCap=LineCap.Round,LineJoin=LineJoin.Round }) {
            g.FillEllipse(fill,36-r,33-r,r*2,r*2);
            g.DrawEllipse(outline,36-r,33-r,r*2,r*2);
            if (waiting) {
                g.DrawLine(pen,36,29.8f,36,33.4f);
                g.DrawLine(pen,36,36,36,36.25f);
            } else {
                g.DrawLines(pen,new[]{new PointF(33,33),new PointF(35.2f,35.2f),new PointF(39,30.9f)});
            }
        }
    }

    private void DrawSignalList(Graphics g)
    {
        int row = 0;
        for (int i = 0; i < (Dual ? 2 : 1); ++i) {
            var a = i == 0 ? Summary.activity : Summary.peerActivity;
            string source = i == 0 ? Summary.sourceName : Summary.peerName;
            foreach (string detail in a.details) {
                float y = 51 + 29 * row++;
                Label(g,source,actionFont,Highlight,18,y,97);
                Label(g,detail,actionFont,Ink,119,y,W-137);
            }
        }
        if (row == 0) CenterLabel(g,"暂无活动中的对话",actionFont,Muted,18,118,W-36);
    }
}
