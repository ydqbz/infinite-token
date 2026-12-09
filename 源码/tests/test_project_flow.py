import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from flow import ProjectFlow, breakdown
from ledger import Ledger
from preferences import Preferences


class FlowAndSettingsTests(unittest.TestCase):
    def test_unknown_inclusive_input_is_not_counted_twice(self):
        parts=breakdown(dict(input=100,cached=70,output=20,complete=False),{},120)
        self.assertEqual(sum(x[1] for x in parts),120)
        self.assertEqual(dict((label,n) for label,n,_ in parts),{"缓存读取":70,"输出（含推理）":20,"未分项":30})
        self.assertTrue(all(amount is None for _,_,amount in parts))

    def test_project_groups_use_same_totals_and_only_priced_parts(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            l=Ledger(Path(tmp));flow=ProjectFlow(l)
            with l.db() as db:
                for uid,day,project,n,c in [('x','2026-12-01','一',30,None),('y','2026-12-02','二',60,0.25),('z','2026-12-03','三',70,1)]:
                    event=dict(total=n,output=n,complete=False)
                    db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)',('tool',uid,day,'m',project,'s',n,'公司',c,json.dumps(event)))
            with patch.object(l,'quote_event',create=True,return_value=dict(cost=.25,items=[dict(label='输出（含推理）',tokens=60,cost=.25)])):
                result=flow.read('2026-12-02',2)
            self.assertEqual(result['totals'],dict(tokens=90,pricedTokens=60,events=2,cost=.25))
            self.assertEqual(result['projects'][0]['project'],'二')
            self.assertEqual(result['projects'][1]['models'][0]['items'][0]['pricedTokens'],0)
            self.assertEqual(flow.read('2026-12-02',2),result)

    def test_settings_survive_relaunch_and_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Preferences(tmp)
            p.save({'pageSize':28});p.save({'drawerWidth':700})
            self.assertEqual(Preferences(tmp).get(),{'pageSize':28,'drawerWidth':700})
            with self.assertRaises(ValueError):p.save({'bad':{'invalid':1}})

