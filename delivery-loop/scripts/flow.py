"""Version 2 workflow. The original runner continues to own v1 tasks."""
import json
import hashlib
import time
import adapters
import outputs
import policy


def revision(d,s):
    run=d.run
    rev=d.digest(run/'plan')
    if s['policy']['mode']=='strict':
        rev=hashlib.sha256((rev+d.digest(run/'harness')).encode()).hexdigest()
    return rev


def preflight(d,stack,tools=()):
    engine=d.doctor()
    info=adapters.prepare(engine,stack)
    argv,marker=adapters.probe(info)
    code,out=d.execute(dict(argv=argv,timeout=30),engine,True,info)
    matched=[line for line in out.splitlines() if line==marker or line.startswith(marker+' ')]
    d.require(code==0 and matched, '项目预检失败 '+stack+' '+out[-1800:])
    if tools:
        cmd=['python3','-c','import shutil,sys; missing=[x for x in sys.argv[1:] if not shutil.which(x)]; sys.exit("缺少工具 "+str(missing) if missing else 0)',*tools]
        rc,log=d.execute(dict(argv=cmd,timeout=10),engine,True,info)
        d.require(rc==0,'项目依赖预检失败 '+log[-1000:])
    adapters.remember(info,matched[-1])
    public=dict(stack=stack,scope=info['key'],reused=info['reused'],version=matched[-1],backend=engine[0])
    return engine,info,public


def validate(d,s):
    for folder in ('plan','work','base','harness'):
        d.check_tree(d.run/folder)
    d.require(s['approval']==revision(d,s),'方案已变更，请重新评审')
    d.require(s['base']==d.digest(d.run/'base'),'基线已变更')
    rows=d.cases()
    for row in rows:
        if 'expectLine' in row:
            d.require(isinstance(row['expectLine'],str) and row['expectLine'].strip(),'expectLine 必须非空')
        d.require(row['id'] not in ('preflight','setup'),'保留的用例名')
    return rows


def verify(d,s,change):
    run=d.run
    d.require(s['phase'] in ('READY','FIX'),'请先审批或处理暂停状态')
    rows=validate(d,s)
    win=s['window']
    if time.time()>=s['deadline'] or win['rounds']>=s['policy']['attempts']:
        s['phase']='PAUSED'
        d.save(d.state,s)
        d.report(s,'handoff')
        return 3
    win['rounds']+=1
    s['roundStart']=len(s['history'])
    candidate=d.digest(run/'work')
    harness=d.digest(run/'harness')
    env=None
    for row in [None]+rows:
        cid=row['id'] if row else 'preflight'
        stage='case' if row else 'preflight'
        folder=f"{len(s['history'])+len(s.get('interrupted',[]))+1:04}-{cid}"
        dest=run/'attempts'/folder
        dest.mkdir()
        s.update(phase='RUNNING',active=folder)
        d.save(d.state,s)
        d.patch(dest/'changes.patch')
        if not row:
            d.copy(run/'harness',dest/'harness')
        actual=''
        try:
            if row is None:
                engine,env,public=preflight(d,s['stack'],s['policy'].get('tools',[]))
                s['environment']=public
                out=json.dumps(public,ensure_ascii=False)
                rc=0
            else:
                remaining=int(s['deadline']-time.time())
                if remaining<=0:
                    rc,out=124,'任务时间预算耗尽'
                else:
                    request=dict(row,timeout=min(remaining,row.get('timeout',60)))
                    rc,out=d.execute(request,engine,False,env,dest)
                    if request.get('failedSetup'):
                        stage='setup'
                if rc==0 and 'expectLine' in row and row['expectLine'] not in out.splitlines():
                    rc=1
                    out+='\nAssertionError: missing approved output '+repr(row['expectLine'])
                if rc==0 and 'expectLine' in row:
                    actual=row['expectLine']
        except (OSError,ValueError) as exc:
            rc,out=1,str(exc)
            if row:
                stage='setup'
            else:
                s.pop('environment',None)
        if time.time()>=s['deadline']:
            rc,out=124,out+'\n任务时间预算耗尽'
        (dest/'output.log').write_text(out)
        validate(d,s)
        d.require(candidate==d.digest(run/'work') and harness==d.digest(run/'harness'),'运行期间副本或执行脚本已变更')
        item=dict(dir=folder,case=cid,stage=stage,rc=rc,change=change,candidate=candidate,
                  harness=harness,actual=actual,backend=engine[0] if env else None)
        s['history'].append(item)
        s.pop('active')
        print(cid,rc,out[-1000:])
        if rc:
            item.update(policy.failure(s,cid,stage,rc,out))
            print(item['category'],s['phase'])
            outputs.render(run,s,rows)
            d.save(d.state,s)
            if s['phase']!='FIX':
                d.report(s,'handoff')
                return 3
            return 1
        win['streaks'].pop(cid,None)
        d.save(d.state,s)
    s.update(phase='PASSED',candidate=candidate)
    results=outputs.render(run,s,rows)
    d.require(all(x['status']=='PASS' for x in results),'缺少验收证据')
    d.patch(run/'changes.patch')
    d.report(s,'delivery')
    outputs.bundle(run,s,d.copy)
    validate(d,s)
    d.require(candidate==d.digest(run/'work') and harness==d.digest(run/'harness'),'交付时副本或准备脚本已变更')
    if s['policy']['output']=='source':
        d.require(candidate==d.digest(run/'delivery/source'),'交付源码摘要不一致')
    s['delivery']=str(run/'delivery')
    d.save(d.state,s)
    return 0
