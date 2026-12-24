"""Persistent per-user, per-machine knowledge roots, independent of build caches."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile


def machine_id():
    try:
        if sys.platform == 'darwin':
            info = subprocess.check_output(
                ['/usr/sbin/ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'],
                stderr=subprocess.DEVNULL, timeout=3, text=True)
            match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', info)
            if match:
                return match.group(1)
        elif sys.platform.startswith('linux'):
            ident = Path('/etc/machine-id').read_text().strip()
            if ident:
                return ident
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return platform.node()


def location():
    home = Path.home().resolve()
    identity = [sys.platform, machine_id(), os.getuid(), str(home)]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    return home / '.config' / 'delivery-loop' / key / 'config.json'


def validate(values):
    if not isinstance(values, list) or not values:
        raise ValueError('请指定本地知识库目录')
    dirs = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError('请指定有效的知识库路径')
        path = Path(value).expanduser().resolve()
        if path == Path.home().resolve() or path == Path(path.anchor):
            raise ValueError('请选择具体知识库目录，不能使用整个主目录或文件系统根目录')
        if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
            raise ValueError('知识库目录不存在或不可读：' + str(path))
        if path not in dirs:
            dirs.append(path)
    return dirs


def show():
    path = location()
    result = dict(config=str(path), status='missing', kb=[])
    if not path.exists():
        return result
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('知识库配置格式错误')
        roots = data.get('kb')
        if not isinstance(roots, list) or not all(isinstance(p,str) and Path(p).is_absolute() for p in roots):
            raise ValueError('知识库配置需要绝对路径')
        paths = list(map(str,validate(roots)))
        if paths != roots:
            raise ValueError('知识库真实路径已变化，请重新指定')
        result.update(status='ready',kb=paths)
    except (OSError, ValueError, RuntimeError) as error:
        result.update(status='invalid',reason=str(error))
    return result


def configure(values):
    roots = list(map(str,validate(values)))
    path = location()
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as f:
        json.dump(dict(version=1,kb=roots), f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(f.name,path)
    return roots


def defaults():
    info = show()
    if info['status']=='ready':
        return list(map(Path,info['kb']))
    prompt = '请指定本地知识库目录，保存后供当前用户在本机后续任务使用'
    if not sys.stdin.isatty():
        raise ValueError(info.get('reason','尚未配置知识库')+'。'+prompt+'。使用 kb set <目录>')
    print(info.get('reason','首次配置知识库'),file=sys.stderr)
    try:
        value = input(prompt+'：')
    except EOFError:
        raise ValueError('未指定知识库，未初始化任务') from None
    return list(map(Path,configure([value])))
