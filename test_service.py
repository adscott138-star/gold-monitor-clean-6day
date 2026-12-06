"""服务并发和请求验证。使用内存桩，不取网络、不写线上文件。"""
import os
os.environ['DISABLE_BACKGROUND_REFRESH']='1'
import unittest
import threading
import time
from unittest.mock import patch
import server


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.client=server.app.test_client()
        server._snapshot.update(ts=0,payload=None)
        server._macro.update(last=None,running=False)

    def test_scenario_request_validation(self):
        cases=[{'probs':{'A':-1}},{'probs':{'X':1}},{'probs':{'A':True}},{'probs':{'A':'40'}},
               {'probs':{'A':0,'B':0,'C':0}}, {'probs':[]}, []]
        with patch.object(server,'_build',return_value={'indicators':{'gold':4000}}):
            for body in cases:
                self.assertEqual(self.client.post('/api/scenario',json=body).status_code,400)
            for body in ({'probs':{}},{'probs':{'A':100}}):
                r=self.client.post('/api/scenario',json=body)
                self.assertEqual(r.status_code,200)
                d=r.json['data'];self.assertAlmostEqual(sum(x['eff_prob'] for x in d['rows']),100,places=3)
                self.assertTrue(3560<=d['target']<=4500)

    def test_json_nan_rejected(self):
        r=self.client.post('/api/scenario',data='{"probs":{"A":NaN}}',content_type='application/json')
        self.assertEqual(r.status_code,400)

    def test_refresh_failure_clears_flag_and_can_retry(self):
        with patch.object(server.sources,'refresh_macro',side_effect=RuntimeError('mock failure')):
            self.assertTrue(server._refresh_once())
            self.assertFalse(server._macro['running']);self.assertFalse(server._refresh_lock.locked())
        with patch.object(server.sources,'refresh_macro',return_value={'at':'ok'}):
            self.assertTrue(server._refresh_once());self.assertEqual(server._macro['last']['at'],'ok')

    def test_refresh_single_flight(self):
        started=threading.Event();release=threading.Event();calls=[]
        def work():
            calls.append(1);started.set();release.wait(2);return {'at':'done'}
        with patch.object(server.sources,'refresh_macro',side_effect=work):
            t=threading.Thread(target=server._refresh_once);t.start();self.assertTrue(started.wait(2))
            self.assertFalse(server._refresh_once());release.set();t.join(2)
        self.assertEqual(len(calls),1);self.assertFalse(server._macro['running'])

    def test_snapshot_build_single_flight(self):
        calls=[]
        def build(): calls.append(1);time.sleep(.02);return {'id':len(calls)}
        outputs=[]
        with patch.object(server,'_build',side_effect=build):
            threads=[threading.Thread(target=lambda:outputs.append(server.get_snapshot())) for _ in range(8)]
            for t in threads:t.start()
            for t in threads:t.join(2)
        self.assertEqual(len(calls),1);self.assertEqual(len(outputs),8)
        self.assertTrue(all(o[0]['id']==1 for o in outputs))

    def test_no_public_traceback(self):
        with patch.object(server,'_build',side_effect=RuntimeError('private mock')):
            r=self.client.get('/api/snapshot')
        self.assertEqual(r.status_code,500);self.assertNotIn('tb',r.json)
        self.assertNotIn('private mock',r.text)


if __name__=='__main__':unittest.main()
