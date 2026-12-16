import io, pathlib, sys, tarfile, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'gateway'))
from video_restore import restore

class RestoreTest(unittest.TestCase):
    def test_restore_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp)/'snap.tar.gz'
            with tarfile.open(src,'w:gz') as t:
                for name,data in (('inputs/char.png',b'img'),('outputs/clip.mp4',b'vid'),('workflows/move.json',b'{}')):
                    member=tarfile.TarInfo(name);member.size=len(data);t.addfile(member,io.BytesIO(data))
            dest = pathlib.Path(tmp)/'data'
            restore(src, dest)
            self.assertEqual((dest/'outputs'/'clip.mp4').read_bytes(), b'vid')
            with self.assertRaises(ValueError): restore(src, dest)
    def test_reject_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=pathlib.Path(tmp)/'bad.tar.gz'
            with tarfile.open(src,'w:gz') as t:
                member=tarfile.TarInfo('../escape');member.size=1;t.addfile(member,io.BytesIO(b'x'))
            with self.assertRaises(ValueError):restore(src,pathlib.Path(tmp)/'data')
            self.assertFalse((pathlib.Path(tmp)/'escape').exists())
    def test_reject_empty_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=pathlib.Path(tmp)/'empty.tar.gz'
            with tarfile.open(src,'w:gz'):
                pass
            with self.assertRaises(ValueError):restore(src,pathlib.Path(tmp)/'data')
if __name__ == '__main__': unittest.main()
