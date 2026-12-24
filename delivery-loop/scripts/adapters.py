"""Portable probes. Never take executable paths from a project or shared task."""
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

STACKS = ('auto', 'generic', 'python', 'java', 'java8', 'java17', 'node')


def detect(src, requested):
    if requested != 'auto':
        return requested
    for patterns, name in [(('pom.xml', 'build.gradle*', '*.java', 'src/**/*.java'), 'java'),
                           (('package.json', '*.js'), 'node'),
                           (('pyproject.toml', '*.py'), 'python')]:
        if any(next(src.glob(p), None) for p in patterns):
            return name
    return 'generic'


def fingerprint(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def scope(engine, stack):
    # No plaintext host name or login exported into the task.
    machine = Path('/etc/machine-id')
    # A local disk identifier disambiguates cloned host names, even with the same UID.
    host = fingerprint(machine) if machine.is_file() and os.access(machine,os.R_OK) else str(getattr(os.statvfs('/'), 'f_fsid', ''))
    values = [host, os.environ.get("USER",""), platform.node(), sys.platform, platform.release(), platform.machine(),
              str(os.getuid()), str(Path.home()), *engine, fingerprint(Path(engine[1])),
              fingerprint(Path(__file__)), stack, os.environ.get('DELIVERY_PROFILE', 'default')]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:24]


def prepare(engine, stack):
    key = scope(engine, stack)
    cache = Path.home()/'.cache/delivery-loop'/key/'probe.json'
    try:
        previous = json.loads(cache.read_text())
    except (ValueError, OSError):
        previous = {}
    if not isinstance(previous,dict):
        previous = {}
    for k in ('home','node'):
        if not isinstance(previous.get(k), str):
            previous[k]=None
    env, paths = {}, []
    system = '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/usr/sbin:/sbin'
    if stack.startswith('java'):
        home = os.environ.get('DELIVERY_JAVA_HOME') or os.environ.get('JAVA_HOME')
        options = [Path(home)] if home else []
        if not home:
            if previous.get('home') and Path(previous['home']).is_dir():
                options.append(Path(previous['home']))
            for pattern in ('/Library/Java/JavaVirtualMachines/*/Contents/Home','/usr/lib/jvm/*'):
                options.extend(sorted(Path('/').glob(pattern[1:])))
        major = stack[4:]
        for path in options:
            if not path.is_absolute() or not (path/'bin/javac').is_file():
                continue
            release = path/'release'
            if major and release.is_file() and not home:
                if 'JAVA_VERSION="' + ('1.8' if major == '8' else major) not in release.read_text():
                    continue
            path = path.resolve()
            env['JAVA_HOME'] = str(path)
            paths = [path/'bin/java',path/'bin/javac']
            for rel in ('jre/lib/rt.jar','lib/modules','lib/tools.jar'):
                if (path/rel).is_file():
                    paths.append(path/rel)
            break
        if not paths:
            raise ValueError('未找到完整 JDK，请配置本机 DELIVERY_JAVA_HOME')
    elif stack == 'node':
        node = os.environ.get('DELIVERY_NODE')
        if not node:
            cached = previous.get('node')
            node = cached if cached and Path(cached).is_file() else shutil.which('node',path=system)
        if not node or not Path(node).is_absolute():
            raise ValueError('缺少 Node，设置 DELIVERY_NODE 指向可信可执行文件')
        paths = [Path(node).resolve()]
    else:
        clt = Path('/Library/Developer/CommandLineTools/usr/bin/python3')
        paths = [clt if engine[0]=='macos' and clt.exists() else Path('/usr/bin/python3')]
        if engine[0]=='adapter':
            paths = []
    if paths and (stack.startswith('java') or stack=='node'):
        env['PATH'] = str(paths[0].parent)+':'+system
    identity = {str(p):fingerprint(p) for p in paths}
    if paths and not (os.access(paths[0],os.X_OK) and paths[0].is_file()):
        raise ValueError('工具不可执行 '+str(paths[0]))
    if stack == 'node':
        env['DELIVERY_NODE'] = str(paths[0])
    return dict(key=key, cache=cache, env=env, identity=identity, stack=stack,
                reused=bool(identity and previous.get('identity') == identity))


def probe(info):
    stack = info['stack']
    if stack.startswith('java'):
        code = """import os, subprocess
from pathlib import Path
Path('Probe.java').write_text('public class Probe { public static void main(String[] a) { System.out.println("PROBE_OK " + System.getProperty("java.specification.version")); }}')
Path('out').mkdir()
subprocess.run(['javac','-proc:none','-d','out','Probe.java'],check=True)
subprocess.run(['java','-cp',str(Path.cwd()/'out'),'Probe'],check=True)
"""
        return ['python3','-c',code], 'PROBE_OK'+{'java8':' 1.8','java17':' 17'}.get(stack,'')
    if stack == 'node':
        return [next(iter(info['identity'])), '-e', 'console.log("PROBE_OK",process.version)'], 'PROBE_OK'
    return ['python3','-c','import platform; print("PROBE_OK",platform.python_version())'], 'PROBE_OK'


def remember(info, output):
    cache = info['cache']
    cache.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    node = next(iter(info['identity'])) if info['stack']=='node' else None
    data = dict(home=info['env'].get('JAVA_HOME'), node=node, identity=info['identity'],
                stack=info['stack'], verified=time.time(), version=output)
    with tempfile.NamedTemporaryFile(dir=cache.parent,mode='w',delete=False) as tmp:
        json.dump(data,tmp)
    os.replace(tmp.name,cache)
