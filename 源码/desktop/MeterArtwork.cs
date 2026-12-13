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

    private void RightLabel(Graphics g,string text,Font font,Color c,float right,float y,float max)
    {
        using (var f = new StringFormat(StringFormat.GenericTypographic))
        {
            float w = Math.Min(max,g.MeasureString(text,font,1000,f).Width);
            Label(g,text,font,c,right-w,y,w);
        }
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

    private void Mark(Graphics g,bool peer)
    {
        string source = peer ? Summary.peerName : Summary.sourceName;
        string name = source=="Codex" ? "codex" : source=="Antigravity" ? "antigravity" :
                      source=="Claude Code" ? "claude" : source=="TRAE CN" ? "trae" : "";
        string percent=peer?PeerPercent():Percent(0);
        double value=Number(percent);
        using (Pen baseLine = new Pen(Track,2.3f))
        using (Pen gauge = new Pen(Highlight,2.3f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
        {
            g.DrawEllipse(baseLine,12,9,28,28);
            if (value > 0) g.DrawArc(gauge,12,9,28,28,-90,(float)Math.Min(value*3.6,360));
        }
        if (name.Length > 0 && !marks.ContainsKey(name))
        {
            using (var file = Assembly.GetExecutingAssembly().GetManifestResourceStream(name+".png"))
            if (file != null) using (var icon = Image.FromStream(file)) marks[name] = new Bitmap(icon);
        }
        Image logo;
        if (marks.TryGetValue(name,out logo))
        {
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.DrawImage(logo,new Rectangle(17,14,18,18));
        }
        else Label(g,"∞",valueFont,Highlight,17,11,19);
        string nameText=source=="Claude Code"?"Claude":source;
        if (Dual) {
            string period = peer ? Summary.peerPeriod : Summary.windows.Length>0 ? Summary.windows[0].period : "";
            if (source=="Antigravity" && period.Contains("Gemini")) nameText="Gemini";
            Label(g,nameText+(period==""?"":" · "+PeriodCaption(period)),smallFont,Muted,47,5,104);
            Label(g,Double.IsNaN(value)?"暂无快照":percent,Double.IsNaN(value)?actionFont:valueFont,
                Double.IsNaN(value)?Muted:Highlight,47,20,104);
            return;
        }
        Label(g,nameText,metricFont,Ink,47,13,60);
        if (!locked)
        {
            float center = name=="codex" || name=="claude" ? 97 : 111;
            using (var pen = new Pen(Muted,1.3f))
                g.DrawLines(pen,new PointF[]{new PointF(center-3,21),new PointF(center,24),new PointF(center+3,21)});
        }
    }

    private string PeerPercent()
    {
        return FormatPercent(Summary.peerQuota,Number(Summary.peerQuota));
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
        if (Double.IsNaN(n)) return raw == "—" ? "—" : raw + "/s";
        string digits = n >= 1000000 ? ShortNumber(n) :
            n.ToString(n < 10 ? "0.#" : "#,0",CultureInfo.InvariantCulture);
        return digits + "/s";
    }

    private static void CenterLabel(Graphics g, string s, Font font, Color color, float x, float y, float width)
    {
        using (var format = new StringFormat(StringFormat.GenericTypographic))
        {
            float measured = Math.Min(width, g.MeasureString(s,font,1000,format).Width);
            Label(g,s,font,color,x+(width-measured)/2,y,measured);
        }
    }

    private void DrawMetric(Graphics g,string key,float x,float width)
    {
        string caption, value;
        int index = key=="second"?1:0;
        var window = index<Summary.windows.Length?Summary.windows[index]:null;
        switch (key)
        {
            case "tokens": caption="本工具今日Token"; value=Summary.toolTokens; break;
            case "cost": caption="本工具今日折算"; value=Summary.toolCost; break;
            case "rate":
                caption="全部工具总速率";
                value=RateText(Tween(oldRate,rate,rateStart),rate);
                break;
            case "reset":
                caption="距重置";
                value=window!=null&&window.reset!=""?window.reset.Replace("后重置",""):"未知"; break;
            default:
                caption=window==null?(index==0?"剩余额度":"另一周期"):PeriodCaption(window.period)+"剩余";
                if(window==null) value=index==0?"暂无额度":"无其他周期";
                else { value=Percent(index); if(value=="—")value="待同步"; }
                break;
        }
        // Reserve a full column for each reading. A long caption must not
        // steal the space occupied by the magnitude or the unit.
        CenterLabel(g,caption,smallFont,Muted,x,5,width);
        var font = value.Length>9 || value=="待同步" || value=="暂无额度" || key=="reset"?metricFont:valueFont;
        CenterLabel(g,value,font,key=="quota"||key=="second"?Highlight:Ink,x,
            font==metricFont?21:19,width);
    }

    private void DrawHeader(Graphics g)
    {
        if (hover==Zone.Tool) Box(g,Palette.Hover,6,5,Dual?39:111,36,10);
        Mark(g,false);
        if (Dual) {
            Box(g,Palette.Line,159,13,1,20,.5f);
            GraphicsState state=g.Save();
            g.TranslateTransform(160,0);
            if(hover==Zone.Peer)Box(g,Palette.Hover,6,5,39,36,10);
            Mark(g,true);
            g.Restore(state);
        } else {
            string right=secondary;
            if(right=="smart") {
                bool valid=Percent(0)!="—";
                if(primary!="quota" && valid) right="quota";
                else if(primary!="second" && Percent(1)!="—") right="second";
                else if(primary!="reset" && valid && Summary.windows[0].reset!="") right="reset";
                else right=primary=="tokens"?"cost":"tokens";
            }
            DrawMetric(g,primary,116,93);
            Box(g,Palette.Line,211,14,1,18,.5f);
            if(Summary.shared&&secondary=="smart")
                CenterLabel(g,"两模型共享",actionFont,Muted,216,14,98);
            else DrawMetric(g,right,216,98);
        }
        bool hot=hover==Zone.Lock;
        float cx=W-21;
        if (hot) Box(g,Palette.Hover,cx-13,10,26,26,8);
        using(var p = new Pen(locked||hot?Highlight:Muted,1.45f){LineJoin=LineJoin.Round, StartCap=LineCap.Round,EndCap=LineCap.Round})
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
        Label(g,"用量概览",actionFont,sessions?Muted:Highlight,18,12,66);
        Label(g,"最近会话",actionFont,sessions?Highlight:Muted,94,12,66);
        Box(g,Track,18,40,W-36,1,.5f);
        Box(g,Highlight,sessions?94:18,39,52,2,1);
        foreach(var zone in new[]{ Zone.Pin,Zone.Refresh,Zone.Close })
        {
            float x=W-(zone==Zone.Close?25:zone==Zone.Refresh?57:89),y=21;
            bool active=zone==Zone.Pin&&!compact;
            if (hover==zone||active) Box(g,Color.FromArgb(pressed&&down==zone?56:23,Highlight),x-14,y-14,28,28,8);
            using(var pen=new Pen(active||hover==zone?Highlight:Muted,1.55f){StartCap=LineCap.Round,EndCap=LineCap.Round,LineJoin=LineJoin.Round})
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
        Label(g,text,actionFont,Ink,18,top,106);
        RightLabel(g,missing?"待同步":value,metricFont,missing?Muted:Highlight,W-18,top,85);
        if(!missing && item.reset!="")RightLabel(g,item.reset,smallFont,Muted,W-108,top+1,126);
        Box(g,Track,18,top+25,W-36,5,2.5f);
        if(!missing&&n>0)Box(g,Highlight,18,top+25,(float)(Math.Min(100,n)*(W-36)/100),5,2.5f);
    }

    private void DrawSource(Graphics g,bool second)
    {
        string source = second ? Summary.peerName : Summary.sourceName;
        string model = second ? Summary.peerModel : Summary.mainModel;
        var rows = second ? Summary.peerWindows : Summary.windows;
        float x = second ? 188 : 18, width = 148;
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
            string value = second ? (i==0 ? PeerPercent() : FormatPercent(row.value,Number(row.value))) : Percent(i);
            bool missing=value=="—";
            float top=91+i*54;
            Label(g,PeriodCaption(period),actionFont,Ink,x,top,59);
            RightLabel(g,missing?"待同步":value,metricFont,missing?Muted:Highlight,x+width,top-1,87);
            if (!missing)
            {
                Box(g,Track,x,top+20,width,3,1.5f);
                double n = Number(value);
                if (n>0) Box(g,Highlight,x,top+20,(float)(width*Math.Min(n,100)/100),3,1.5f);
                Label(g,reset==""?"未显示重置时间":reset,smallFont,Muted,x,top+26,width);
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
            float x=18+46*i;
            Label(g,i==6?"今天":today.AddDays(i-6).ToString("MM/dd",CultureInfo.InvariantCulture),
                smallFont,i==6?Highlight:Muted,x+(i==6?8:3),bottom+3,38);
            Color topColor=i==6?Highlight:Color.FromArgb(148,Highlight);
            if (n==0)Box(g,Track,x,bottom-h,41,h,1);
            else using(var path=Rounded(x,bottom-h,41,h,Math.Min(4,h/2)))
            using(var brush=new LinearGradientBrush(new PointF(0,bottom-h),new PointF(0,bottom+1),
                topColor, Color.FromArgb(i==6?180:86,Highlight)))g.FillPath(brush,path);
        }
    }

    private void DrawDetails(Graphics g)
    {
        DrawTabs(g);
        if(sessions)
        {
            Label(g,Dual?Summary.sourceName:"今天",actionFont,Ink,18,55,92);
            RightLabel(g,Summary.toolTokens+" Token  ·  "+Summary.toolCost,metricFont,Ink,W-18,55,229);
            if (Summary.recent.Length==0)
                Label(g,Summary.toolTokens=="—"?"暂未读到会话":"今天还没有会话记录",actionFont,Muted,18,117,300);
            for(int i=0;i<Summary.recent.Length;i++) {
                var row=Summary.recent[i];
                float y=94+i*42;
                Label(g,row.time,smallFont,Muted,18,y+1,46);
                Label(g,row.model,actionFont,Ink,68,y,186);
                RightLabel(g,row.tokens,metricFont,Highlight,W-18,y-1,75);
                if(i+1<Summary.recent.Length)Box(g,Track,18,y+29,W-36,1,.5f);
            }
        }
        else
        {
            int count=Summary.windows.Length;
            if(Dual) {
                Box(g,Track,177,53,1,162,.5f);
                DrawSource(g,false);
                DrawSource(g,true);
            } else if(Summary.shared&&count==1) {
                DrawPeriod(g,0,52);
                Label(g,"共用额度",smallFont,Muted,18,101,55);
                Label(g,Summary.mainModel+"  /  "+Summary.peerModel,actionFont,Ink,82,100,252);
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
        Box(g,Track,18,229,W-36,1,.5f);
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
        using(var frame=Rounded(2,2,W-4,h-4,14+expansion*3))
        using(var shadow=new Pen(Color.FromArgb(22,Color.Black),3))
        using(var edge=new Pen(Color.FromArgb(52,Muted),1))
        using(var b=new SolidBrush(Palette.Panel))
        {
            g.DrawPath(shadow,frame);
            g.FillPath(b,frame);
            // Accent wash ties the two ledger surfaces together without tinting the labels.
            using(var wash=new LinearGradientBrush(new PointF(0,0),new PointF(0,h),
                Color.FromArgb(76,Palette.Bg),Color.FromArgb(0,Palette.Bg)))g.FillPath(wash,frame);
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
            if(upward)g.TranslateTransform(0,h-Header);
            if (boost) {
                double pulse = !reduced && Number(rate)>0 ? .5+.5*Math.Cos(clock.ElapsedMilliseconds*Math.PI/1700) : 0;
                Color light = Color.FromArgb(146+(int)(90*pulse),Live);
                Box(g,light,2,15,2,16,1);
                Box(g,light,W-4,15,2,16,1);
            }
            DrawHeader(g);
        }
    }
}
