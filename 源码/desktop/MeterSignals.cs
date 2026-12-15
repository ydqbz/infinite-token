using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Media;
using System.Threading;

internal sealed partial class FloatingMeter
{
    internal bool signals = true, signalMotion = true, signalSound = false;
    internal string askTone = "system", doneTone = "system";
    internal int lowQuota = 10;
    private bool signalTab;
    // The same alert can arrive in several consecutive samples, or switch sides.
    private readonly Dictionary<string,long> receivedSignals = new Dictionary<string,long>();
    private readonly Dictionary<string,long> flashedAt = new Dictionary<string,long>();
    internal Action<bool> PlaySignal { get; set; }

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
        // Dedupe even muted events, then prioritize the audible question.
        ask = ask && askTone != "silent";
        done = done && doneTone != "silent";
        if (Visible && signals && signalSound && (ask || done)) {
            try {
                if (PlaySignal != null) PlaySignal(ask);
                else SignalTone.Play(ask ? askTone : doneTone, ask);
            }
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

// Preview and live alerts share a single output. No timers, files, or audio
// resources are needed while idle. At most one further alert can be queued.
internal static class SignalTone
{
    private static readonly object gate = new object();
    private static readonly Dictionary<string,byte[]> clips = new Dictionary<string,byte[]>();
    private static Action next;
    private static bool busy, nextPreview;

    internal static bool Valid(string tone)
    {
        return tone == "system" || tone == "chime" || tone == "wood" ||
               tone == "drop" || tone == "bell" || tone == "silent";
    }

    internal static void Play(string tone, bool ask, bool preview = false)
    {
        if (tone == "silent" || !Valid(tone)) return;
        lock (gate) {
            if (preview && next != null && !nextPreview) return;
            next = () => Output(tone,ask);
            nextPreview = preview;
            if (!busy) busy = ThreadPool.QueueUserWorkItem(Drain);
        }
    }

    private static void Drain(object state)
    {
        for (;;) {
            Action play;
            lock (gate) {
                play = next;
                if (play == null) { busy = false; return; }
                next = null;
            }
            try { play(); }
            catch (InvalidOperationException) { } // No playback device.
            catch (TimeoutException) { }
            catch (IOException) { }
        }
    }

    private static void Output(string tone, bool ask)
    {
        if (tone == "system") {
            (ask ? SystemSounds.Exclamation : SystemSounds.Asterisk).Play();
            return;
        }
        // Only the output worker accesses these four short, immutable clips.
        byte[] clip;
        if (!clips.TryGetValue(tone,out clip)) clips[tone] = clip = Wave(tone);
        using (var stream = new MemoryStream(clip,false))
        using (var player = new SoundPlayer(stream))
            player.PlaySync();
    }

    private static double Note(double t, double hz, double decay)
    {
        return t <= 0 ? 0 : Math.Sin(2*Math.PI*hz*t)*Math.Exp(-decay*t)*Math.Min(1,t/.007);
    }

    // Mono 16-bit PCM. Each note has a soft attack and the last 30 ms taper
    // to digital silence, including the end of the overlapping two-note chime.
    private static byte[] Wave(string tone)
    {
        const int rate = 24000;
        int count = rate * (tone=="wood"?240:tone=="drop"?340:tone=="chime"?460:600) / 1000;
        using (var stream = new MemoryStream(44+count*2))
        using (var writer = new BinaryWriter(stream)) {
            writer.Write("RIFF".ToCharArray()); writer.Write(36+count*2);
            writer.Write("WAVEfmt ".ToCharArray()); writer.Write(16);
            writer.Write((short)1); writer.Write((short)1);
            writer.Write(rate); writer.Write(rate*2); writer.Write((short)2); writer.Write((short)16);
            writer.Write("data".ToCharArray()); writer.Write(count*2);
            for (int i = 0; i < count; i++) {
                double t = (double)i/rate, signal;
                switch (tone) {
                    case "chime":
                        signal = .72*Note(t,587.33,13) + .72*Note(t-.125,880,12);
                        break;
                    case "wood":
                        signal = 1.28*Note(t,493.88,24) + .44*Note(t,1358,54);
                        break;
                    case "drop":
                        double phase = 1046.5*t - 27*(1-Math.Exp(-18*t));
                        signal = Math.Sin(2*Math.PI*phase)*Math.Min(1,t/.009)*Math.Exp(-15*t);
                        break;
                    default: // Bell with slowly fading, inharmonic partials.
                        signal = .58*Note(t,880,6) + .24*Note(t,1367,10) + .12*Note(t,2115,16);
                        break;
                }
                double fade = Math.Min(1,(count-1-i)/(.030*rate));
                writer.Write((short)(9200*signal*fade));
            }
            return stream.ToArray();
        }
    }
}
