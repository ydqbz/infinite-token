using System;
using System.Text.RegularExpressions;

// Both the dashboard and local background reader send only display fields.
// Session identifiers, titles and paths never enter this component.
internal sealed class StripReading
{
    public sealed class Activity {
        public int running { get; set; }
        public int waiting { get; set; }
        public int completed { get; set; }
        public string askId = "", doneId = "";
        public string[] details = new string[0];
        internal bool Valid() {
            if (running < 0 || waiting < 0 || completed < 0 ||
                !Safe(askId) || !Safe(doneId) || details == null || details.Length > 3) return false;
            foreach (var detail in details) if (!Safe(detail)) return false;
            return true;
        }
    }
    public Activity activity = new Activity(), peerActivity = new Activity();
    public sealed class Period {
        public bool stale { get; set; }
        public bool aged { get; set; }
        public bool missing { get; set; }
        public string syncTime = "";
        public string period { get; set; }
        public string value { get; set; }
        public string reset { get; set; }
    }
    public sealed class Session {
        public string time { get; set; }
        public string model { get; set; }
        public string tokens { get; set; }
    }
    public string rate { get; set; }
    // One value per second, oldest first. A gap is distinct from an idle second.
    public double?[] rateHistory { get; set; }
    public string quota { get; set; }
    public string provider { get; set; }
    public string today { get; set; }
    public string cost { get; set; }
    public bool boost { get; set; }
    public bool reduced { get; set; }
    public string sourceName { get; set; }
    public string freshness { get; set; }
    public string toolTokens { get; set; }
    public string toolCost { get; set; }
    public string weekSum { get; set; }
    public double[] week { get; set; }
    public Period[] windows { get; set; }
    public Session[] recent { get; set; }
    public string bg { get; set; }
    public string panel { get; set; }
    public string accent { get; set; }
    public string peerName { get; set; }
    public string leftLabel = "", rightLabel = "";
    public string peerTokens { get; set; }
    public string peerCost { get; set; }
    public Period[] peerWindows { get; set; }
    public string peerFreshness { get; set; }
    public string peerPeriod { get; set; }
    public string peerQuota { get; set; }
    public string peerReset { get; set; }
    public string mainModel { get; set; }
    public string peerModel { get; set; }
    public bool shared { get; set; }

    public StripReading() {
        sourceName = "Codex"; freshness = "正在读取"; bg="#19171d"; panel="#252229"; accent="#8921e4";
        peerWindows = new Period[0];
        peerFreshness=mainModel=peerModel=peerName=peerPeriod=peerQuota=peerReset="";
        toolTokens = toolCost = peerTokens = peerCost = weekSum = "—";
        rateHistory = new double?[0];
        week = new double[0]; windows = new Period[0]; recent = new Session[0];
    }
    private static bool Safe(string text) {
        return text != null && text.Length <= 56 && !Regex.IsMatch(text, @"[\p{Cc}\p{Cf}]");
    }
    internal bool Valid() {
        if (activity == null || peerActivity == null || !activity.Valid() || !peerActivity.Valid()) return false;
        if (!MeterPalette.Valid(bg)||!MeterPalette.Valid(panel)||!MeterPalette.Valid(accent))return false;
        foreach (string value in new[]{peerName,peerTokens,peerCost,peerPeriod,peerQuota,peerReset,peerFreshness,mainModel,peerModel,leftLabel,rightLabel})
            if(!Safe(value))return false;
        if (rateHistory == null || rateHistory.Length > 30 ||
            week == null || (week.Length != 0 && week.Length != 7) ||
            windows == null || windows.Length > 2 || peerWindows == null || peerWindows.Length > 2 ||
            recent == null || recent.Length > 3) return false;
        foreach (double n in week) if (!(n >= 0 && n <= 1e18)) return false;
        foreach (double? n in rateHistory) if (n.HasValue && !(n >= 0 && n <= 1e18)) return false;
        foreach (var collection in new[] { windows, peerWindows })
            foreach (var p in collection)
                if (p == null || !Safe(p.period) || !Safe(p.value) || !Safe(p.reset) || !Safe(p.syncTime)) return false;
        foreach (var s in recent)
            if (s == null || !Safe(s.time) || !Safe(s.model) || !Safe(s.tokens)) return false;
        return Safe(sourceName) && Safe(freshness) && Safe(toolTokens) && Safe(toolCost) && Safe(weekSum);
    }
}
