using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Globalization;
using System.Reflection;

internal sealed partial class FloatingMeter
{
    private readonly Dictionary<string,Image> marks = new Dictionary<string,Image>();
    private Color Ink { get { return Palette.Ink; } }
    private Color Muted { get { return Palette.Muted; } }
    private Color Highlight { get { return Palette.Accent; } }
    private Color Track { get { return Palette.Track; } }
    private Color Live { get { return Palette.Accent; } }

    private static void Box(Graphics g,Color color,float x,float y,float w,float h,float r)
    {
        if (w <= 0 || h <= 0) return;
        using (GraphicsPath p = Rounded(x,y,w,h,Math.Min(r,Math.Min(w,h)/2)))
        using (Brush b = new SolidBrush(color)) g.FillPath(b,p);
    }

    // Usual labels fit unscaled. Avoid measuring them twice and saving a transform
    // for every animation frame. Keep the same fit/ellipsis path for long values.
    private static void AlignedLabel(Graphics g, string s, Font font, Color color, float x, float y,
                                     float width, bool right)
    {
        using (var format = new StringFormat(StringFormat.GenericTypographic))
        {
            float measured = g.MeasureString(s,font,1000,format).Width;
            if (measured > width) { Label(g,s,font,color,x,y,width); return; }
            float offset = (width-measured) * (right ? 1f : .5f);
            using (var brush = new SolidBrush(color))
                g.DrawString(s,font,brush,x+offset,y,format);
        }
    }

    private static void RightLabel(Graphics g,string text,Font font,Color c,float right,float y,float max)
    {
        AlignedLabel(g,text,font,c,right-max,y,max,true);
    }

    private static void CenterLabel(Graphics g, string s, Font font, Color color, float x, float y, float width)
    {
        AlignedLabel(g,s,font,color,x,y,width,false);
    }

    private string Percent(int index)
    {
        if (index >= Summary.windows.Length) return "—";
        string raw = Summary.windows[index].value;
        double n = index == 0 ? Tween(oldQuota,quota,quotaStart) : Number(raw);
        return FormatPercent(raw,n);
    }

    private string FormatPercent(string raw,double n)
    {
        if (Double.IsNaN(n)) return "—";
        return (raw.StartsWith("≈") ? "≈" : "") +
            n.ToString(boost ? "0.00" : "0.##", CultureInfo.InvariantCulture) + "%";
    }

    private int GaugeIndex(bool peer)
    {
        return (Dual ? (peer ? dualRight : dualLeft) : primary) == "second" ? 1 : 0;
    }

    private bool LowBalance(bool peer)
    {
        // Use the selected snapshot itself, never an intermediate tween frame.
        var rows = peer ? Summary.peerWindows : Summary.windows;
        int index = GaugeIndex(peer);
        if (lowQuota <= 0 || index >= rows.Length) return false;
        var row = rows[index];
        if (row.missing || row.stale || row.aged || !row.value.EndsWith("%",StringComparison.Ordinal)) return false;
        double amount = Number(row.value);
        return amount >= 0 && amount <= lowQuota;
    }

    private void DrawLowQuotaInside(Graphics g,double value)
    {
        // The activity halo owns radii 16–18. Fade the warning inward before
        // drawing the logo; neither the running pulse nor the icon is tinted.
        Color red = Palette.Panel.GetBrightness() > .55f
            ? Color.FromArgb(204,37,55) : Color.FromArgb(255,96,106);
        using (var pen = new Pen(red,1.5f)) {
            for (int r=10;r<=13;r++) {
                pen.Color=Color.FromArgb((r-9)*(r-9)*7,red);
                g.DrawEllipse(pen,26-r,23-r,2*r,2*r);
            }
            pen.Color=Color.FromArgb(178,red);
            g.DrawEllipse(pen,12.5f,9.5f,27,27);
            if (value > 0) {
                pen.Width=2.2f;
                pen.Color=red;
                pen.StartCap=pen.EndCap=LineCap.Round;
                g.DrawArc(pen,12.5f,9.5f,27,27,-90,(float)Math.Min(value*3.6,360));
            }
        }
    }

    private void Mark(Graphics g,bool peer)
    {
        string source = peer ? Summary.peerName : Summary.sourceName;
        string name = source=="Codex" ? "codex" : source=="Antigravity" ? "antigravity" :
                      source=="Claude Code" ? "claude" : source=="TRAE CN" ? "trae" : "";
        string metric=peer?dualRight:dualLeft;
        int index=GaugeIndex(peer);
        string percent=peer?PeerPercent(index):Percent(index);
        double value=Number(percent);
        // Keep both the glow and the badge inside the tool's 45px hit area.
        if (Dual) g.TranslateTransform(-2,0);
        if (signals) DrawSignalHalo(g,peer);
        if (LowBalance(peer)) DrawLowQuotaInside(g,value);
        else
        using (Pen baseLine = new Pen(Track,1.6f))
        using (Pen gauge = new Pen(Highlight,1.6f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
        {
            if (!Double.IsNaN(value)) g.DrawEllipse(baseLine,12,9,28,28);
            if (value > 0) g.DrawArc(gauge,12,9,28,28,-90,(float)Math.Min(value*3.6,360));
        }
        // Resample each source icon once per size. A 2x cache keeps fractional
        // DPI placement sharp without filtering a 256px image on every tween.
        int iconSize = Math.Max(1,Px(40));
        Image logo = null;
        if (name.Length > 0 && (!marks.TryGetValue(name,out logo) || logo.Width != iconSize))
        {
            using (var file = Assembly.GetExecutingAssembly().GetManifestResourceStream(name+".png"))
            if (file != null) using (var icon = Image.FromStream(file))
            {
                var bitmap = new Bitmap(iconSize,iconSize,System.Drawing.Imaging.PixelFormat.Format32bppPArgb);
                using (var buffer = Graphics.FromImage(bitmap))
                {
                    buffer.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    buffer.DrawImage(icon,new Rectangle(0,0,iconSize,iconSize));
                }
                if (logo != null) logo.Dispose();
                marks[name] = logo = bitmap;
            }
        }
        if (logo != null)
        {
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.DrawImage(logo,new Rectangle(16,13,20,20));
        }
        else Label(g,"∞",valueFont,Highlight,17,11,19);
        if (signals) DrawSignalBadge(g,peer);
        if (Dual) g.TranslateTransform(2,0);
        string nameText=source=="Claude Code"?"Claude":source;
        if (Dual) {
            DrawSide(g,peer,nameText,metric,index,percent);
            return;
        }
        bool longName = name=="antigravity", stacked=RateFirst;
        Label(g,nameText,metricFont,Ink,47,stacked?5:13,stacked?76:longName?63:55);
        if (!locked && (!longName || stacked))
        {
            float center = name=="codex" ? 94 : name=="claude" ? 99 : longName ? 129 : 104;
            float y=stacked?13:21;
            using (var pen = new Pen(hover==Zone.Tool?Highlight:Color.FromArgb(200,Muted),1.2f) {StartCap=LineCap.Round, EndCap=LineCap.Round})
                g.DrawLines(pen,new PointF[]{new PointF(center-3,y),new PointF(center,y+3),new PointF(center+3,y)});
        }
    }

    private string PeerPercent(int index=0)
    {
        if (index>0 && index>=Summary.peerWindows.Length) return "—";
        string raw=index==0?Summary.peerQuota:Summary.peerWindows[index].value;
        return FormatPercent(raw,Number(raw));
    }

    // A stale reading keeps its own time marker, independent of the user caption.
    private void TimedLabel(Graphics g,string text,Font font,Color color,float x,float y,float width,bool center=false)
    {
        float w;
        using (var format = new StringFormat(StringFormat.GenericTypographic))
            w=Math.Min(width-15,g.MeasureString(text,font,1000,format).Width);
        if (center) x+=(width-w-15)/2;
        Label(g,text,font,color,x,y,w);
        float cx=x+w+9,cy=y+font.Size*.68f;
        using (var pen=new Pen(Muted,1.15f) {StartCap=LineCap.Round,EndCap=LineCap.Round,LineJoin=LineJoin.Round}) {
            g.DrawEllipse(pen,cx-4.8f,cy-4.8f,9.6f,9.6f);
            g.DrawLines(pen,new[]{new PointF(cx,cy-2.6f),new PointF(cx,cy),new PointF(cx+1.9f,cy+1.2f)});
        }
    }

    private void DrawSide(Graphics g,bool peer,string name,string metric,int index,string percent)
    {
        var rows=peer?Summary.peerWindows:Summary.windows;
        var row=index<rows.Length?rows[index]:null;
        string period=row!=null?row.period:peer&&index==0?Summary.peerPeriod:"";
        string text, caption;
        if (metric=="tokens" || metric=="cost") {
            text=metric=="tokens"?(peer?Summary.peerTokens:Summary.toolTokens):(peer?Summary.peerCost:Summary.toolCost);
            caption="今日";
        } else if (metric=="reset") {
            string reset=row!=null?row.reset:peer?Summary.peerReset:"";
            text=reset==""?"—":reset.Replace("后重置","");
            caption="重置";
        } else {
            text=percent;
            caption=period!=""?PeriodCaption(period):index==0?"额度":"次期";
            if (name=="Antigravity" && period.Contains("Gemini")) name="Gemini";
            if (name=="Antigravity" && period.Contains("Claude")) name="Claude/GPT";
        }
        string label=peer?Summary.rightLabel:Summary.leftLabel;
        bool quotaMetric=row!=null && metric!="tokens" && metric!="cost";
        if (quotaMetric && row.missing) text="暂无";
        bool clock=quotaMetric && row.stale && !row.missing && text!="—";
        Font font=text.Length>(clock?6:8)||metric=="reset"?metricFont:valueFont;
        if (clock) TimedLabel(g,text,font,Ink,44,font==metricFont?5:3,70);
        else Label(g,text,font,text=="—"||text=="暂无"?Muted:Ink,44,font==metricFont?5:3,70);
        if (label=="") label=name+(name.Length>7?" ":" · ")+caption;
        Label(g,label,smallFont,Muted,44,23,70);
    }

    private static string PeriodCaption(string raw)
    {
        // The tool is already named beside its icon. Preserve the actual
        // cycle when two shared Gemini buckets have the same prefix.
        int split = raw.LastIndexOf('·');
        return (split < 0 ? raw : raw.Substring(split+1)).Trim();
    }

    private static string RateText(double n, string raw)
    {
        if (Double.IsNaN(n)) return raw;
        return n >= 1000000 ? ShortNumber(n) :
            n.ToString(n < 10 ? "0.#" : "#,0",CultureInfo.InvariantCulture);
    }

    // Draw each run independently. Monotone cubic segments retain the actual
    // sample at every second and avoid steps along a sustained rise or fall.
    private static float Slope(float before, float after)
    {
        return before * after <= 0 ? 0 : 2 * before * after / (before + after);
    }

    private void DrawRatePlot(Graphics g, float x, float width)
    {
        double?[] data = Summary.rateHistory;
        const float top = 10, bottom = 36, height = bottom - top;
        int pixels = Px(width);
        int seconds = pixels >= 180 ? 30 : pixels >= 135 ? 20 : 15;
        int start = Math.Max(0, data.Length - seconds);
        float step = width / (seconds - 1);
        double peak = 0;
        int count = 0;
        for (int i=start; i<data.Length; i++)
            if (data[i].HasValue) { count++; peak = Math.Max(peak, data[i].Value); }
        if (count == 0) {
            CenterLabel(g,"等待采样",smallFont,Muted,x,14,width);
            return;
        }
        // Only a bounded gap gets a dashed bridge. Never extend a missing
        // head/tail, fill the gap, or manufacture a sample at zero.
        Color lineColor = peak == 0 ? Color.FromArgb(140,Highlight) : Highlight;
        using (var stroke = new Pen(lineColor,peak==0 ? 1.1f : 1.75f) {
            StartCap=LineCap.Round, EndCap=LineCap.Round, LineJoin=LineJoin.Round })
        using (var dot = new SolidBrush(Highlight))
        using (var halo = new SolidBrush(Color.FromArgb(46,Highlight)))
        using (var fill = new LinearGradientBrush(new PointF(x,top-1),new PointF(x,bottom+1),
            Color.FromArgb(125,Highlight),Color.FromArgb(0,Highlight)))
        using (var line = new GraphicsPath())
        {
            float first=0, last=0, prevY=0, tangent=0;
            bool havePoint = false;
            for (int i=start; i<data.Length; i++)
            {
                if (!data[i].HasValue) continue;
                float px = x + width - (data.Length - 1 - i) * step;
                float py = peak==0 ? Header/2f : bottom - (float)(data[i].Value / peak) * height;
                bool more = i+1 < data.Length && data[i+1].HasValue;
                if (i == start || !data[i-1].HasValue) {
                    if (havePoint) {
                        using (var bridge = new Pen(Color.FromArgb(Math.Min((int)lineColor.A,230), lineColor), 1.4f) {
                            DashPattern = new float[] { 2.1f, 1.35f } })
                            g.DrawLine(bridge,last,prevY,px,py);
                    }
                    first = px;
                    tangent = 0;
                } else {
                    float next = more && peak>0 ? bottom-(float)(data[i+1].Value / peak)*height : py;
                    float end = Slope(py-prevY,next-py);
                    line.AddBezier(last,prevY,last+step/3,prevY+tangent/3,px-step/3,py-end/3,px,py);
                    tangent = end;
                }
                havePoint = true;
                prevY = py;
                last = px;
                if (more) continue;
                if (px != first)
                {
                    if (peak>0) using (var area = (GraphicsPath)line.Clone()) {
                        area.AddLine(px,bottom,first,bottom);
                        g.FillPath(fill,area);
                    }
                    g.DrawPath(stroke,line);
                    line.Reset();
                }
                if (i==data.Length-1) {
                    g.FillEllipse(halo,px-4.5f,py-4.5f,9,9);
                    g.FillEllipse(dot,px-2.2f,py-2.2f,4.4f,4.4f);
                } else if (px == first) g.FillEllipse(dot,px-1.3f,py-1.3f,2.6f,2.6f);
            }
        }
    }

    private string Companion()
    {
        if (secondary != "smart") return secondary;
        if (Summary.shared) return "shared";
        bool valid=Percent(0)!="—";
        if (primary!="quota" && valid) return "quota";
        if (primary!="second" && Percent(1)!="—") return "second";
        if (primary!="reset" && valid && Summary.windows[0].reset!="") return "reset";
        return primary=="tokens"?"cost":"tokens";
    }

    // The left group owns per-tool data. Use a compact second line when
    // the whole middle of the strip is devoted to the aggregate rate.
    private void DrawMetric(Graphics g,string key,float x,float width,bool compactLine=false)
    {
        string caption, value;
        int index=key=="second"?1:0;
        var window=index<Summary.windows.Length?Summary.windows[index]:null;
        bool emphasis=false;
        switch (key)
        {
            case "tokens":
                caption=compactLine?"今日":"今日Token";
                value=Summary.toolTokens;
                break;
            case "cost":
                value=Summary.toolCost;
                caption=compactLine?(value.StartsWith("小计")?"":"今日"):"今日折算";
                break;
            case "shared":
                if (!compactLine) {
                    CenterLabel(g,"两模型共享",smallFont,Muted,x,14,width);
                    return;
                }
                caption="共享";
                value=Percent(0);
                break;
            case "reset":
                caption="距重置";
                value=window!=null&&window.reset!=""?window.reset.Replace("后重置",""):"未知";
                break;
            default:
                caption=window==null?(index==0?"剩余额度":"另一周期"):PeriodCaption(window.period)+(compactLine?"":"剩余");
                value=window==null?"—":Percent(index);
                emphasis=value!="—";
                if (!emphasis) value=window==null?"暂无":"待同步";
                break;
        }
        bool clock=window!=null && window.stale && !window.missing && (emphasis ||
            (key=="shared" && value!="—") || (key=="reset" && value!="未知"));
        if (compactLine) {
            string line=caption.Length==0?value:caption+" "+value;
            if (clock) TimedLabel(g,line,smallFont,Muted,x,23,width);
            else Label(g,line,smallFont,Muted,x,23,width);
            return;
        }
        var font = value.Length>9 || key=="reset" || value=="待同步" || value=="暂无"?metricFont:valueFont;
        if (clock) TimedLabel(g,value,font,emphasis?Highlight:Ink,x,font==metricFont?5:3,width,true);
        else CenterLabel(g,value,font,emphasis?Highlight:Ink,x,font==metricFont?5:3,width);
        CenterLabel(g,caption,smallFont,Muted,x,23,width);
    }

    private void DrawRateNumber(Graphics g,float x,float width,bool center)
    {
        string reading=RateText(Tween(oldRate,rate,rateStart),rate);
        const string unit="总速率 Token/s";
        if (center) {
            CenterLabel(g,reading,rateFont,Ink,x,.5f,width);
            CenterLabel(g,unit,smallFont,Muted,x,24.5f,width);
        } else {
            Label(g,reading,rateFont,Ink,x,.5f,width);
            Label(g,unit,smallFont,Muted,x,24.5f,width);
        }
    }

    private void DrawRate(Graphics g,float start)
    {
        // The endpoint and the reading stay anchored as the digit count changes.
        string mode=Dual?dualRate:singleRate;
        if (mode=="number") {
            DrawRateNumber(g,128,162,true);
            return;
        }
        float end=Dual?(mode=="curve"?296:223):(mode=="curve"?406:328);
        DrawRatePlot(g,start,end-start);
        if (mode=="both") DrawRateNumber(g,Dual?234:341,Dual?68:75,false);
    }

    private void DrawColumn(Graphics g,string key,float center)
    {
        const float width=142;
        if (key=="rate") DrawRateNumber(g,center-width/2,width,true);
        else DrawMetric(g,key,center-width/2,width);
    }

    private void DrawHeader(Graphics g)
    {
        if (hover==Zone.Tool) Box(g,Palette.Hover,7,4,38,38,19);
        Mark(g,false);
        if (Dual) {
            DrawRate(g,122);
            GraphicsState state=g.Save();
            g.TranslateTransform(PeerStart,0);
            if(hover==Zone.Peer) Box(g,Palette.Hover,7,4,38,38,19);
            Mark(g,true);
            g.Restore(state);
        } else if (RateFirst) {
            DrawMetric(g,Companion(),47,86,true);
            DrawRate(g,140);
        } else if (ShowRate && singleRate!="number") {
            DrawMetric(g,primary,ToolEnd,76);
            DrawRate(g,198);
        } else {
            DrawColumn(g,primary,190);
            DrawColumn(g,Companion(),344);
        }
        if (locked || entered || hover==Zone.Lock) DrawLock(g);
    }

    private void DrawLock(Graphics g)
    {
        bool hot=hover==Zone.Lock;
        float cx=W-21;
        if (hot) Box(g,Palette.Hover,cx-13,10,26,26,13);
        using(var p = new Pen(locked||hot?Highlight:Muted,1.3f){LineJoin=LineJoin.Round, StartCap=LineCap.Round,EndCap=LineCap.Round})
        using(var shape=Rounded(cx-5.5f,21,11,8.5f,2.1f))
        {
            // Identical hit target for both states; only the small shackle moves.
            g.DrawArc(p,cx-3.5f,locked?15.5f:14.5f,7,7,180,locked?180:155);
            g.DrawLine(p,cx-3.5f,locked?19:18,cx-3.5f,21);
            if(locked) {
                g.DrawLine(p,cx+3.5f,19,cx+3.5f,21);
                using(var fill=new SolidBrush(Highlight))g.FillPath(fill,shape);
            }
            g.DrawPath(p,shape);
            if(locked)p.Color=Palette.AccentInk;
            g.DrawLine(p,cx,24.6f,cx,26);
        }
    }

    private void DrawTabs(Graphics g)
    {
        Box(g,Palette.Line,18,upward?Extra-1:0,W-36,.8f,.4f);
        bool activity = signals && signalTab;
        Box(g,Color.FromArgb(32,Highlight),activity?165:sessions?89:13,8,72,27,13.5f);
        CenterLabel(g,"用量概览",actionFont,(!sessions&&!activity)||hover==Zone.SummaryTab?Ink:Muted,13,12,72);
        if (signals) CenterLabel(g,"运行状态",actionFont,activity||hover==Zone.SignalTab?Ink:Muted,165,12,72);
        CenterLabel(g,"最近会话",actionFont,sessions||hover==Zone.RecentTab?Ink:Muted,89,12,72);
        foreach(var zone in new[]{ Zone.Pin,Zone.Refresh,Zone.Close })
        {
            float x=W-(zone==Zone.Close?25:zone==Zone.Refresh?57:89),y=21;
            bool active=zone==Zone.Pin&&!compact;
            if (hover==zone||active) Box(g,Color.FromArgb(pressed&&down==zone?56:23,Highlight),x-14,y-14,28,28,14);
            using(var pen=new Pen(active||hover==zone?Highlight:Muted,1.35f){StartCap=LineCap.Round,EndCap=LineCap.Round,LineJoin=LineJoin.Round})
            {
                if (zone==Zone.Close) {
                    g.DrawLine(pen,x-5,y-5,x+5,y+5);
                    g.DrawLine(pen,x-5,y+5,x+5,y-5);
                } else if(zone==Zone.Refresh) {
                    g.DrawArc(pen,x-6,y-6,12,12,20,300);
                    g.DrawLines(pen,new PointF[]{new PointF(x+5,y-8),new PointF(x+5,y-3),new PointF(x,y-3)});
                } else {
                    g.DrawPolygon(pen,new PointF[]{new PointF(x-4,y-7),new PointF(x+4,y-7),new PointF(x+3,y-2),
                        new PointF(x+6,y+2),new PointF(x-6,y+2),new PointF(x-3,y-2)});
                    g.DrawLine(pen,x,y+2,x,y+8);
                }
            }
        }
    }

    private void DrawPeriod(Graphics g,int i,float top)
    {
        var item=Summary.windows[i];
        string value=Percent(i);
        double n=Number(value);
        bool missing=Double.IsNaN(n);
        string text=PeriodCaption(item.period)+"剩余";
        Label(g,text,actionFont,Ink,18,top,82);
        if (item.stale && !missing && item.syncTime!="")
            Label(g,"上次同步 "+item.syncTime,smallFont,Muted,104,top+1,110);
        RightLabel(g,missing?"待同步":value,metricFont,missing?Muted:Highlight,W-18,top,85);
        if(!missing && item.reset!="")RightLabel(g,item.reset,smallFont,Muted,W-108,top+1,126);
        Box(g,Track,18,top+25,W-36,4,2);
        if(!missing&&n>0)Box(g,Highlight,18,top+25,(float)(Math.Min(100,n)*(W-36)/100),4,2);
    }

    private void DrawSource(Graphics g,bool second)
    {
        string source = second ? Summary.peerName : Summary.sourceName;
        string model = second ? Summary.peerModel : Summary.mainModel;
        var rows = second ? Summary.peerWindows : Summary.windows;
        float x = second ? W/2+11 : 18, width = W/2-29;
        Label(g,source,metricFont,Ink,x,49,width);
        if (model!="") Label(g,model,smallFont,Muted,x,68,width);
        // Each column owns its periods, reset times and observation time.
        // Retain the primary reading for a page still using the old bridge.
        int count = rows.Length;
        if (second && count==0 && Summary.peerPeriod!="") count=1;
        if (count==0) Label(g,"暂无额度快照",actionFont,Muted,x,102,width);
        for (int i=0;i<count;i++) {
            var row = i < rows.Length ? rows[i] : null;
            string period = row!=null ? row.period : Summary.peerPeriod;
            string reset = row!=null ? row.reset : Summary.peerReset;
            string value = second ? PeerPercent(i) : Percent(i);
            bool missing=value=="—";
            float top=91+i*54;
            Label(g,PeriodCaption(period),actionFont,Ink,x,top,59);
            RightLabel(g,missing?(row!=null && row.missing?"暂无":"待同步"):value,metricFont,missing?Muted:Highlight,x+width,top-1,87);
            if (!missing)
            {
                Box(g,Track,x,top+20,width,3,1.5f);
                double n = Number(value);
                if (n>0) Box(g,Highlight,x,top+20,(float)(width*Math.Min(n,100)/100),3,1.5f);
                bool timed=row!=null && row.stale && row.syncTime!="";
                float reserved=timed?(row.syncTime.Length>5?111:88):0;
                Label(g,reset==""?"未显示重置时间":reset,smallFont,Muted,x,top+26,width-reserved);
                if (timed) RightLabel(g,"上次同步 "+row.syncTime,smallFont,Muted,x+width,top+26,reserved-4);
            }
        }
        string stamp = second ? Summary.peerFreshness : Summary.freshness;
        Label(g,stamp,smallFont,Muted,x,201,width);
    }

    private void DrawWeek(Graphics g,float top)
    {
        Label(g,"近7天用量",actionFont,Ink,18,top,133);
        RightLabel(g,Summary.weekSum+" Token",metricFont,Ink,W-18,top-1,190);
        float bottom=201, height=bottom-top-29;
        var today=DateTime.UtcNow.AddHours(8).Date;
        double peak=0;
        foreach(double n in Summary.week)peak=Math.Max(peak,n);
        for(int i=0;i<7;i++)
        {
            double n=Summary.week.Length==7?Summary.week[i]:0;
            float h=peak>0&&n>0?Math.Max(3,(float)(height*n/peak)):2;
            float slot=(W-36)/7f, bar=slot*.56f, x=18+slot*i;
            CenterLabel(g,i==6?"今天":today.AddDays(i-6).ToString("MM/dd",CultureInfo.InvariantCulture),
                smallFont,i==6?Highlight:Muted,x,bottom+3,slot);
            x+=(slot-bar)/2;
            Color topColor=i==6?Highlight:Color.FromArgb(158,Highlight);
            if (n==0)Box(g,Track,x,bottom-h,bar,h,1);
            else using(var path=Rounded(x,bottom-h,bar,h,Math.Min(4,h/2)))
            using(var brush=new LinearGradientBrush(new PointF(0,bottom-h),new PointF(0,bottom+1),
                topColor, Color.FromArgb(i==6?180:86,Highlight)))g.FillPath(brush,path);
        }
    }

    private void DrawDetails(Graphics g)
    {
        DrawTabs(g);
        if (signals && signalTab) DrawSignalList(g);
        else if(sessions)
        {
            Label(g,Dual?Summary.sourceName:"今天",actionFont,Ink,18,55,92);
            RightLabel(g,Summary.toolTokens+" Token  ·  "+Summary.toolCost,metricFont,Ink,W-18,55,229);
            if (Summary.recent.Length==0)
                Label(g,Summary.toolTokens=="—"?"暂未读到会话":"今天还没有会话记录",actionFont,Muted,18,117,300);
            for(int i=0;i<Summary.recent.Length;i++) {
                var row=Summary.recent[i];
                float y=94+i*42;
                Label(g,row.time,smallFont,Muted,18,y+1,46);
                Label(g,row.model,actionFont,Ink,68,y,W-168);
                RightLabel(g,row.tokens,metricFont,Highlight,W-18,y-1,75);
                if(i+1<Summary.recent.Length)Box(g,Track,18,y+29,W-36,1,.5f);
            }
        }
        else
        {
            int count=Summary.windows.Length;
            if(Dual) {
                Box(g,Track,W/2,53,1,162,.5f);
                DrawSource(g,false);
                DrawSource(g,true);
            } else if(Summary.shared&&count==1) {
                DrawPeriod(g,0,52);
                Label(g,"共用额度",smallFont,Muted,18,101,55);
                Label(g,Summary.mainModel+"  /  "+Summary.peerModel,actionFont,Ink,82,100,W-102);
            } else if(count==0) {
                Label(g,"暂无可用的订阅额度",actionFont,Muted,18,55,319);
                Label(g,"今日用量",actionFont,Ink,18,93,80);
                RightLabel(g,Summary.toolTokens+" Token  ·  "+Summary.toolCost,metricFont,Ink,W-18,93,224);
            } else {
                for(int i=0;i<count;i++)DrawPeriod(g,i,52+i*44);
                if(count==1) {
                    Label(g,"今日用量",actionFont,Ink,18,102,78);
                    RightLabel(g,Summary.toolTokens+" Token  ·  "+Summary.toolCost,metricFont,Ink,W-18,102,224);
                }
            }
            if (!Dual) DrawWeek(g,139);
        }
        Box(g,Palette.Line,18,229,W-36,.8f,.4f);
        Label(g,Dual?"打开主窗口  ↗":Summary.freshness,smallFont,hover==Zone.Open?Highlight:Muted,18,241,229);
        if(hover==Zone.Boost||boost)Box(g,Color.FromArgb(24,Live),W-88,235,73,28,9);
        RightLabel(g,boost?"退出Boost":"开启Boost",smallFont,boost?Live:Highlight,W-23,241,61);
    }

    private void DrawSurface(Graphics g)
    {
        g.SmoothingMode=SmoothingMode.AntiAlias;
        g.TextRenderingHint=TextRenderingHint.AntiAlias;
        g.ScaleTransform(scale,scale);
        float h=Header+expansion*Extra*detailRatio;
        using(var frame=Rounded(2,2,W-4,h-4,21-4*expansion))
        using(var shadow=new Pen(Color.FromArgb(22,Color.Black),3))
        using(var edge=new Pen(Color.FromArgb(58,Muted),.8f))
        using(var b=new SolidBrush(Palette.Panel))
        {
            g.DrawPath(shadow,frame);
            g.FillPath(b,frame);
            // Accent wash ties the two ledger surfaces together without tinting the labels.
            using(var wash=new LinearGradientBrush(new PointF(0,0),new PointF(0,h),
                Color.FromArgb(6,Highlight),Color.FromArgb(132,Palette.Bg)))g.FillPath(wash,frame);
            g.DrawPath(edge,frame);
            if(expansion>0 && detailRatio>0) {
                GraphicsState details=g.Save();
                float top=upward?0:Header;
                g.SetClip(new RectangleF(2,top,W-4,h-Header));
                g.TranslateTransform(W*(1-detailRatio)/2,upward?h-Header-Extra*detailRatio:Header);
                g.ScaleTransform(detailRatio,detailRatio);
                DrawDetails(g);
                g.Restore(details);
            }
            if (boost) {
                double pulse = !reduced && Number(rate)>0 ? .5+.5*Math.Cos(clock.ElapsedMilliseconds*Math.PI/1700) : 0;
                Color light = Color.FromArgb(70+(int)(58*pulse),Live);
                using (var glow=new Pen(light,1)) g.DrawPath(glow,frame);
            }
            if(upward)g.TranslateTransform(0,h-Header);
            DrawHeader(g);
        }
    }
}
