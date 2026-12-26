"""Checks for the hidden-window counterpart of the foreground strip bridge."""
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch

from insights import BASE_PROVIDERS
from strip_data import StripData


NOW = int(dt.datetime.fromisoformat("2026-12-16T00:30:00+08:00").timestamp())
WEEK = dict(provider="Codex", origin="local", window="7天额度", unit="%", observedAt=NOW-3600,
            remaining=56, resetAt=NOW+86400)
HOURS = dict(WEEK, window="5小时额度", observedAt=NOW-901, remaining=23, resetAt=NOW+1200)
AG = dict(WEEK, provider="Antigravity", origin="ag-app", sharedGroup="Gemini",
          window="Gemini · 5小时额度", observedAt=NOW-10, remaining=100, resetAt=None)
OTHER = dict(AG, window="Claude与GPT · 7天额度", sharedGroup="Claude与GPT", remaining=5)
OPTIONS = dict(tool="Codex", peer="Antigravity", dualLeft="quota", dualRight="quota")
MODELS = [dict(source="Codex", model="gpt-6", tokens=42),
          dict(source="Antigravity", model="gemini-4", tokens=66)]
FRAME = dict(second=NOW, points=[dict(second=NOW, models=MODELS)],
             activity={"Codex": dict(running=1), "Antigravity": dict(waiting=1, askId="id", details=["待授权"])})
ROOT = Path(__file__).resolve().parents[1]


class StripTests(unittest.TestCase):
    def setUp(self):
        self.server = Mock()
        self.server.ledger.change_id = 40
        self.server.preferences.get.return_value = {}
        self.server.insights.quotas.return_value = dict(windows=[WEEK, HOURS, AG, OTHER],
                                                        providers=BASE_PROVIDERS)
        self.strip = StripData(self.server)
        tm = patch("strip_data.time")
        self.clock = tm.start()
        self.addCleanup(tm.stop)
        self.clock.time.return_value = NOW
        self.clock.monotonic.return_value = 10
        activity = patch("strip_data.desktop_activity.activity")
        self.activity = activity.start()
        self.addCleanup(activity.stop)
        self.activity.return_value = dict(week=[0, 0, 0, 0, 0, 0, 20000],
            today=dict(tokens=20000, cost=.003, pricedTokens=12),
            peerToday=dict(tokens=0, cost=0, pricedTokens=0),
            todayTotals=dict(tokens=20000, cost=.003, pricedTokens=12),
            recent=[dict(time="00:27", model="gpt-6", tokens=1234)])

    def test_stale_time_weekly_filter_and_independent_signal_labels(self):
        self.server.preferences.get.return_value = dict(codexWeeklyOnly=True)
        opts = dict(OPTIONS, dualLeftCaption="status", dualRightCaption="status")
        reading = self.strip.read(opts, FRAME, False)
        self.assertEqual(len(reading["windows"]), 1)
        self.assertEqual(reading["windows"][0]["syncTime"], "12/15 23:30")
        self.assertEqual(reading["quota"], "56.00%")
        self.assertEqual(reading["peerQuota"], "100.00%")
        self.assertEqual(reading["leftLabel"], "Codex · 运行中")
        self.assertTrue(reading["rightLabel"].endswith("待授权"))
        self.assertEqual(reading["peerActivity"]["askId"], "id")
        self.clock.time.return_value = NOW+6
        reading = self.strip.read(opts, FRAME, False)
        self.assertEqual(reading["peerActivity"], {})
        self.assertTrue(reading["leftLabel"].endswith("空闲"))

    def test_no_fallback_to_wrong_period_or_pool(self):
        opts = dict(OPTIONS, dualLeftPeriod="five", dualRightPeriod="week")
        reading = self.strip.read(opts, FRAME, False)
        self.assertEqual(reading["quota"], "23.00%")
        self.assertEqual(reading["peerQuota"], "—")
        self.assertEqual(reading["peerWindows"][0]["sharedGroup"], "Gemini")
        self.assertEqual(reading["peerWindows"][1]["value"], "100.00%")
        self.clock.time.return_value = NOW+1200
        reading = self.strip.read(opts, FRAME, False)
        self.assertTrue(reading["windows"][0]["missing"])
        self.assertEqual(reading["windows"][1]["value"], "56.00%")

    def test_rollup_cache_change_day_refresh_and_no_unpriced_zero(self):
        opts = dict(OPTIONS, dualRight="tokens")
        reading = self.strip.read(opts, FRAME, False)
        self.assertEqual(reading["today"], "2万")
        self.assertEqual(reading["toolCost"], "小计 <$0.01")
        self.assertEqual(reading["peerCost"], "$0.00")
        self.assertEqual(reading["recent"][0]["tokens"], "1,234")
        self.strip.read(opts, FRAME, False)
        self.assertEqual(self.activity.call_count, 1)
        self.assertEqual(self.server.insights.quotas.call_count, 1)
        self.assertEqual(self.activity.call_args.kwargs["peer"], "Antigravity")
        self.server.ledger.change_id += 1
        self.activity.return_value["today"]["pricedTokens"] = 0
        self.assertEqual(self.strip.read(opts, FRAME, False)["toolCost"], "待计价")
        self.clock.time.return_value += 86400
        self.strip.read(opts, FRAME, False)
        self.assertEqual(self.activity.call_count, 3)
        self.strip.read(opts, FRAME, False, force=True)
        self.server.insights.quotas.assert_called_with(force=True)
        self.assertEqual(self.activity.call_count, 4)

    def test_quota_read_failure_retains_values_but_disables_low_warning(self):
        self.strip.read(OPTIONS, FRAME, False)
        self.server.insights.quotas.side_effect = OSError()
        reading = self.strip.read(OPTIONS, FRAME, False, force=True)
        self.assertEqual(reading["peerQuota"], "100.00%")
        self.assertTrue(reading["peerWindows"][0]["aged"])
        self.assertIn("读取失败", reading["peerFreshness"])

    def test_boost_only_on_eligible_windows_and_selected_theme(self):
        self.server.preferences.get.return_value = dict(themeAccent="#abcdef", reduceMotion=True)
        self.strip.pace = Mock()
        self.strip.pace.percent.return_value = 22.875, True
        opts = dict(OPTIONS, face="light")
        reading = self.strip.read(opts, FRAME, True)
        self.assertEqual(reading["quota"], "≈22.88%")
        self.assertEqual(reading["peerQuota"], "100.00%")
        self.assertEqual(reading["accent"], "#abcdef")
        self.assertEqual(reading["bg"], "#f2f1f6")
        self.assertTrue(reading["reduced"])
        self.assertEqual(self.strip.pace.percent.call_count, 2)
        self.assertEqual(self.strip.read(opts, FRAME, False)["quota"], "23.00%")

    def test_activity_precedes_recent_models_and_stays_stable(self):
        first = self.strip.read({}, FRAME, False)
        second = self.strip.read({}, dict(FRAME, activity={"Antigravity": dict(running=1)}), False)
        self.assertEqual(first["sourceName"], second["sourceName"])
        self.assertEqual(first["peerName"], second["peerName"])
        frame = dict(FRAME, activity={"Claude Code": dict(waiting=1)})
        self.assertEqual(self.strip.read({"tool": "Antigravity"}, frame, False)["peerName"], "Claude Code")

    @unittest.skipUnless(shutil.which("node"), "Node required for browser parity check")
    def test_pair_matches_actual_browser_projection(self):
        cases = [dict(OPTIONS, dualLeftPeriod=cycle, dualRightPeriod=cycle,
                      dualLeftCaption=mode, dualRightCaption=mode, dualLeftText="助手", dualRightText="另一工具")
                 for cycle in ["week", "five", "auto"]
                 for mode in ["auto", "name", "status", "custom", "reset"]]
        cases += [dict(OPTIONS, dualLeft="second"), {}, dict(tool="Antigravity", peer="none")]
        data = dict(cases=cases, now=NOW, models=MODELS, activity=FRAME["activity"],
                    quota=self.server.insights.quotas.return_value)
        # Exercise the original desktopPair closure with a stub native bridge.
        js = """
const fs=require('node:fs'),vm=require('node:vm');
const d=JSON.parse(fs.readFileSync(0,'utf8'));
const script=n=>fs.readFileSync('web/'+n+'.js','utf8');
const window={addEventListener(){},chrome:{webview:{postMessage(){},addEventListener(){}}}};
const ctx={window,prefs:{},document:{querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}},
    matchMedia:()=>({addEventListener(){}}),get:async()=>d.quota,setInterval(){},setTimeout(){},clearTimeout(){},
    Date:class extends Date{static now(){return d.now*1000;}},
    InfiniteBoost:{desktopModels:()=>d.models,desktopSignals:()=>d.activity}};
(async()=>{
    const insights=vm.runInNewContext(script('quota-pace')+';'+script('insights')+';StudioInsights;',ctx);
    await insights.loadQuota(true);
    const pair=vm.runInNewContext(script('desktop').replace('  send("ready");',
        '  return options=>{host={options};return desktopPair()};'),{...ctx,StudioInsights:insights});
    process.stdout.write(JSON.stringify(d.cases.map(pair)));
})();
"""
        raw = subprocess.check_output(["node", "-e", js], input=json.dumps(data).encode(), cwd=ROOT, timeout=15)
        for opts, expected in zip(cases, json.loads(raw), strict=True):
            reading = self.strip.read(opts, FRAME, False)
            self.assertEqual({k: reading[k] for k in expected}, expected, opts)
