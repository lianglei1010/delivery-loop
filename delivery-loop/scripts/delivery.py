#!/usr/bin/env python3
"""Single-user delivery loop. Run with Python 3.9+ on Unix."""
import argparse, time, fcntl, hashlib, json, os, re, shutil, signal, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT/'scripts'))
import adapters, policy, flow, targets, knowledge_config
SKIP = {'.git', '.svn', '.venv', 'node_modules', '__pycache__', '.delivery-loop', '.ssh', '.aws'}
def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def save(p, data):
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(p)

def read(p):
    return json.loads(p.read_text())

def files(root):
    for base, dirs, names in os.walk(root):
        base = Path(base)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (base/d).is_symlink())
        for n in sorted(names):
            p = base/n
            if p.is_symlink() or not p.is_file() or n.startswith('.env') or n.endswith(('.key','.pem','.p12','.pyc')) or n in ('.netrc','.npmrc','credentials.json','.DS_Store'):
                continue
            yield p

def copy(src, dest):
    dest.mkdir()
    for p in files(src):
        target = dest/p.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)

def check_tree(root):
    # Never ship files absent from the tested snapshot, including hidden ignored paths.
    for base, dirs, names in os.walk(root):
        for name in dirs + names:
            p=Path(base)/name
            require(not p.is_symlink() and name not in SKIP,'不支持链接或排除目录 '+str(p))
    require(set(files(root))=={p for p in root.rglob('*') if not p.is_dir()},'请移除未纳入验证的文件')

def digest(root):
    h = hashlib.sha256()
    for p in files(root):
        h.update(json.dumps([str(p.relative_to(root)),p.stat().st_mode,hashlib.sha256(p.read_bytes()).hexdigest()]).encode())
    return h.hexdigest()

def knowledge(s, words):
    results = []
    for base in s['kb']:
        root = Path(base)
        require(root.is_dir(), '知识目录不可用 '+base)
        for p in files(root):
            if p.suffix.lower() not in ('.md','.txt','.json','.yaml','.yml','.rst','.csv') or p.stat().st_size > 2000000:
                continue
            for n,line in enumerate(p.read_text(errors='replace').splitlines(),1):
                hits = sum(w.lower() in line.lower() for w in words)
                if hits:
                    results.append((hits, f'{p}:{n}  {line.strip()[:300]}'))
    for _,line in sorted(results, key=lambda x:-x[0])[:30]:
        print(line)
    print('匹配行数',len(results))

def init(a):
    src = a.source.resolve()
    kb = knowledge_config.validate(a.kb) if a.kb else knowledge_config.defaults()
    require(src.is_dir() and all(p.is_dir() for p in kb),'源项目和知识库必须是目录')
    require(all(not run.is_relative_to(p) for p in [src]+kb),'任务目录请放在项目和知识库之外')
    require(a.mode!='auto' or (a.authorization or '').strip(),'自动模式需要用户授权记录')
    require(all(re.fullmatch(r'[A-Za-z0-9_.+-]+',name) for name in a.tool),'依赖请指定工具名')
    limits=policy.DEFAULTS.copy()
    for item in a.limit:
        name,_,value=item.partition('=')
        require(name in limits and value.isdigit() and 1<=int(value)<=1440,'无效预算 '+item)
        limits[name]=int(value)
    require(a.output, '请先让用户选择交付方式：patch、source 或 branch（指定本地分支并提交，不推送）')
    require(a.output=='branch' or a.branch is None,'仅 branch 可指定 --branch')
    selected=targets.target(src,a.branch) if a.output=='branch' else {}
    run.mkdir(parents=True,exist_ok=False)
    for d in ('plan','reports','attempts','plan/checks','harness'):
        (run/d).mkdir()
    if selected:
        targets.snapshot(src,selected['baseCommit'],run/'base',SKIP)
    else:
        copy(src,run/'base')
    copy(run/'base',run/'work')
    for f in ['implementation.md','verification.md']:
        shutil.copy(ROOT/'assets/templates'/f,run/'plan'/f)
    (run/'plan/requirement.md').write_text(a.requirement.strip()+'\n')
    save(run/'plan/cases.json',[])
    stack=adapters.detect(run/'base',a.stack)
    settings=dict(limits,mode=a.mode,output=a.output,authorization=a.authorization,tools=a.tool,**selected)
    save(run/'plan/policy.json',dict(settings,stack=stack))
    save(state,dict(version=2,stack=stack,policy=settings,source=str(src),kb=list(map(str,kb)),phase='PLANNING',base=digest(run/'base'),failures={},history=[]))
    print(run)

def cases():
    rows=read(run/'plan/cases.json')
    require(isinstance(rows,list) and rows,'请填写 cases.json')
    ids=set()
    for row in rows:
        cid=row['id']
        require(re.fullmatch('[A-Za-z0-9_-]{1,64}',cid) and cid not in ids,'用例 ID 无效或重复')
        ids.add(cid)
        cmd=row['argv']
        require(isinstance(cmd,list) and cmd and all(isinstance(x,str) and x for x in cmd),'argv 必须是字符串数组')
        require(isinstance(row.get('timeout',60),int) and 1<=row.get('timeout',60)<=600,'超时应为 1–600 秒')
    return rows

PROFILE = """
(version 1)
(deny default)
(allow process-exec process-fork sysctl-read file-read*)
(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/var") (subpath "/private/tmp"))
(allow file-read* file-write* (subpath (param "BOX")))
(allow file-write* (literal "/dev/null"))
"""

SYSTEM_PATH = '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/pkg/bin'

def backend():
    adapter = os.environ.get('DELIVERY_SANDBOX')
    if adapter:
        path = Path(adapter)
        require(path.is_absolute() and path.is_file() and os.access(path, os.X_OK),
                'DELIVERY_SANDBOX 必须为可信的可执行文件绝对路径')
        return 'adapter', str(path.resolve())
    if sys.platform == 'darwin':
        tool = shutil.which('sandbox-exec', path='/usr/bin')
        name = 'macos'
    elif sys.platform.startswith('linux'):
        tool = shutil.which('bwrap', path=SYSTEM_PATH)
        name = 'bubblewrap'
    else:
        raise ValueError('当前 Unix 需要配置 DELIVERY_SANDBOX 隔离适配器')
    require(tool, '缺少 '+name+' 沙盒工具，拒绝直接执行')
    return name, tool

def command(engine, box, argv):
    name, tool = engine
    cmd = list(argv)
    root = '/box' if name == 'bubblewrap' else str(box)
    env = dict(HOME=root, TMPDIR=root, PATH=SYSTEM_PATH, LANG='C', PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', BASE=root+'/base', CHECKS=root+'/checks')
    if name == 'adapter':
        return [tool, str(box), '--', *cmd], env
    if name == 'macos':
        env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
        env['LANG'] = 'en_US.UTF-8'
        clt = '/Library/Developer/CommandLineTools/usr/bin/python3'
        if cmd[0] == 'python3' and Path(clt).is_file():
            cmd[0] = clt
        return [tool,'-D','BOX='+root,'-p',PROFILE,*cmd], env
    require(name == 'bubblewrap', '未知隔离后端')
    args = [tool, '--unshare-all', '--die-with-parent', '--new-session',
            '--cap-drop', 'ALL', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']
    for d in ('/usr','/bin','/sbin','/lib','/lib64','/lib32','/etc/ld.so.cache','/etc/alternatives'):
        if Path(d).exists():
            args.extend(['--ro-bind',d,d])
    return [*args, '--bind', str(box), root, '--chdir', root+'/work', '--', *cmd], env

def execute(row, engine, probe=False, info=None, evidence=None):
    with tempfile.TemporaryDirectory(dir='/private/tmp' if engine[0]=='macos' else None) as t:
        box=Path(t).resolve()
        for d in ('base','work','plan/checks'):
            target=box/Path(d).name
            if probe:
                target.mkdir()
            else:
                copy(run/d,target)
        if info and not probe and (run/'harness/setup.py').is_file():
            copy(run/'harness',box/'harness')
            # Optional build step. Run the approved test separately even after successful setup.
            setup=dict(argv=['python3','../harness/setup.py'],timeout=row.get('timeout',60))
            start=time.monotonic()
            locked={d:digest(box/d) for d in ('base','checks')}
            originals={p:adapters.fingerprint(p) for p in files(box/'work')}
            rc,log=launch(setup,engine,box,info)
            if evidence:
                (evidence/'setup.log').write_text(log)
            if rc:
                row['failedSetup']=True
                return rc,log
            for folder in ('base','checks'):
                check_tree(box/folder)
                require(digest(box/folder)==locked[folder], '准备步骤修改了基线或验收文件')
            require(all(p.is_file() and not p.is_symlink() and adapters.fingerprint(p)==v
                        for p,v in originals.items()),'准备步骤修改了源码，请在独立输出目录构建')
            remaining=row.get('timeout',60)-(time.monotonic()-start)
            if remaining<=0:
                return 124,log
            rc,out=launch(dict(row,timeout=remaining),engine,box,info)
            return rc,out
        return launch(row,engine,box,info)

def launch(row,engine,box,info):
    cmd,env=command(engine,box,row['argv'])
    if info:
        env.update(info['env'])
        if info['stack'].startswith('java') and engine[0]=='macos':
            env['JAVA_TOOL_OPTIONS']='-XX:-UsePerfData -Djava.awt.headless=true -Xbootclasspath/a:'+str(box/'work/out')

    with tempfile.TemporaryFile() as log:
        proc=subprocess.Popen(cmd,cwd=box/'work',env=env,stdin=subprocess.DEVNULL,
                              stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            rc=proc.wait(timeout=row.get('timeout',60))
        except subprocess.TimeoutExpired:
            rc=124
        finally:
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        log.seek(max(0,log.tell()-65536))
        return rc,log.read().decode(errors='replace')

def doctor():
    engine = backend()
    git = shutil.which('git')
    require(git, '请安装 Git 并加入 PATH')
    # Probe a disposable file outside the box, never project code.
    with tempfile.NamedTemporaryFile(dir='/private/tmp' if engine[0]=='macos' else None) as outside:
        probe = """import os, pathlib, sys
p = pathlib.Path(sys.argv[1])
try:
    p.read_bytes()
except (PermissionError, FileNotFoundError):
    pass
else:
    sys.exit("沙盒能读取外部探针文件")
assert pathlib.Path.cwd().name == "work"
assert all(pathlib.Path(os.environ[k]).is_dir() for k in ("BASE","CHECKS"))
pathlib.Path("scratch").write_text("ok")
print("delivery-probe-ok")
"""
        rc, out = execute(dict(argv=['python3','-c',probe,outside.name],timeout=10),engine,True)
        require(rc==0 and 'delivery-probe-ok' in out,'沙盒探测失败 '+str(rc)+' '+out[-1000:])
    return engine

def patch(dest):
    result=subprocess.run([shutil.which('git'),'diff','--no-index','--binary','--no-ext-diff','--','base','work'],
        cwd=run,stdout=subprocess.PIPE,env={'PATH':'/usr/bin:/bin','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null'})
    require(result.returncode in (0,1),'无法生成补丁')
    dest.write_bytes(result.stdout)

def report(s,kind):
    lines=['# '+('人工交接' if kind=='handoff' else '本地验证报告'),'', '方案版本 '+s['approval'],'']
    for it in s['history']:
        d=it['dir']
        lines.extend([f"## {d} · {it['case']} · 退出码 {it['rc']} · {it.get('category','')}",it['change'],
            f"[累计改动](../attempts/{d}/changes.patch) · [本轮日志](../attempts/{d}/output.log)",''])
    if kind=='handoff':
        d=s['history'][-1]['dir'] if s['history'] else None
        lines.extend(['## 最近一次验证', '','~~~',(run/'attempts'/d/'output.log').read_text()[-3000:] if d else '尚未执行','~~~',
                      '请结合用例预期说明差异、数据快照、已排除的原因和需要人工决定的事项。'])
    else:
        lines.extend(['最终候选版本 '+s['candidate'],'','[交付补丁](../changes.patch)'])
    (run/'reports'/f'{kind}.md').write_text('\n'.join(lines)+'\n')

def step(s,change):
    require(s['phase'] in ('READY','FIX'),'请先审批或处理暂停状态')
    require(s['approval']==digest(run/'plan'),'方案已变更，请重新评审')
    require(s['base']==digest(run/'base'),'基线有变动，请重新建任务')
    for tree in ('base','plan','work'):
        check_tree(run/tree)
    rows=cases()
    engine=doctor()
    candidate=digest(run/'work')
    for row in rows:
        if time.time() >= s['deadline']:
            s['phase']='PAUSED'
            save(state,s)
            if s['history']:
                report(s,'handoff')
            raise ValueError('已达到任务时间预算')
        cid=row['id']
        d=f"{len(s['history'])+len(s.get('interrupted',[]))+1:04}-{cid}"
        dest=run/'attempts'/d
        dest.mkdir()
        s.update(phase='RUNNING',active=d)
        save(state,s)
        patch(dest/'changes.patch')
        rc,out=execute({**row,'timeout':min(row.get('timeout',60),max(1,int(s['deadline']-time.time())))},engine)
        require(candidate==digest(run/'work') and s['approval']==digest(run/'plan') and s['base']==digest(run/'base'),'验证期间内容变动，结果无效')
        (dest/'output.log').write_text(out)
        s['history'].append(dict(dir=d,case=cid,backend=engine[0],rc=rc,change=change,candidate=candidate))
        s.pop('active')
        s['failures'][cid]=s['failures'].get(cid,0)+1 if rc else 0
        print(cid,rc,out[-1000:])
        if rc:
            s['phase']='PAUSED' if s['failures'][cid]>=3 else 'FIX'
            save(state,s)
            if s['phase']=='PAUSED':
                report(s,'handoff')
            return 3 if s['phase']=='PAUSED' else 1
        save(state,s)
    s.update(phase='PASSED',candidate=candidate)
    check_tree(run/'work')
    patch(run/'changes.patch')
    report(s,'delivery')
    save(state,s)
    return 0

def main(a):
    if a.action=='init':
        init(a)
        return
    with (run/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        s=read(state)
        modern=s.get('version')==2
        rev=flow.revision(sys.modules[__name__],s) if modern else digest(run/'plan')
        if a.action=='deliver':
            return targets.publish(sys.modules[__name__],s,a.message)
        if a.action=='preflight':
            print(json.dumps(flow.preflight(sys.modules[__name__],s.get('stack','generic'),s.get('policy',{}).get('tools',[]))[2],ensure_ascii=False))
            return
        if a.action=='search':
            return knowledge(s,a.words)
        if a.action=='status':
            print(json.dumps({**s,'history':s['history'][-3:],'revision':rev,'work':digest(run/'work')},ensure_ascii=False,indent=2))
            return
        if a.action=='approve':
            require(s['phase']=='PLANNING' or (s['phase'] in ('FIX','READY') and rev!=s.get('approval')),'当前不可审批')
            require(a.revision==rev,'版本不匹配')
            cases()
            if modern:
                require(read(run/'plan/policy.json')==dict(s['policy'],stack=s['stack']),'策略在初始化时固定，请重建任务')
                for x in cases():
                    require(x.get('name') and 'expected' in x and 'input' in x,'请填写用例 name、input、expected')
                    require(x['id'] not in ('preflight','setup'),'保留的用例名')
                    if 'expectLine' in x:
                        require(isinstance(x['expectLine'],str) and x['expectLine'].strip(),'expectLine 必须非空')
            for name in ('implementation','verification'):
                doc=(run/'plan'/f'{name}.md').read_text()
                require(doc.strip() and '待填写' not in doc,'请完成两份方案')
            check_tree(run/'plan')
            s.update(phase='READY',approval=rev,deadline=time.time()+5400)
            s.setdefault('approvals',[]).append(rev)
            if modern:
                policy.reset(s)
        elif a.action=='resume':
            require(s['phase'] in ('PAUSED','RUNNING','BLOCKED'),'当前未暂停')
            require(a.decision.strip(),'缺少人工决定')
            s.setdefault('decisions',[]).append(a.decision)
            s.update(phase='READY',deadline=time.time()+5400)
            if modern:
                policy.reset(s)
            interrupted=s.pop('active',None)
            if interrupted:
                s.setdefault('interrupted',[]).append(interrupted)
        else:
            if modern:
                return flow.verify(sys.modules[__name__],s,a.change)
            return step(s,a.change)
        save(state,s)
        print(s['phase'])

if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',type=Path)
    subs=parser.add_subparsers(dest='action',required=True)
    kb_cmd=subs.add_parser('kb').add_subparsers(dest='kb_action',required=True)
    kb_cmd.add_parser('show')
    kb_cmd.add_parser('set').add_argument('paths',nargs='+')
    kb_cmd.add_parser('reset')
    subs.add_parser('doctor')
    cmd=subs.add_parser('init')
    cmd.add_argument('--source',type=Path,required=True)
    cmd.add_argument('--kb',action='append',help='本次任务临时指定目录，不改变默认配置')
    cmd.add_argument('--requirement',required=True)
    cmd.add_argument('--tool',action='append',default=[])
    cmd.add_argument('--mode',choices=['strict','standard','auto'],default='standard')
    cmd.add_argument('--authorization')
    cmd.add_argument('--stack',choices=adapters.STACKS,default='auto')
    cmd.add_argument('--limit',action='append',default=[])
    cmd.add_argument('--output',choices=['patch','source','branch'])
    cmd.add_argument('--branch')
    subs.add_parser('targets').add_argument('--source',type=Path,required=True)
    subs.add_parser('deliver').add_argument('--message',required=True)
    subs.add_parser('preflight')
    subs.add_parser('search').add_argument('words',nargs='+')
    subs.add_parser('status')
    subs.add_parser('approve').add_argument('revision')
    subs.add_parser('resume').add_argument('--decision',required=True)
    subs.add_parser('verify').add_argument('--change',required=True)
    a=parser.parse_args()
    try:
        if a.action=='kb':
            if a.kb_action=='set':
                knowledge_config.configure(a.paths)
            elif a.kb_action=='reset':
                knowledge_config.location().unlink(missing_ok=True)
            print(json.dumps(knowledge_config.show(),ensure_ascii=False,indent=2))
            sys.exit(0)
        if a.action=='targets':
            print(json.dumps(targets.choices(a.source),ensure_ascii=False,indent=2))
            sys.exit(0)
        if a.action=='doctor':
            print('沙盒探测通过', *doctor())
            sys.exit(0)
        if not a.run:
            parser.error('缺少 --run')
        run=a.run.resolve()
        state=run/'state.json'
        sys.exit(main(a))
    except (ValueError,KeyError,TypeError,OSError) as e:
        sys.exit('停止执行：'+str(e))
