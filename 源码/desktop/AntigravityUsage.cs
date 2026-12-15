// Read only the already visible Gemini usage panel. This helper has no input,
// screen capture, network or storage code. The caller verifies the app signature
// and constrains the lifetime of UI Automation calls with a process timeout.
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Automation;

internal static class AntigravityUsage
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out Point p);
    struct Point { public int x, y; }

    static Condition Named(params string[] names)
    {
        return new OrCondition(Array.ConvertAll<string, Condition>(names, delegate(string name) {
            return new PropertyCondition(AutomationElement.NameProperty, name,
                PropertyConditionFlags.IgnoreCase);
        }));
    }

    // Electron marks the whole nested popup IsOffscreen even when it is
    // displayed. Restrict reads to the foreground usage menu's actual bounds.
    static readonly Condition nonPassword = new PropertyCondition(AutomationElement.IsPasswordProperty, false);
    static readonly Condition menu = new AndCondition(nonPassword,
        new OrCondition(
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Menu),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Pane),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Custom),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Group),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Window)),
        Named("查看用量", "View usage", "View Usage", "Usage", "Check usage", "使用量", "驱动模型与用量", "Models & Usage"));
    static readonly Condition group = new AndCondition(nonPassword, Named("Gemini 模型", "Gemini模型", "Gemini models", "Gemini Models",
        "Claude 和 GPT 模型", "Claude与GPT", "Claude 与 GPT 模型", "Claude and GPT models"));
    static readonly Condition title = new AndCondition(nonPassword, Named("使用量", "Usage", "查看用量", "View Usage", "View usage", "驱动模型与用量", "Models & Usage"));
    static readonly Condition weekly = new AndCondition(nonPassword, Named("每周限额", "每周上限", "每周限制", "周限额", "每週上限", "每週限額",
        "Weekly limit", "Weekly Limit", "Weekly limit remaining", "Weekly Limit Remaining"));
    static readonly Condition hourly = new AndCondition(nonPassword, Named("5 小时限额", "5小时限额", "5 小时上限",
        "5小时上限", "5 小时限制", "5小时限制", "五小时限制", "五小时限额", "5 小時上限", "5 小時限額", "5 小時限制", "五小時限制",
        "5-hour limit", "5 hour limit", "5-hour limit remaining", "Five Hour Limit", "Five Hour Limit Remaining"));
    static readonly Condition listItem = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.ListItem);
    static readonly Condition text = new AndCondition(nonPassword,
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text));
    static readonly Regex field = new Regex(@"^(?:[0-9.<%％\s,]|Gemini|Claude|GPT|模型|models?|和|与|and|每周|每週|周限|限额|限額|上限|限制|天|小时|小時|五小时|五小時|分钟?|分鐘?|秒|不到|几|后|重置|重設|刷新|更新|剩余|剩餘|remaining|left|resets?\s*in|refreshes?\s*in|days?|hours?|minutes?|seconds?|hrs?|mins?|secs?|five|hour|limit|weekly|d|h|m|s|-)+$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(30));

    static bool MatchesMergedLabels(AutomationElementCollection labels)
    {
        bool seenWeekly = false, seenHourly = false, seenGroup = false;
        foreach (AutomationElement item in labels)
        {
            string value = item.Current.Name.Trim();
            if (value.Length == 0 || value.Length > 96) continue;
            if (Regex.IsMatch(value, @"(?:每周|每週|周限|weekly)", RegexOptions.IgnoreCase)) seenWeekly = true;
            if (Regex.IsMatch(value, @"(?:5\s*小[时時]|五小[时時]|5-?hour|five\s*hour)", RegexOptions.IgnoreCase)) seenHourly = true;
            if (Regex.IsMatch(value, @"(?:Gemini|Claude).*(?:模型|models?)", RegexOptions.IgnoreCase)) seenGroup = true;
        }
        return seenWeekly && seenHourly && seenGroup;
    }

    static string ExtractPanel(AutomationElement node, System.Windows.Rect bounds, bool allowMany)
    {
        var r = node.Current.BoundingRectangle;
        if (r.IsEmpty || r.Width < 100 || r.Height < 50 ||
            !bounds.Contains(r.X + r.Width / 2, r.Y + r.Height / 2)) return null;
        if (!allowMany && (r.Width >= bounds.Width * 0.9 && r.Height >= bounds.Height * 0.9)) return null;
        var labels = node.FindAll(TreeScope.Descendants, text);
        int limit = allowMany ? 320 : 120;
        if (labels.Count == 0 || labels.Count > limit) return null;
        bool exact = node.FindFirst(TreeScope.Descendants, group) != null &&
                     node.FindFirst(TreeScope.Descendants, title) != null &&
                     node.FindFirst(TreeScope.Descendants, weekly) != null &&
                     node.FindFirst(TreeScope.Descendants, hourly) != null;
        if (!exact && (labels.Count > 120 || !MatchesMergedLabels(labels))) return null;
        var result = new StringBuilder();
        bool hasGroup = false;
        foreach (AutomationElement item in labels)
        {
            var cell = item.Current.BoundingRectangle;
            if (cell.IsEmpty || cell.Width <= 0 || cell.Height <= 0 ||
                !r.Contains(cell.X + cell.Width / 2, cell.Y + cell.Height / 2)) continue;
            string value = item.Current.Name.Trim();
            if (value.Length <= 96 && field.IsMatch(value))
            {
                if (Regex.IsMatch(value, @"^(?:Gemini|Claude).*(?:模型|models?)$", RegexOptions.IgnoreCase)) hasGroup = true;
                if (result.Length > 0) result.Append(' ');
                if (result.Length + value.Length > 8192) break;
                result.Append(value);
            }
        }
        if (result.Length == 0) return null;
        return hasGroup ? result.ToString() : "Gemini models " + result.ToString();
    }

    static string PanelInRoot(AutomationElement root)
    {
        if (root == null) return null;
        var bounds = root.Current.BoundingRectangle;
        if (bounds.IsEmpty) return null;
        string best = null;
        double bestArea = double.MaxValue;
        var menus = root.FindAll(TreeScope.Descendants, menu);
        foreach (AutomationElement candidate in menus)
        {
            var r = candidate.Current.BoundingRectangle;
            double area = r.IsEmpty ? double.MaxValue : r.Width * r.Height;
            if (area >= bestArea) continue;
            string panel = ExtractPanel(candidate, bounds, true);
            if (panel != null) { best = panel; bestArea = area; }
        }
        if (best != null) return best;

        // Fallback for unnamed Electron popovers/cards whose heading "使用量" is a child Text node.
        var anchors = root.FindAll(TreeScope.Descendants, hourly);
        int checkedAnchors = 0;
        foreach (AutomationElement anchor in anchors)
        {
            if (++checkedAnchors > 12) break;
            AutomationElement cur = anchor;
            for (int depth = 0; depth < 8; depth++)
            {
                cur = TreeWalker.ControlViewWalker.GetParent(cur);
                if (cur == null || Automation.Compare(cur, root)) break;
                var r = cur.Current.BoundingRectangle;
                if (r.IsEmpty || r.Width < 100 || r.Height < 50) continue;
                if (r.Width >= 960 || r.Height >= 960) break;
                double area = r.Width * r.Height;
                if (area >= bestArea) continue;
                if (cur.FindFirst(TreeScope.Descendants, listItem) != null) break;
                string panel = ExtractPanel(cur, bounds, false);
                if (panel != null) { best = panel; bestArea = area; break; }
            }
        }
        return best;
    }

    static string Panel(IntPtr window, int pid)
    {
        string found = PanelInRoot(AutomationElement.FromHandle(window));
        if (found != null) return found;
        var windows = AutomationElement.RootElement.FindAll(TreeScope.Children,
            new AndCondition(nonPassword, new PropertyCondition(AutomationElement.ProcessIdProperty, pid)));
        int seen = 0;
        foreach (AutomationElement top in windows)
        {
            if (++seen > 8) break;
            int hwnd = top.Current.NativeWindowHandle;
            if (hwnd == 0 || hwnd == (int)window) continue;
            found = PanelInRoot(top);
            if (found != null) return found;
        }
        return null;
    }

    [MTAThread]
    static int Main(string[] args)
    {
        int pid, parent;
        if (args.Length != 2 || !int.TryParse(args[0], out pid) || !int.TryParse(args[1], out parent)) return 2;
        try
        {
            using (var owner = Process.GetProcessById(parent))
            using (var app = Process.GetProcessById(pid))
            {
                var timer = Stopwatch.StartNew();
                Point prior = new Point {x = -1, y = -1};
                long moved = 0, scan = 0;
                while (timer.ElapsedMilliseconds < 28000 && !owner.HasExited && !app.HasExited)
                {
                    int active;
                    IntPtr window = GetForegroundWindow();
                    GetWindowThreadProcessId(window, out active);
                    if (active != pid) return 0;
                    Point pos;
                    if (!GetCursorPos(out pos)) return 0;
                    long now = timer.ElapsedMilliseconds;
                    if (prior.x != pos.x || prior.y != pos.y) { prior = pos; moved = now; }
                    // Let the user finish the hover. Also detect keyboard-opened menus and live panel updates promptly.
                    if (now - moved >= 200 && (scan == 0 || (scan < moved && now - scan >= 350) || now - scan >= 800))
                    {
                        scan = now;
                        string panel = Panel(window, pid);
                        if (panel != null && GetForegroundWindow() == window && !app.HasExited)
                        {
                            byte[] bytes = Encoding.UTF8.GetBytes(panel);
                            using (var output = Console.OpenStandardOutput()) output.Write(bytes, 0, bytes.Length);
                            return 0;
                        }
                    }
                    Thread.Sleep(150);
                }
                return 0;
            }
        }
        catch (Exception) { return 2; } // Closed popup, unsupported UI tree, or access denied.
    }
}
