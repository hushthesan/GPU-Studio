import hashlib, io, pathlib, sqlite3, sys, tarfile, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'gateway'))
from voice_restore import restore

ROOT = pathlib.Path(__file__).resolve().parents[1]
class RestoreTest(unittest.TestCase):
    def test_real_snapshot(self):
        files = sorted((ROOT/'voice-data'/'configurations').glob('*.tar.gz'))
        if not files: self.skipTest('No local private snapshot')
        source = files[-1]
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp)/'data'
            restore(source, dest)
            with tarfile.open(source) as archive:
                for member in archive:
                    self.assertEqual(hashlib.sha256(archive.extractfile(member).read()).digest(),hashlib.sha256((dest/member.name).read_bytes()).digest())
            db = sqlite3.connect(next(dest.rglob('omnivoice.db')))
            try:
                self.assertEqual(db.execute('pragma integrity_check').fetchone()[0],'ok')
                self.assertIsNotNone(db.execute("select value from settings where key=?",('model_licence_accepted:k2-fsa/omnivoice',)).fetchone())
            finally: db.close()
            with self.assertRaises(ValueError): restore(source,dest)
    def test_reject_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=pathlib.Path(tmp)/'bad.tar.gz'
            with tarfile.open(src,'w:gz') as t:
                member=tarfile.TarInfo('../escape');member.size=1;t.addfile(member,io.BytesIO(b'x'))
            with self.assertRaises(ValueError):restore(src,pathlib.Path(tmp)/'data')
            self.assertFalse((pathlib.Path(tmp)/'escape').exists())
if __name__ == '__main__': unittest.main()
