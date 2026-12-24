import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

runner=Path(os.environ.get('DELIVERY_SCRIPT',Path(__file__).resolve().parents[1]/'delivery-loop/scripts/delivery.py'))
sys.path.insert(0,str(runner.parent))
import knowledge_config as kb


class Knowledge(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.docs=self.root/'知识 库'
        self.project=self.root/'project'
        self.home=self.root/'home'
        for folder in (self.docs,self.project,self.home):
            folder.mkdir()
        (self.docs/'api.md').write_text('这是专有字段 abc_007')
        env=mock.patch.dict(os.environ,HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.run=self.root/'run'
        self.init=['init','--source',str(self.project),'--requirement','test','--output','patch']

    def cli(self,*args,ok=True):
        p=subprocess.run([sys.executable,str(runner),'--run',self.run,*args],
                         capture_output=True,text=True,stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode==0,ok,p.stdout+p.stderr)
        return (p.stdout+p.stderr).strip()

    def test_first_use_reuse(self):
        self.assertEqual(json.loads(self.cli('kb','show'))['status'],'missing')
        self.assertIn('kb set',self.cli(*self.init,ok=False))
        self.assertFalse(self.run.exists())
        saved=json.loads(self.cli('kb','set',self.docs,self.docs))
        self.assertEqual(saved['kb'],[str(self.docs)])
        self.assertEqual(Path(saved['config']).stat().st_mode & 0o777,0o600)
        self.cli(*self.init)
        self.assertIn('abc_007',self.cli('search','abc_007'))
        self.assertEqual(json.loads(self.cli('kb','reset'))['status'],'missing')
        self.assertTrue(self.docs.is_dir())
        self.assertEqual(json.loads(self.cli('status'))['kb'],[str(self.docs)])

    def test_invalid_and_override(self):
        self.cli('kb','set',self.docs)
        self.cli('kb','set',self.project,self.root/'missing',ok=False)
        self.cli('kb','set',self.home,ok=False)
        self.cli(*self.init,'--kb',self.project)
        self.assertEqual(json.loads(self.cli('status'))['kb'],[str(self.project)])
        self.assertEqual(kb.show()['kb'],[str(self.docs)])
        self.docs.rename(self.root/'moved')
        self.assertEqual(kb.show()['status'],'invalid')
        kb.location().write_text('{')
        self.assertEqual(kb.show()['status'],'invalid')
        self.cli('kb','set',self.project)
        self.assertEqual(kb.show()['status'],'ready')

    def test_interactive(self):
        with mock.patch('sys.stdin.isatty',return_value=True),mock.patch('builtins.input',return_value=str(self.docs)) as prompt:
            self.assertEqual(kb.defaults(),[self.docs])
            self.assertEqual(kb.defaults(),[self.docs])
            prompt.assert_called_once()

    def test_isolation(self):
        kb.configure([str(self.docs)])
        with mock.patch.object(kb,'machine_id',return_value='another-machine'):
            self.assertEqual(kb.show()['status'],'missing')
        with mock.patch('os.getuid',return_value=os.getuid()+1):
            self.assertEqual(kb.show()['status'],'missing')
        with mock.patch.dict(os.environ,DELIVERY_PROFILE='another-environment'):
            self.assertEqual(kb.show()['status'],'ready')
