"""Incremental mirror for the version pinned by eratw/resources.lock. Python 3.11+."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

HOME = Path(__file__).resolve().parent
GAME = Path('F:/eratw')
API = 'https://gitgud.io/api/v4/projects/dominare%2Feratw-resources/repository/'
REPO = 'https://gitgud.io/dominare/eratw-resources.git'
SKIP = {'.gitattributes', '.gitignore', 'README.md', '资源包说明.md'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def oid(s):
    require(isinstance(s, str) and re.fullmatch('[0-9a-f]{40}', s), '无效对象 ID')
    return s


def safe(p):
    require(isinstance(p, str) and len(p) < 4096, '无效路径')
    for part in p.split('/'):
        require(part and part[-1] not in ' .' and part.casefold() != '.git'
                and not PureWindowsPath(part).is_reserved()
                and not re.search(r'[\x00-\x1f<>:"\\|?*]', part), f'不安全路径 {p!r}')
    return p


def ignored(p):
    return p in SKIP or p.lower().endswith(('.bak', '.tmp'))


def validate(paths):
    seen = {}
    files = set()
    for p in paths:
        parts = safe(p).split('/')
        for i in range(1, len(parts)+1):
            name = '/'.join(parts[:i])
            key = name.casefold()
            require(seen.setdefault(key, name) == name, '路径大小写冲突 ' + name)
            if i < len(parts):
                require(name not in files, '文件与目录冲突 ' + name)
        files.add(p)
    require(not any(p.rpartition('/')[0] in files for p in seen.values()), '文件与目录冲突')


def regular(p):
    s = p.lstat()
    require(not (getattr(s, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            and (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)), f'不支持链接或特殊文件 {p}')


def blob(p):
    regular(p)
    n = p.stat().st_size
    h = hashlib.sha1(f'blob {n}\0'.encode())
    with p.open('rb') as f:
        hashlib.file_digest(f, lambda: h)
    return h.hexdigest()


def scan(root):
    regular(root)
    result = {}
    def fail(e):
        raise e
    for folder, dirs, names in os.walk(root, onerror=fail):
        if '.git' in dirs:
            dirs.remove('.git')
        for d in dirs:
            regular(Path(folder)/d)
        for name in names:
            f = Path(folder)/name
            p = f.relative_to(root).as_posix()
            if not ignored(p):
                result[safe(p)] = blob(f)
    validate(result)
    return result


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def save(p, data):
    with tempfile.NamedTemporaryFile('w', dir=p.parent, delete=False, encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, p)


def lockfile(game):
    a = read(game/'resources.lock')
    require(a['repo'] == REPO and a['version'] == 1 and a['files'] > 0 and a['bytes'] > 0,
            '锁文件来源、版本或数量异常')
    oid(a['commit'])
    return a


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError('拒绝远程重定向')


def fetch(endpoint, dest=None):
    opener = urllib.request.build_opener(Direct())
    for attempt in range(5):
        try:
            with opener.open(API + endpoint, timeout=45) as r:
                require(r.status == 200, '响应状态异常')
                if dest is None:
                    return json.load(r), r.headers
                with dest.open('wb') as f:
                    shutil.copyfileobj(r, f)
                return
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError) as e:
            code = getattr(e, 'code', 0)
            if attempt == 4 or (code and code not in (408, 429, 500, 502, 503, 504)):
                raise
            delay = (e.headers.get('Retry-After') if code else '') or ''
            wait = int(delay) if delay.isdigit() else (60 if code == 429 else 2**attempt)
            require(wait <= 300, '请求受限，请稍后重试')
            print(f'网络重试，等待 {wait} 秒', flush=True)
            time.sleep(wait)


def tree(lock):
    ref = oid(lock['commit'])
    rows = {}
    page = 1
    total = None
    while True:
        data, h = fetch(f'tree?ref={ref}&recursive=true&per_page=100&page={page}')
        if total is None:
            total = int(h['x-total'])
        last = (total + 99)//100
        require(int(h['x-total']) == total and int(h['x-total-pages']) == last
                and int(h['x-page']) == page and len(data) == min(100, total-100*(page-1))
                and (h.get('x-next-page') or '') == (str(page+1) if page < last else ''),
                '远程分页不完整')
        for x in data:
            p = safe(x['path'])
            require(p not in rows, '远程重复路径 ' + p)
            if x['type'] == 'tree':
                rows[p] = None
            else:
                require(x['type'] == 'blob' and x['mode'] in ('100644', '100755'), '不支持的类型 '+p)
                rows[p] = oid(x['id'])
        if page == last:
            break
        page += 1
    result = {p: v for p, v in rows.items() if v and not ignored(p)}
    validate(result)
    require(len(result) == lock['files'], '清单与锁定数量不符')
    return result


def manifest(lock, files):
    record = {'commit': oid(lock['commit']), 'bytes': lock['bytes'], 'files': files}
    record['checksum'] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return record


def checked(record):
    files = record['files']
    validate(files)
    for p, v in files.items():
        require(not ignored(p), '清单包含排除项')
        oid(v)
    require(record == manifest(record, files), '清单校验失败')
    return files

def plan(old, local, target, repair=False, prune=False):
    validate(set(old) | set(local) | set(target))
    changes, conflicts, extra = {}, [], []
    for p in sorted(set(local) | set(target)):
        prev, cur, new = old.get(p), local.get(p), target.get(p)
        if cur == new:
            continue
        if not new and (not prune or not prev or cur != prev):
            extra.append(p)
        elif cur and cur != prev and not repair:
            conflicts.append(p)
        else:
            changes[p] = [cur, new]
    return changes, conflicts, extra


def locate(root, p):
    f = root/safe(p)
    require(not ignored(p), '禁止写入排除项')
    regular(root)
    for ancestor in reversed(f.relative_to(root).parents):
        folder = root/ancestor
        if folder.exists():
            regular(folder)
            require(folder.is_dir(), '非目录 '+str(folder))
    return f


def replace(src, dst, expected):
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, suffix='.tmp', delete=False) as t:
        temp = Path(t.name)
    try:
        shutil.copyfile(src, temp)
        require(blob(temp) == expected, '复制校验失败 '+str(dst))
        os.replace(temp, dst)
    finally:
        temp.unlink(missing_ok=True)


def apply_one(root, tx, p, before, after, undo=False):
    f = locate(root, p)
    cur = blob(f) if f.exists() else None
    if undo and cur == before:
        return
    if undo:
        before, after = after, before
    require(cur == before, '文件已被外部修改 '+p)
    if after:
        replace(tx/('old' if undo else 'new')/oid(after), f, after)
    else:
        f.unlink()


def clear(tx, keep):
    if keep:
        dst = tx.parent/('backup-'+uuid.uuid4().hex)
        tx.rename(dst)
        print('已保留被覆盖的本地文件和路径记录', dst)
    else:
        done = tx.parent/('finished-'+uuid.uuid4().hex)
        tx.rename(done)
        shutil.rmtree(done)


def rollback(root, home):
    tx = home/'pending'
    record = read(tx/'journal.json')
    require(record['root'] == str(root.resolve()), '恢复目标不匹配')
    for p, (before, after) in reversed(list(record['changes'].items())):
        apply_one(root, tx, p, before, after, True)
    if record['base'] is None:
        (home/'base.json').unlink(missing_ok=True)
    else:
        save(home/'base.json', record['base'])
    clear(tx, False)
    print('已回退到更新前状态')


def sync(game, home, args):
    root = game/'resources'
    tx = home/'pending'
    base = home/'base.json'
    if args.action == 'recover':
        require(tx.exists(), '没有待恢复事务')
        rollback(root, home)
        return 0
    require(not tx.exists(), '上次更新未结束，请先运行 recover')
    lock = lockfile(game)
    prior = read(base) if base.exists() else None
    old = checked(prior) if prior else {}
    if prior and prior['commit'] == lock['commit'] and not args.refresh:
        target = old
    else:
        target = tree(lock)
    require(len(target) == lock['files'], '数量错误')
    if prior and prior['commit'] == lock['commit']:
        require(old == target and prior['bytes'] == lock['bytes'], '同一提交的清单不一致')
    local = scan(root)
    delta, conflicts, extras = plan(old, local, target, args.repair, args.prune)
    print(f"{lock['commit'][:10]} 目标 {len(target)}，写入 {sum(bool(v) for _,v in delta.values())}，"
          f"移除 {sum(not v for _,v in delta.values())}，冲突 {len(conflicts)}，保留额外文件 {len(extras)}")
    for p, (before, after) in delta.items():
        print('删除' if not after else '替换' if before else '新增', p)
    for p in conflicts:
        print('冲突', p)
    for p in extras:
        print('保留', p)
    if conflicts or (args.action == 'check' and delta):
        return 1
    def verify(files):
        require(all(files.get(p) == v for p,v in target.items()), '最终文件内容不一致')
        require(sum((root/p).stat().st_size for p in target) == lock['bytes'], '目标字节数异常')
        require(lockfile(game) == lock, '本体锁定版本已变化')
    if not delta:
        verify(local)
        if args.action == 'sync':
            save(base, manifest(lock, target))
        print('锁定资源全部一致')
        return 0
    require(not (root/'.git').exists(), '资源仍由 Git 管理，拒绝直接修改')
    stage = home/'staging'
    stage.mkdir(exist_ok=True)
    regular(stage)
    for folder in ('new','old'):
        (stage/folder).mkdir(exist_ok=True)
        regular(stage/folder)
    sources = {v:root/p for p,v in local.items()}
    for p, (before, after) in delta.items():
        if after:
            dest = stage/'new'/after
            if not dest.exists() or blob(dest) != after:
                if after in sources:
                    replace(sources[after], dest, after)
                else:
                    print('下载', p, flush=True)
                    fetch('blobs/'+oid(after)+'/raw', dest)
                    require(blob(dest) == after, '下载校验失败 '+p)
        if before:
            replace(root/p, stage/'old'/before, before)
    size = sum(((stage/'new'/v) if p in delta else (root/p)).stat().st_size for p,v in target.items())
    require(size == lock['bytes'] and lockfile(game) == lock, '应用前锁文件或总大小校验失败')
    require(scan(root) == local, '准备期间本地内容发生变化')
    save(stage/'journal.json', {'changes':delta, 'base':prior, 'root':str(root.resolve())})
    stage.rename(tx)
    try:
        for p, (before, after) in delta.items():
            apply_one(root, tx, p, before, after)
        verify(scan(root))
        save(base, manifest(lock, target))
    except Exception:
        rollback(root, home)
        raise
    clear(tx, any(a and a != old.get(p) for p,(a,b) in delta.items()))
    print('更新校验完成')
    return 0


def main():
    import msvcrt
    parser = argparse.ArgumentParser(description='按 resources.lock 校验或更新资源')
    parser.add_argument('action', choices=['check','sync','recover'], nargs='?', default='check')
    parser.add_argument('--refresh', action='store_true', help='重新获取远程清单')
    parser.add_argument('--repair', action='store_true', help='备份并覆盖目标路径上的本地修改')
    parser.add_argument('--prune', action='store_true', help='移除已下架且本地未改动的旧资源')
    args = parser.parse_args()
    home = HOME/'state'
    home.mkdir(exist_ok=True)
    regular(home)
    with (home/'running.lock').open('a+b') as f:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return sync(GAME, home, args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print('停止更新', e, file=sys.stderr)
        sys.exit(2)
