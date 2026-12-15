// Read only an open Codex account popover. The caller verifies the foreground
// app and limits this helper's lifetime. No clicks, screen capture or storage.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Automation;

internal static class CodexUsage
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out CursorPoint p);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out WindowRect r);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    struct CursorPoint { public int x, y; }
    struct WindowRect { public int left, top, right, bottom; }

    static readonly Condition safe = new PropertyCondition(AutomationElement.IsPasswordProperty, false);
    static readonly Condition text = new AndCondition(safe,
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text));
    static readonly Condition tip = new AndCondition(safe,
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.ToolTip));
    static readonly Condition manage = new AndCondition(safe, new OrCondition(
        Array.ConvertAll<string, Condition>(new[] { "Manage usage", "管理用量", "管理使用量",
            "管理使用情况", "管理使用狀況", "管理使用额度" }, delegate(string name) {
                return new PropertyCondition(AutomationElement.NameProperty, name,
                    PropertyConditionFlags.IgnoreCase);
            })));

    const RegexOptions options = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
    const string weekly = @"(?:weekly\s*limit|每[周週](?:限[额額]|上限|限制|[额額]度)|[周週]限[额額])";
    const string left = @"(?:left|remaining|剩[余餘]|[还還]剩)";
    const string percentage = @"(?<p>100|[0-9]{1,2})\s*[%％]";
    static readonly Regex heading = new Regex("^" + weekly, options);
    static readonly Regex reading = new Regex("^" + weekly + @"\s*[:：]?\s*(?:" +
        left + @"\s*" + percentage + "|" + percentage + @"\s*" + left + ")$", options);
    static readonly Regex countdown = new Regex(
        @"^(?:(?:resets?\s+in\s+|(?:将在|將在|在|重置倒计时[:：]?)\s*))?" +
        @"(?:(?<d>[0-9])\s*(?:days?|d|天)\s*)?" +
        @"(?:(?<h>[0-9]{1,2})\s*(?:hours?|hrs?|h|小[时時])\s*)?" +
        @"(?:(?<m>[0-9]{1,2})\s*(?:minutes?|mins?|m|分[钟鐘]?)\s*)?" +
        @"(?:[后後]重[置設])?$", options);

    static int Minutes(string label)
    {
        if (String.IsNullOrEmpty(label) || label.Length > 80 ||
            !Regex.IsMatch(label, @"resets?|重[置設]", options)) return 0;
        Match m = countdown.Match(label.Trim());
        if (!m.Success) return 0;
        int days, hours, minutes;
        int.TryParse(m.Groups["d"].Value, out days);
        int.TryParse(m.Groups["h"].Value, out hours);
        int.TryParse(m.Groups["m"].Value, out minutes);
        int total = days * 1440 + hours * 60 + minutes;
        return hours < 24 && minutes < 60 && total <= 10080 ? total : 0;
    }

    // Electron can place the countdown in a separate role=tooltip alongside
    // the hovered row. Never attach the 5-hour row's tooltip to the weekly row.
    static int Tooltip(AutomationElement root, Rect panel, Rect row, double scale)
    {
        foreach (AutomationElement node in root.FindAll(TreeScope.Descendants, tip))
        {
            Rect r = node.Current.BoundingRectangle;
            if (r.IsEmpty || r.Width <= 0 || r.Width > 360 * scale || r.Height <= 0 ||
                Math.Abs(r.Left - panel.Right) > 80 * scale ||
                Math.Abs(r.Top + r.Height / 2 - row.Top - row.Height / 2) > row.Height * .7) continue;
            int minutes = Minutes(node.Current.Name);
            if (minutes != 0) return minutes;
            AutomationElement label = node.FindFirst(TreeScope.Descendants, text);
            if (label != null) return Minutes(label.Current.Name);
        }
        return 0;
    }

    sealed class Cell
    {
        public Rect bounds;
        public string value;
        public AutomationElement node;
    }

    static string ReadCard(AutomationElement root, AutomationElement card, Rect panel, Rect button, double scale)
    {
        var labels = card.FindAll(TreeScope.Descendants, text);
        if (labels.Count == 0 || labels.Count > 48) return null;
        var cells = new List<Cell>();
        Cell anchor = null;
        foreach (AutomationElement item in labels)
        {
            Rect r = item.Current.BoundingRectangle;
            if (r.IsEmpty || r.Width <= 0 || r.Height <= 0 || r.Height > 56 * scale ||
                !panel.Contains(r.Left + r.Width / 2, r.Top + r.Height / 2) ||
                r.Top >= button.Top || button.Top - r.Top > 280 * scale) continue;
            string label = item.Current.Name.Trim();
            if (label.Length == 0 || label.Length > 80) continue;
            var cell = new Cell { bounds = r, value = label, node = item };
            if (heading.IsMatch(label))
            {
                if (anchor != null) return null;
                anchor = cell;
            }
            cells.Add(cell);
        }
        if (anchor == null) return null;
        // Restrict percentages to the same physical line, including split
        // "100%" and "left" nodes. Neither credits nor used% is a balance.
        cells.Sort((a, b) => a.bounds.Left.CompareTo(b.bounds.Left));
        var row = new StringBuilder();
        int minutes = 0;
        foreach (Cell cell in cells)
        {
            Rect r = cell.bounds, a = anchor.bounds;
            if (Math.Abs(r.Top + r.Height / 2 - a.Top - a.Height / 2) > Math.Max(r.Height, a.Height) * .6) continue;
            int duration = Minutes(cell.value);
            if (duration > 0) minutes = duration;
            else { if (row.Length > 0) row.Append(' '); row.Append(cell.value); }
        }
        Match match = reading.Match(row.ToString());
        if (!match.Success) return null;
        if (minutes == 0) minutes = Minutes(anchor.node.Current.HelpText);
        if (minutes == 0) minutes = Tooltip(root, panel, anchor.bounds, scale);
        return match.Groups["p"].Value + " " + minutes.ToString(CultureInfo.InvariantCulture);
    }

    static string Panel(AutomationElement root, double scale)
    {
        if (root == null) return null;
        Rect bounds = root.Current.BoundingRectangle;
        if (bounds.IsEmpty) return null;
        // Use a fixed menu action as anchor. Do not enumerate text in the
        // document, editor, conversation history or an arbitrary window.
        foreach (AutomationElement action in root.FindAll(TreeScope.Descendants, manage))
        {
            Rect button = action.Current.BoundingRectangle;
            if (button.IsEmpty || button.Width <= 0 || button.Height <= 0 ||
                button.Left - bounds.Left > 500 * scale || bounds.Bottom - button.Bottom > 380 * scale ||
                !bounds.Contains(button.Left + button.Width / 2, button.Top + button.Height / 2)) continue;
            AutomationElement current = action;
            for (int i = 0; i < 9; i++)
            {
                current = TreeWalker.RawViewWalker.GetParent(current);
                if (current == null || Automation.Compare(current, root)) break;
                var type = current.Current.ControlType;
                if (type == ControlType.Document || type == ControlType.Edit ||
                    type == ControlType.List || type == ControlType.ListItem || type == ControlType.Window) break;
                Rect r = current.Current.BoundingRectangle;
                if (r.IsEmpty || r.Width < 116 * scale || button.Top - r.Top < 34 * scale) continue;
                if (r.Width > 540 * scale || r.Height > 540 * scale) break;
                string found = ReadCard(root, current, r, button, scale);
                if (found != null) return found;
            }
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
            SetProcessDPIAware();
            using (var owner = Process.GetProcessById(parent))
            using (var app = Process.GetProcessById(pid))
            {
                var timer = Stopwatch.StartNew();
                CursorPoint prior = new CursorPoint { x = -1, y = -1 };
                long moved = 0, scan = -2000;
                while (timer.ElapsedMilliseconds < 28000 && !owner.HasExited && !app.HasExited)
                {
                    IntPtr window = GetForegroundWindow();
                    int active;
                    GetWindowThreadProcessId(window, out active);
                    CursorPoint pos;
                    WindowRect r;
                    if (active != pid || !GetCursorPos(out pos) || !GetWindowRect(window, out r)) return 0;
                    long now = timer.ElapsedMilliseconds;
                    if (prior.x != pos.x || prior.y != pos.y) { prior = pos; moved = now; }
                    double scale = Math.Max(1, GetDpiForWindow(window) / 96.0);
                    if (pos.x >= r.left && pos.x <= Math.Min(r.right, r.left + 580 * scale) &&
                        pos.y <= r.bottom && pos.y >= Math.Max(r.top, r.bottom - 420 * scale) &&
                        now - moved >= 180 && now - scan >= (moved > scan ? 500 : 1800))
                    {
                        scan = now;
                        string value = Panel(AutomationElement.FromHandle(window), scale);
                        if (value != null && GetForegroundWindow() == window && !owner.HasExited && !app.HasExited)
                        {
                            byte[] bytes = Encoding.ASCII.GetBytes(value + "\n");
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
