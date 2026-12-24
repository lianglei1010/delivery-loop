"""Choose a local delivery target and publish only a verified candidate."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def git(src, *args, optional=False, data=None):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1')
    result = subprocess.run(['git','-C',str(src),*args], input=data, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        if optional:
            return None
        raise ValueError(result.stderr.decode(errors='replace').strip() or 'Git 操作失败')
    return result.stdout.decode().rstrip('\n')


def choices(src):
    src=src.resolve()
    options={'outputs':['patch','source'],'root':None,'current':None,'branches':[]}
    if not shutil.which('git'):
        return options
    root=git(src,'rev-parse','--show-toplevel',optional=True)
    if not root:
        return options
    options['root']=root
    options['current']=git(src,'symbolic-ref','-q','--short','HEAD',optional=True)
    options['branches']=git(src,'for-each-ref','--format=%(refname:strip=2)','refs/heads/').splitlines()
    if options['branches'] and Path(root).resolve()==src:
        options['outputs'].append('branch')
    return options


def target(src, name):
    info=choices(src)
    if not name or 'branch' not in info['outputs'] or name not in info['branches']:
        raise ValueError('请从 Git 项目根目录选择已有本地分支。可选分支 '+json.dumps(info['branches'],ensure_ascii=False))
    git(src,'check-ref-format','--branch',name)
    return dict(branch=name,baseCommit=git(src,'rev-parse','--verify','refs/heads/'+name+'^{commit}'))


def snapshot(src, commit, dest, skip):
    """Read committed blobs, never the current branch's uncommitted files."""
    dest.mkdir()
    entries=git(src,'ls-tree','-rz','--full-tree',commit).split('\0')
    with tempfile.TemporaryFile() as requests, tempfile.TemporaryFile() as blobs:
        selected=[]
        for entry in filter(None,entries):
            meta,path=entry.split('\t',1)
            mode,kind,oid=meta.split()
            rel=Path(path)
            if rel.is_absolute() or '..' in rel.parts or '.git' in rel.parts:
                raise ValueError('Git 路径无效')
            if kind!='blob' or mode not in ('100644','100755') or any(x in skip for x in rel.parts):
                continue
            if rel.name.startswith('.env') or rel.name.endswith(('.key','.pem','.p12','.pyc')) or rel.name in ('.netrc','.npmrc','credentials.json','.DS_Store'):
                continue
            selected.append((dest/rel,mode,oid))
            requests.write((oid+'\n').encode())
        requests.seek(0)
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0')
        proc=subprocess.run(['git','-C',str(src),'cat-file','--batch'],env=env,
                            stdin=requests,stdout=blobs)
        if proc.returncode:
            raise ValueError('读取目标分支失败')
        blobs.seek(0)
        for file,mode,oid in selected:
            header=blobs.readline().decode().split()
            if len(header)!=3 or header[:2]!=[oid,'blob']:
                raise ValueError('Git 对象缺失 '+oid)
            data=blobs.read(int(header[2]))
            if len(data)!=int(header[2]) or blobs.read(1)!=b'\n':
                raise ValueError('Git 对象不完整')
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(data)
            file.chmod(0o755 if mode=='100755' else 0o644)


def guard(src, name, base):
    if target(src,name)['baseCommit']!=base:
        raise ValueError('目标分支已移动，保留补丁，请按新基线重新验收')
    ref='refs/heads/'+name
    active=git(src,'symbolic-ref','-q','HEAD',optional=True)==ref
    locations=git(src,'worktree','list','--porcelain','-z').split('\0')
    if 'branch '+ref in locations and not active:
        raise ValueError('目标分支在另一工作树中使用，请从对应工作树交付')
    if active:
        if git(src,'status','--porcelain','--untracked-files=normal'):
            raise ValueError('目标工作区有未提交修改，未覆盖任何文件')
        for marker in ('MERGE_HEAD','REVERT_HEAD','CHERRY_PICK_HEAD','rebase-apply','rebase-merge','sequencer','BISECT_START'):
            if (src/git(src,'rev-parse','--git-path',marker)).exists():
                raise ValueError('目标工作区存在未完成的 Git 操作')
    return active


def publish(d,s,message):
    run=d.run
    if s.get('phase')!='PASSED' or s['policy']['output']!='branch':
        raise ValueError('仅通过验收的分支任务可以提交')
    d.flow.validate(d,s)
    src=Path(s['source'])
    name,base=s['policy']['branch'],s['policy']['baseCommit']
    if not message.strip() or s['candidate']!=d.digest(run/'work'):
        raise ValueError('需要提交说明且验收副本不可变更')
    active=guard(src,name,base)
    with tempfile.TemporaryDirectory(dir=run) as folder:
        tmp=Path(folder)
        patch=tmp/'candidate.patch'
        d.patch(patch)
        data=patch.read_bytes()
        if not data or data!=(run/'changes.patch').read_bytes() or data!=(run/'delivery/changes.patch').read_bytes():
            raise ValueError('补丁为空或与验收版本不一致')
        tree=tmp/'checkout'
        git(src,'worktree','add','--detach',str(tree),base)
        try:
            git(tree,'apply','--index','--check','-p2','-',data=data)
            git(tree,'apply','--index','-p2','-',data=data)
            staged=git(tree,'write-tree')
            snapshot(src,staged,tmp/'staged',d.SKIP)
            # Git preserves executable bits, not private creation modes.
            def manifest(root):
                return {str(p.relative_to(root)):(d.adapters.fingerprint(p),bool(p.stat().st_mode & 0o111))
                        for p in d.files(root)}
            if manifest(tmp/'staged')!=manifest(run/'work'):
                raise ValueError('暂存内容与验收副本不一致')
            git(tree,'commit','-m',message)
            commit=git(tree,'rev-parse','HEAD')
            if git(tree,'rev-parse','HEAD^{tree}')!=staged or git(tree,'rev-parse','HEAD^')!=base:
                raise ValueError('提交内容或父版本发生变化，停止交付')
            if guard(src,name,base)!=active:
                raise ValueError('目标检出状态已变更')
            if active:
                git(src,'merge','--ff-only','--no-overwrite-ignore',commit)
            else:
                git(src,'update-ref','-m','delivery-loop: '+message.splitlines()[0],
                    'refs/heads/'+name,commit,base)
        finally:
            git(src,'worktree','remove','--force',str(tree))
    s.update(phase='DELIVERED',commit=commit)
    d.save(d.state,s)
    with (run/'delivery/00-交付说明.md').open('a') as out:
        out.write(f'\n已交付本地分支 {name}，提交 {commit}，未推送。\n')
    print(name,commit)
