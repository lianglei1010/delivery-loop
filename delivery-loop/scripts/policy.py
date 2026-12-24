"""Failure budgets and task-local policy. All counters are per task."""
import hashlib
import re
import time

DEFAULTS = dict(code=3, environment=8, harness=4, unknown=3, attempts=15, minutes=90)
RULES = [
    ('SANDBOX', r'sandbox-exec:|bwrap:|Operation not permitted|沙盒探测失败'),
    ('ENVIRONMENT', r'initialization of VM|Bad pathname|NoClassDefFoundError: java/lang/Object|could not find or load main class|找不到或无法加载主类|JAVA_HOME|command not found'),
    ('DEPENDENCY', r'ModuleNotFoundError|Cannot find module|Could not resolve dependencies|package .* does not exist'),
    ('ASSERTION', r'AssertionError|assertion failed|tests? failed|expected .* got'),
    ('COMPILE', r'\.java:\d+:|SyntaxError|compilation failed|error TS\d+'),
]


def classify(rc, output, stage):
    if rc == 124:
        return 'TIMEOUT'
    if stage == 'preflight':
        return 'SANDBOX' if re.search(RULES[0][1],output,re.I) else 'ENVIRONMENT'
    for category, pattern in RULES:
        if re.search(pattern, output, re.I):
            return category
    if stage == 'setup' or '../checks/' in output or 'harness/' in output:
        return 'HARNESS'
    return 'UNKNOWN'


def reset(s):
    s['window'] = dict(rounds=0, failures={}, streaks={}, started=time.time())
    s['deadline'] = time.time()+60*s['policy']['minutes']


def failure(s, cid, stage, rc, output):
    category = classify(rc,output,stage)
    group = {'SANDBOX':'environment','ENVIRONMENT':'environment','DEPENDENCY':'environment',
             'HARNESS':'harness','ASSERTION':'code','COMPILE':'code'}.get(category,'unknown')
    detail = re.sub(r'(/private)?/tmp/tmp[^/\s]+|0x[0-9a-f]+|\b\d{6,}\b','?',output.strip()[-800:])
    key = hashlib.sha256(f'{cid}/{stage}/{category}/{detail}'.encode()).hexdigest()[:16]
    win, policy = s['window'], s['policy']
    for counters in (s['failures'],win['failures']):
        counters[group] = counters.get(group,0)+1
    prev = win['streaks'].get(cid,{})
    streak = prev.get('count',0)+1 if prev.get('key')==key else 1
    win['streaks'][cid] = dict(key=key,count=streak)
    exhausted = win['rounds']>=policy['attempts'] or time.time()>=s['deadline']
    local = (streak if group=='code' else win['failures'][group]) >= policy[group]
    auto = policy['mode']=='auto' or (policy['mode']=='standard' and group in ('environment','harness'))
    # A recovery never extends the overall time/round window.
    if exhausted or (local and not auto):
        s['phase'] = 'BLOCKED' if group=='environment' and not exhausted else 'PAUSED'
    else:
        s['phase'] = 'FIX'
        if local and auto:
            win['streaks'].pop(cid,None)
            win['failures'][group] = 0
            s.setdefault('automaticRecoveries',[]).append(dict(round=win['rounds'],group=group))
    return dict(category=category,group=group,fingerprint=key,sameFailureCount=streak,
                retryable=s['phase']=='FIX',budgetExhausted=exhausted)
