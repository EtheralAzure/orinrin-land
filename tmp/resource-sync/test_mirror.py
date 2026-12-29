import unittest
import tempfile
import hashlib
import io
from contextlib import redirect_stdout
from unittest.mock import patch
from types import SimpleNamespace
import mirror as m


def digest(b):
    return hashlib.sha1(b'blob %d\0' % len(b)+b).hexdigest()


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=m.HOME)
        self.addCleanup(tmp.cleanup)
        self.g = m.Path(tmp.name)
        self.r = self.g/'resources'
        self.h = self.g/'state'
        self.r.mkdir()
        self.h.mkdir()
        self.data = {'图/1.png': b'a', '2.csv': b'b'}
        self.setlock()
        self.call('sync')

    def setlock(self):
        self.target = {p:digest(b) for p,b in self.data.items()}
        m.save(self.g/'resources.lock', dict(repo=m.REPO, version=1, files=len(self.data),
            bytes=sum(map(len,self.data.values())), commit=digest(str(self.target).encode())))

    def download(self, url, dest):
        dest.write_bytes(next(b for b in self.data.values() if digest(b) in url))

    def call(self, action, repair=False, prune=False):
        with patch.object(m,'tree',return_value=self.target),patch.object(m,'fetch',self.download),redirect_stdout(io.StringIO()):
            return m.sync(self.g,self.h,SimpleNamespace(action=action,repair=repair,prune=prune,refresh=False))

    def test_repair(self):
        p = self.r/'2.csv'
        p.write_bytes(b'c')
        self.assertEqual(self.call('sync'),1)
        self.assertEqual(p.read_bytes(),b'c')
        self.assertEqual(self.call('sync',True),0)
        self.assertEqual(p.read_bytes(),b'b')
        self.assertEqual((next(self.h.glob('backup-*'))/'old'/digest(b'c')).read_bytes(),b'c')
        p.unlink()
        self.assertEqual(self.call('check'),1)
        self.assertEqual(self.call('sync'),0)

    def test_move(self):
        self.data['3.csv'] = self.data.pop('2.csv')
        self.setlock()
        self.download = lambda *args:self.fail('unexpected download')
        (self.r/'extra').write_bytes(b'local')
        self.call('sync',prune=True)
        self.assertFalse((self.r/'2.csv').exists())
        self.assertTrue((self.r/'extra').exists())
        self.assertEqual((self.r/'3.csv').read_bytes(),b'b')

    def test_rollback(self):
        self.interrupt(RuntimeError)
        self.assertFalse((self.h/'pending').exists())

    def test_crash(self):
        self.interrupt(KeyboardInterrupt)

    def interrupt(self, exc):
        self.data = {'图/1.png': b'123', '2.csv':b'456'}
        self.setlock()
        orig = m.apply_one
        def fault(*a):
            orig(*a)
            if len(a)==5:
                raise exc()
        with patch.object(m,'apply_one',fault),self.assertRaises(exc):
            self.call('sync')
        if exc is KeyboardInterrupt:
            self.assertRaises(ValueError,self.call,'sync')
            self.call('recover')
        self.assertEqual((self.r/'2.csv').read_bytes(),b'b')
        self.assertEqual(m.scan(self.r),m.checked(m.read(self.h/'base.json')))
        self.assertEqual(self.call('sync'),0)

    def test_bad_download(self):
        before = m.scan(self.r)
        self.data['new'] = b'new'
        self.setlock()
        self.download = lambda url,dest:dest.write_bytes(b'bad')
        self.assertRaises(ValueError,self.call,'sync')
        self.assertEqual(before,m.scan(self.r))

    def test_paths(self):
        for paths in [['A','a'],['../bad'],['C:/x'],['.git/x'],['x','x/y'],['aux.txt'],['x\\z']]:
            self.assertRaises(ValueError,m.validate,paths)

    def test_bad_page(self):
        with patch.object(m,'fetch',return_value=([],{'x-total':'100','x-total-pages':'1','x-page':'1'})):
            self.assertRaises(ValueError,m.tree,m.lockfile(self.g))

    def test_size(self):
        self.data['new']=b'hello'
        self.setlock()
        f = self.g/'resources.lock'
        m.save(f,dict(m.read(f),bytes=1))
        self.assertRaises(ValueError,self.call,'sync')
        self.assertFalse((self.r/'new').exists())


if __name__ == '__main__':
    unittest.main()
