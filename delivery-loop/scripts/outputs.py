"""Render human and machine readable evidence from executed cases only."""
import json
import shutil
from pathlib import Path
import tempfile


def cell(value):
    return str(value).replace('|','\\|').replace('\n',' ')


def render(run, state, rows):
    window = state['history'][state['roundStart']:]
    current = {x['case']:x for x in window if x['stage']=='case'}
    results = []
    lines = ['# 验收记录', '', '按实际执行的用例统计。组内断言不单独计数。','',
             '| ID | 场景 | 输入 | 预期 | 实际 | 结果 | 证据 |',
             '|---|---|---|---|---|---|---|']
    for row in rows:
        event = current.get(row['id'])
        entry = {k:row.get(k,'') for k in ('id','name','input','expected','source','requirement')}
        entry.update(status='NOT_RUN',actual='',log='')
        if event:
            log = 'attempts/'+event['dir']+'/output.log'
            entry.update(status='PASS' if event['rc']==0 else 'FAIL',log=log,
                         actual=event.get('actual') or 'exit '+str(event['rc']))
        results.append(entry)
        cells = [cell(entry[k]) for k in ('id','name','input','expected','actual','status')]
        link = '[日志](../'+entry['log']+')' if event else ''
        lines.append('| '+' | '.join(cells+[link])+' |')
    (run/'reports/tests.md').write_text('\n'.join(lines)+'\n')
    (run/'reports/tests.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
    return results


def bundle(run, state, copy):
    with tempfile.TemporaryDirectory(dir=run) as scratch:
        dest=Path(scratch)/'delivery'
        dest.mkdir()
        write_bundle(run,state,copy,dest)
        dest.rename(run/'delivery')


def write_bundle(run,state,copy,dest):
    for f in ('changes.patch','plan/implementation.md','plan/verification.md',
              'plan/requirement.md','plan/cases.json','reports/tests.json'):
        shutil.copyfile(run/f,dest/Path(f).name)
    if state['policy']['output']=='source':
        copy(run/'work',dest/'source')
    results=json.loads((dest/'tests.json').read_text())
    for entry in results:
        entry['log']=entry['log'].replace('attempts/','evidence/',1)
    (dest/'tests.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
    for event in state['history'][state['roundStart']:]:
        folder = dest/'evidence'/event['dir']
        folder.mkdir(parents=True)
        for log in (run/'attempts'/event['dir']).glob('*.log'):
            shutil.copyfile(log,folder/log.name)
    (dest/'tests.md').write_text((run/'reports/tests.md').read_text().replace('../attempts/','evidence/'))
    paths = [x for x in (run/'changes.patch').read_text(errors='replace').splitlines() if x.startswith('diff --git ')]
    (dest/'changes.md').write_text('# 文件变动\n\n'+'\n'.join('- '+p[11:] for p in paths)+'\n')
    text = ['# 交付说明','','[实施方案](implementation.md) · [验证方案](verification.md) · [测试结果](tests.md) · [文件变动](changes.md)',
            '', '验收候选 '+state['candidate'], '','[代码补丁](changes.patch)']
    if (dest/'source').exists():
        text.extend(['','[完整候选副本](source/)（按复制规则排除本地配置与缓存）'])
    if state['policy']['output']=='branch':
        text.extend(['','目标本地分支 '+state['policy']['branch']+'，基线 '+state['policy']['baseCommit']+'。验收与分支交付分步记录。'])
    else:
        text.extend(['','先在原项目根目录执行 git apply --check -p2 加补丁绝对路径。确认授权后才执行 git apply -p2。未自动回写。'])
    (dest/'00-交付说明.md').write_text('\n'.join(text)+'\n')
