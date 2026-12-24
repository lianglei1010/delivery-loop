import os, json, subprocess, sys, tempfile, unittest, runpy
from unittest import mock
from pathlib import Path
runner=Path(os.environ.get('DELIVERY_SCRIPT',Path(__file__).resolve().parents[1]/'delivery-loop/scripts/delivery.py'))
class TestLoop(unittest.TestCase):
    def cli(self,*args,code=0):
        p=subprocess.run([sys.executable,str(runner),'--run',str(self.r),*args],capture_output=True,text=True)
        self.assertEqual(p.returncode,code,p.stdout+p.stderr)
        return p.stdout+p.stderr
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        self.src=root/'项目'
        self.src.mkdir()
        self.kb=root/'文档'
        self.kb.mkdir()
        self.r=root/'task'
        (self.kb/'api.md').write_text('分页默认值为20')
        (self.src/'api.py').write_text('def legacy(): return 20\ndef new(): return 10\n')
        self.cli('init','--source',str(self.src),'--kb',str(self.kb),'--requirement','分页一致','--output','patch')
        self.plan=self.r/'plan'
        (self.plan/'implementation.md').write_text('修改 new 的默认值')
        (self.plan/'verification.md').write_text('对比两端分页大小，都应为20')
        self.test=self.plan/'checks/check.py'
        self.test.write_text("""import os,runpy
old=runpy.run_path(os.environ['BASE']+'/api.py')['legacy']()
new=runpy.run_path('api.py')['new']()
print('old=',old,'new=',new)
assert old==new==20
""")
        (self.plan/'cases.json').write_text(json.dumps([dict(id='page',name='分页',input='无参数',expected='20',argv=['python3','../checks/check.py'])]))
    def approve(self):
        self.cli('approve',json.loads(self.cli('status'))['revision'])
    def test_loop(self):
        self.assertIn('20',self.cli('search','分页'))
        (self.kb/'api.md').write_text('分页文档更新')
        self.assertIn('更新',self.cli('search','分页'))
        self.assertIn('审批',self.cli('verify','--change','before',code=1))
        self.approve()
        self.assertIn('new= 10',self.cli('verify','--change','first',code=1))
        (self.r/'work/api.py').write_text((self.src/'api.py').read_text().replace('10','20'))
        self.cli('verify','--change','修改默认值')
        self.assertIn('10',(self.src/'api.py').read_text())
        subprocess.run(['git','apply','--check','-p2',str(self.r/'changes.patch')],cwd=self.src,check=True)
        self.assertTrue((self.r/'reports/delivery.md').is_file())
    def test_pause(self):
        self.approve()
        for code in [1,1,3]:
            self.cli('verify','--change','failed',code=code)
        self.assertIn('new= 10',(self.r/'reports/handoff.md').read_text())
        self.assertIn('暂停',self.cli('verify','--change','fourth',code=1))
        self.cli('resume','--decision','演练同意复验')
        self.cli('verify','--change','failed',code=1)
        status=json.loads(self.cli('status'))
        self.assertEqual(status['failures']['code'],4)
        self.assertEqual(status['window']['rounds'],1)
        self.assertEqual(status['history'][-1]['sameFailureCount'],1)
    def test_gate(self):
        self.approve()
        self.test.write_text('print(0)')
        self.assertIn('方案已变更',self.cli('verify','--change','修改断言',code=1))
    def test_sandbox(self):
        self.test.write_text(f"""import socket, pathlib
p=pathlib.Path({str(self.src/'api.py')!r})
for op in [lambda:p.read_text(),lambda:p.write_text('bad'),lambda:socket.socket(socket.AF_INET,socket.SOCK_DGRAM).connect(('192.0.2.1',9))]:
    try: op()
    except (PermissionError,FileNotFoundError): pass
    except OSError as e:
        import errno
        if e.errno not in (errno.ENETUNREACH,errno.EHOSTUNREACH,errno.EADDRNOTAVAIL): raise
    else: raise RuntimeError('not blocked')
pathlib.Path('scratch').write_text('OK')
""")
        self.approve()
        self.cli('verify','--change','沙盒验证')
        self.assertFalse((self.r/'work/scratch').exists())
    def test_missing_backend_preserves_state(self):
        self.approve()
        with mock.patch.dict(os.environ, DELIVERY_SANDBOX='/does/not/exist'):
            self.assertIn('DELIVERY_SANDBOX', self.cli('verify','--change','test',code=1))
            state=json.loads(self.cli('status'))
            self.assertEqual(state['phase'],'FIX')
            self.assertEqual(state['failures'],{'environment':1})
            self.assertEqual(state['history'][-1]['stage'],'preflight')

    def test_harness(self):
        self.approve()
        setup=self.r/'harness/setup.py'
        setup.write_text('raise ValueError("setup failed")')
        self.cli('verify','--change','harness',code=1)
        status=json.loads(self.cli('status'))
        self.assertEqual(status['failures'],{'harness':1})
        self.assertEqual(status['revision'],status['approval'])
        setup.write_text('print("prepared")')
        self.cli('verify','--change','next',code=1)
        self.assertEqual(json.loads(self.cli('status'))['failures'],{'harness':1,'code':1})
        (self.r/'work/api.py').write_text((self.src/'api.py').read_text().replace('10','20'))
        self.cli('verify','--change','fixed')
        report=json.loads((self.r/'delivery/tests.json').read_text())
        self.assertEqual(report[0]['status'],'PASS')
        self.assertTrue((self.r/'delivery'/report[0]['log']).is_file())
        self.assertTrue((self.r/'delivery/00-交付说明.md').exists())

    def test_wrong_output(self):
        rows=json.loads((self.plan/'cases.json').read_text())
        rows[0]['expectLine']='wanted'
        (self.plan/'cases.json').write_text(json.dumps(rows))
        self.test.write_text('print("wrong")')
        self.approve()
        (self.r/'harness/setup.py').write_text('print("wanted")')
        self.cli('verify','--change','must fail',code=1)

    def test_source_strict(self):
        self.r=self.r.parent/'strict'
        self.cli('init','--source',str(self.src),'--kb',str(self.kb),'--mode','strict','--output','source','--requirement','test')
        import shutil
        for n in ('implementation.md','verification.md','cases.json','checks/check.py'):
            shutil.copy(self.plan/n,self.r/'plan'/n)
        self.approve()
        (self.r/'harness/setup.py').write_text('print("ok")')
        self.assertIn('方案已变更',self.cli('verify','--change','test',code=1))
        self.approve()
        (self.r/'work/api.py').write_text((self.src/'api.py').read_text().replace('10','20'))
        self.cli('verify','--change','pass')
        self.assertEqual((self.r/'delivery/source/api.py').read_text(),(self.r/'work/api.py').read_text())

    def test_setup_cannot_change_source(self):
        self.approve()
        (self.r/'harness/setup.py').write_text("from pathlib import Path; Path('api.py').write_text('bad')")
        self.assertIn('准备步骤修改了源码',self.cli('verify','--change','modified',code=1))

    def test_preflight_and_cache(self):
        with mock.patch.dict(os.environ,DELIVERY_PROFILE=self.r.name+str(self.r.parent)):
            first=json.loads(self.cli('preflight'))
            second=json.loads(self.cli('preflight'))
            self.assertEqual(first['stack'],'python')
            self.assertFalse(first['reused'])
            if first['backend']!='adapter':
                self.assertTrue(second['reused'])
        self.r=self.r.parent/'missing-tool'
        self.cli('init','--source',str(self.src),'--kb',str(self.kb),'--requirement','probe','--output','patch','--tool','absent-tool-345753')
        self.assertIn('absent-tool-345753',self.cli('preflight',code=1))

    def test_auto_requires_authorization(self):
        self.r=self.r.parent/'auto'
        self.assertIn('授权',self.cli('init','--source',str(self.src),'--kb',str(self.kb),
                           '--requirement','probe','--mode','auto',code=1))

class UnixBackends(unittest.TestCase):
    def setUp(self):
        self.mod=runpy.run_path(str(runner))
    def test_linux_command(self):
        with mock.patch.dict(os.environ, DELIVERY_SANDBOX=''), mock.patch.object(sys,'platform','linux'), mock.patch('shutil.which',return_value='/usr/bin/bwrap'):
            engine=self.mod['backend']()
            self.assertEqual(engine[0],'bubblewrap')
            cmd,env=self.mod['command'](engine,Path('/tmp/test space'),['python3','../checks/example.py'])
            self.assertIn('--unshare-all',cmd)
            self.assertNotIn('--share-net',cmd)
            self.assertEqual(env['BASE'],'/box/base')
            self.assertEqual(cmd[-8:],['--bind','/tmp/test space','/box','--chdir','/box/work','--','python3','../checks/example.py'])
    def test_other_unix(self):
        with mock.patch.object(sys,'platform','freebsd14'), mock.patch.dict(os.environ, DELIVERY_SANDBOX=''):
            with self.assertRaises(ValueError):
                self.mod['backend']()
            with mock.patch.dict(os.environ, DELIVERY_SANDBOX=sys.executable):
                engine=self.mod['backend']()
                self.assertEqual(engine[0],'adapter')
                cmd,env=self.mod['command'](engine,Path('/tmp/temp space'),['prog','a b'])
                self.assertEqual(cmd[1:],['/tmp/temp space','--','prog','a b'])
                self.assertEqual(env['CHECKS'],'/tmp/temp space/checks')

if __name__=='__main__': unittest.main()
