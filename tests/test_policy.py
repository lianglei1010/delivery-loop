import os
import sys
import unittest
from pathlib import Path
from unittest import mock

runner=Path(os.environ.get('DELIVERY_SCRIPT',Path(__file__).resolve().parents[1]/'delivery-loop/scripts/delivery.py'))
sys.path.insert(0,str(runner.parent))
import policy
import adapters


class Policies(unittest.TestCase):
    def setUp(self):
        self.s={'policy':dict(policy.DEFAULTS,mode='standard'),'failures':{}}
        policy.reset(self.s)

    def fail(self,text='AssertionError',stage='case',rc=1):
        self.s['window']['rounds']+=1
        return policy.failure(self.s,'one',stage,rc,text)

    def test_classification(self):
        for log,group in [('AssertionError','code'),('Bad pathname','environment'),
                          ('Foo.java:12: error','code'),('ModuleNotFoundError','environment'),
                          ('Operation not permitted','environment'),('unknown','unknown')]:
            self.assertEqual(self.fail(log)['group'],group)
        self.assertEqual(self.fail('error','setup')['category'],'HARNESS')
        self.assertEqual(self.fail(rc=124)['category'],'TIMEOUT')

    def test_fingerprint(self):
        self.fail('AssertionError /private/tmp/tmp12345/work')
        self.assertEqual(self.fail('AssertionError /private/tmp/tmpabcd/work')['sameFailureCount'],2)
        self.assertEqual(self.fail('AssertionError another failure')['sameFailureCount'],1)

    def test_auto_limit(self):
        self.s['policy'].update(mode='auto',attempts=4)
        for _ in range(3):
            self.assertTrue(self.fail()['retryable'])
        self.assertEqual(len(self.s['automaticRecoveries']),1)
        self.assertTrue(self.fail()['budgetExhausted'])
        self.assertEqual(self.s['phase'],'PAUSED')

    def test_strict_blocks(self):
        self.s['policy'].update(mode='strict',environment=1)
        self.fail(stage='preflight')
        self.assertEqual(self.s['phase'],'BLOCKED')
        self.assertNotIn('code',self.s['failures'])

    def test_no_cross_user_host_or_profile(self):
        def key():
            return adapters.scope(('test',sys.executable),'java8')
        base=key()
        with mock.patch('os.getuid',return_value=999999):
            self.assertNotEqual(base,key())
        with mock.patch('platform.node',return_value='other-host'):
            self.assertNotEqual(base,key())
        with mock.patch.dict(os.environ,DELIVERY_PROFILE='other-profile'):
            self.assertNotEqual(base,key())
        with mock.patch('platform.machine',return_value='other-cpu'):
            self.assertNotEqual(base,key())
        self.assertEqual(base,key())


if __name__=='__main__':
    unittest.main()
