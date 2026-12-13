using System;
using System.Drawing;
using System.Globalization;

// Same three theme tokens as the ledger. Preserve hue while raising contrast on arbitrary backgrounds.
internal sealed class MeterPalette
{
    internal readonly Color Bg, Panel, Ink, Muted, Accent, Track, Line, Hover, Selected, AccentInk;
    internal readonly string Key;
    internal static readonly MeterPalette Default = new MeterPalette("#19171d", "#252229", "#8921e4");

    internal static bool Valid(string color)
    {
        int n;
        return color != null && color.Length == 7 && color[0] == '#' &&
            int.TryParse(color.Substring(1), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out n);
    }

    private static Color Read(string value)
    {
        return Color.FromArgb(255, Color.FromArgb(int.Parse(value.Substring(1),NumberStyles.HexNumber,CultureInfo.InvariantCulture)));
    }

    private static Color Mix(Color x,Color y,double t)
    {
        return Color.FromArgb((int)Math.Round(x.R+(y.R-x.R)*t),
            (int)Math.Round(x.G+(y.G-x.G)*t),(int)Math.Round(x.B+(y.B-x.B)*t));
    }
    private static double Linear(int v)
    {
        double c=v/255.0;
        return c<=.04045 ? c/12.92 : Math.Pow((c+.055)/1.055,2.4);
    }
    private static double L(Color c) { return Linear(c.R)*.2126+Linear(c.G)*.7152+Linear(c.B)*.0722; }
    private static double Contrast(Color x,Color y)
    {
        double a=L(x)+.05,b=L(y)+.05;
        return Math.Max(a,b)/Math.Min(a,b);
    }
    private static Color Foreground(Color c)
    {
        return Contrast(c,Color.White)>Contrast(c,Color.Black)?Color.White:Color.Black;
    }
    private Color Legible(Color c,double minimum)
    {
        Color target=Foreground(Panel), next=c;
        for(int i=1; i<=20 && Contrast(next,Panel)<minimum;i++) next=Mix(c,target,i/20.0);
        return next;
    }
    internal MeterPalette(string bg,string panel,string accent)
    {
        Key=bg+panel+accent;
        Bg=Read(bg); Panel=Read(panel);
        Color ink=Foreground(Panel);
        Ink=Legible(Mix(Panel,ink,.94),6);
        Muted=Legible(Mix(Panel,ink,.63),4.6);
        Accent=Legible(Read(accent),5.0);
        AccentInk=Foreground(Accent);
        Line=Mix(Panel,ink,.13);
        Track=Mix(Panel,ink,.14);
        Hover=Mix(Panel,Accent,.12);
        Selected=Mix(Panel,Accent,.2);
    }
}
