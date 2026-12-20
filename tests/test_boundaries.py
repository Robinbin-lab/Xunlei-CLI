import tempfile
import unittest
from pathlib import Path

from thunderctl import storage, torrent


def sample(name=b'x', extra=b''):
    info = b'd6:lengthi1e4:name%d:%s12:piece lengthi1e6:pieces20:' % (len(name), name)
    return b'd4:info' + info + b'a' * 20 + extra + b'ee'


class Boundaries(unittest.TestCase):
    def test_torrent(self):
        self.assertEqual(torrent.inspect(sample())['total_size'], 1)
        for bad in [sample(b'..'), sample(b'a/b'), sample(b'\xff'), sample(b'a:b'),
                    sample(extra=b'4:attr1:l'), sample(extra=b'10:name.utf-81:y'),
                    sample(extra=b'4:name1:y'), sample()[:-1], b'd' * 100, b'0' * 1048577]:
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                torrent.inspect(bad)

    def test_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            volume = dict(uuid='vol', mount_path=str(root), read_only=False)
            probe = lambda _: volume
            roots = [storage.pin_root(root, probe)]
            dest = root / 'example'
            storage.validate(dest, roots, 1, probe=probe)
            self.assertFalse(dest.exists())
            storage.validate(dest, roots, 1, probe=probe, create=True)
            self.assertEqual(list(dest.iterdir()), [])
            (dest / 'occupied').touch()
            (root / 'alias').symlink_to(dest)
            for path in [root, root.parent, root / '..' / 'bad', root / 'alias' / 'child', dest]:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    storage.validate(path, roots, 1, probe=probe)
            volume['uuid'] = 'swapped'
            with self.assertRaises(ValueError):
                storage.validate(root / 'new', roots, 1, probe=probe, create=True)
            self.assertFalse((root / 'new').exists())
