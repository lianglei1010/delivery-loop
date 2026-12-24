import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

runner=Path(os.environ.get('DELIVERY_SCRIPT',Path(__file__).resolve().parents[1]/'delivery-loop/scripts/delivery.py'))

class Targets(unittest.TestCase):
    def cli(self,*args,ok=True):
        p=subprocess.run([sys.executable,str(runner),'--run',self.run_dir,*args],capture_output=True,text=True)
        self.assertEqual(p.returncode==0,ok,p.stdout+p.stderr)
        return p.stdout+p.stderr

    def git(self,*args):
        return subprocess.check_output(['git','-C',self.src,*args],text=True).strip()

    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.src=Path(root.name)/'repo'
        self.src.mkdir()
        self.run_dir=Path(root.name)/'run'
        self.init=('init','--source',self.src,'--kb',self.src,'--requirement','branch test')
        self.git('init','-q','-b','main')
        self.git('config','user.name','Test')
        self.git('config','user.email','test@example.invalid')
        self.git('config','commit.gpgsign','false')
        self.git('config','core.hooksPath','/dev/null')
        self.file=self.src/'a.txt'
        self.file.write_text('one\n')
        self.git('add','a.txt')
        self.git('commit','-qm','one')
        self.git('branch','feature/demo')
        self.file.write_text('two\n')
        self.git('commit','-qam','two')

    def prepare(self,name):
        self.cli(*self.init,'--output','branch','--branch',name)
        self.assertEqual((self.run_dir/'base/a.txt').read_text().strip(),self.git('show',name+':a.txt'))
        plan=self.run_dir/'plan'
        for n in ('implementation','verification'):
            (plan/(n+'.md')).write_text('ok')
        case=dict(id='value',name='value',input='a.txt',expected='three',expectLine='three',
                  argv=['python3','-c','print(open("a.txt").read().strip())'])
        (plan/'cases.json').write_text(json.dumps([case]))
        self.cli('approve',json.loads(self.cli('status'))['revision'])
        (self.run_dir/'work/a.txt').write_text('three\n')
        self.cli('verify','--change','three')

    def test_choice(self):
        choices=json.loads(self.cli('targets','--source',self.src))
        self.assertEqual(choices['current'],'main')
        self.assertIn('feature/demo',choices['branches'])
        self.assertIn('选择交付方式',self.cli(*self.init,ok=False))
        self.cli(*self.init,'--output','branch',ok=False)
        self.cli(*self.init,'--output','branch','--branch','absent',ok=False)
        self.cli(*self.init,'--output','patch','--branch','main',ok=False)
        self.assertFalse(self.run_dir.exists())

    def test_other_branch(self):
        self.file.write_text('uncommitted')
        self.prepare('feature/demo')
        self.cli('deliver','--message','done')
        self.assertEqual(self.git('show','feature/demo:a.txt'),'three')
        self.assertEqual(self.file.read_text(),'uncommitted')
        self.assertEqual(self.git('branch','--show-current'),'main')
        self.assertEqual(json.loads(self.cli('status'))['phase'],'DELIVERED')
        self.cli('deliver','--message','again',ok=False)

    def test_current_branch(self):
        self.prepare('main')
        self.file.write_text('user edit')
        self.assertIn('未提交',self.cli('deliver','--message','done',ok=False))
        self.assertEqual(self.file.read_text(),'user edit')
        self.file.write_text('two\n')
        self.cli('deliver','--message','done')
        self.assertEqual(self.file.read_text(),'three\n')
        self.assertEqual(self.git('status','--porcelain'),'')

    def test_moved(self):
        self.prepare('feature/demo')
        self.git('branch','-f','feature/demo','main')
        self.assertIn('已移动',self.cli('deliver','--message','done',ok=False))
        self.assertEqual(self.git('show','feature/demo:a.txt'),'two')

    def test_modified_patch(self):
        self.prepare('main')
        (self.run_dir/'changes.patch').write_text('tampered')
        self.cli('deliver','--message','done',ok=False)
        self.assertEqual(self.git('show','main:a.txt'),'two')
