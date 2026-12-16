import json, tempfile, unittest
from pathlib import Path
import store

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.data = Path(self.tmp.name); store.ensure(self.data)
    def tearDown(self): self.tmp.cleanup()
    def test_export_versions(self):
        a = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!'); a.write_bytes(b'x')
        b = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!'); b.write_bytes(b'x')
        c = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!')
        self.assertEqual([a.name, b.name, c.name],
                         ['gta-6-car-theft-gone-wrong.mp4', 'gta-6-car-theft-gone-wrong-1.mp4', 'gta-6-car-theft-gone-wrong-2.mp4'])
        self.assertEqual(a.parent.name, 'exports')
    def test_media_resolves_export_name(self):
        job = 'a' * 32
        (store.exports(self.data) / 'my-clip.mp4').write_bytes(b'x')
        (store.records(self.data) / (job + '.json')).write_text(json.dumps({'result': {'export_name': 'my-clip.mp4'}}))
        self.assertEqual(store.media(self.data, job).name, 'my-clip.mp4')
    def test_migrate_flat_files(self):
        clip, src = 'b' * 32, 'c' * 32
        (self.data / (clip + '.mp4')).write_bytes(b'x')
        (self.data / (clip + '.json')).write_text(json.dumps({'result': {'status': 'done'}}))
        (self.data / (clip + '.srt')).write_text('x')
        (self.data / (clip + '.cover.jpg')).write_bytes(b'x')
        (self.data / (src + '.mp4')).write_bytes(b'x')
        (self.data / 'weights.json').write_text('{}')
        moved = store.migrate(self.data)
        self.assertEqual(moved, 5)
        self.assertTrue((self.data / 'exports' / (clip + '.mp4')).exists())
        self.assertTrue((self.data / 'records' / (clip + '.json')).exists())
        self.assertTrue((self.data / 'subtitles' / (clip + '.srt')).exists())
        self.assertTrue((self.data / 'thumbnails' / (clip + '.cover.jpg')).exists())
        self.assertTrue((self.data / 'sources' / (src + '.mp4')).exists())
        self.assertTrue((self.data / 'weights.json').exists())
    def test_migrate_never_overwrites(self):
        (self.data / 'x.srt').write_text('old')
        (store.subtitles(self.data) / 'x.srt').write_text('new')
        store.migrate(self.data)
        self.assertEqual((store.subtitles(self.data) / 'x.srt').read_text(), 'new')
        self.assertTrue((self.data / 'x.srt').exists())
