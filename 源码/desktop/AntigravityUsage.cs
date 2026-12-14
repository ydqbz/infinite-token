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
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Custom)),
        Named("查看用量", "View usage", "View Usage", "Usage", "Check usage", "使用量"));
    static readonly Condition group = new AndCondition(nonPassword, Named("Gemini 模型", "Gemini模型", "Gemini models", "Gemini Models",
        "Claude 和 GPT 模型", "Claude与GPT", "Claude 与 GPT 模型", "Claude and GPT models"));
    static readonly Condition title = new AndCondition(nonPassword, Named("使用量", "Usage"));
    static readonly Condition weekly = new AndCondition(nonPassword, Named("每周限额", "每周上限", "每周限制", "周限额", "每週上限",
        "Weekly limit", "Weekly Limit", "Weekly Limit Remaining"));
    static readonly Condition hourly = new AndCondition(nonPassword, Named("5 小时限额", "5小时限额", "5 小时上限",
        "5小时上限", "5 小时限制", "5小时限制", "五小时限制", "五小时限额", "5 小時上限", "5 小時限額",
        "5-hour limit", "5 hour limit", "Five Hour Limit", "Five Hour Limit Remaining"));
    static readonly Condition text = new AndCondition(nonPassword,
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text));
    static readonly Regex field = new Regex(@"^(?:[0-9.<%％\s]|Gemini|Claude|GPT|模型|models?|和|与|and|每周|每週|周限|限额|限額|上限|限制|天|小时|小時|五小时|分钟?|分鐘?|不到|后|重置|重設|剩余|remaining|left|resets?\s*in|days?|hours?|minutes?|hrs?|mins?|five|hour|limit|weekly|d|h|m|-)+$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(30));

    static string Panel(IntPtr window)
    {
        var root = AutomationElement.FromHandle(window);
        var bounds = root.Current.BoundingRectangle;
        var node = root.FindFirst(TreeScope.Descendants, menu);
        if (node == null || bounds.IsEmpty) return null;
        var r = node.Current.BoundingRectangle;
        if (r.IsEmpty || r.Width < 100 || r.Height < 50 || r.Width > 1500 || r.Height > 1050 ||
            (r.Width >= bounds.Width * 0.9 && r.Height >= bounds.Height * 0.9) ||
            !bounds.Contains(r.X + r.Width / 2, r.Y + r.Height / 2)) return null;
        if (node.FindFirst(TreeScope.Descendants, group) == null ||
            node.FindFirst(TreeScope.Descendants, title) == null ||
            node.FindFirst(TreeScope.Descendants, weekly) == null ||
            node.FindFirst(TreeScope.Descendants, hourly) == null) return null;
        var labels = node.FindAll(TreeScope.Descendants, text);
        if (labels.Count > 120) return null;
        var result = new StringBuilder();
        bool hasGroup = false;
        foreach (AutomationElement item in labels)
        {
            var cell = item.Current.BoundingRectangle;
            if (cell.IsEmpty || cell.Width <= 0 || cell.Height <= 0 ||
                !r.Contains(cell.X + cell.Width / 2, cell.Y + cell.Height / 2)) continue;
            string value = item.Current.Name.Trim();
            if (value.Length <= 48 && field.IsMatch(value))
            {
                if (Regex.IsMatch(value, @"^(?:Gemini|Claude).*(?:模型|models?)$", RegexOptions.IgnoreCase)) hasGroup = true;
                if (result.Length > 0) result.Append(' ');
                result.Append(value);
            }
        }
        if (result.Length == 0) return null;
        return hasGroup ? result.ToString() : "Gemini models " + result.ToString();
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
                    // Let the user finish the hover. Also detect keyboard-opened menus while the pointer is still.
                    if (now - moved >= 400 && (scan == 0 || (scan < moved && now - scan >= 1300) || now - scan >= 4000))
                    {
                        scan = now;
                        string panel = Panel(window);
                        if (panel != null && GetForegroundWindow() == window && !app.HasExited)
                        {
                            byte[] bytes = Encoding.UTF8.GetBytes(panel);
                            using (var output = Console.OpenStandardOutput()) output.Write(bytes, 0, bytes.Length);
                            return 0;
                        }
                    }
                    Thread.Sleep(230);
                }
                return 0;
            }
        }
        catch (Exception) { return 2; } // Closed popup, unsupported UI tree, or access denied.
    }
}
