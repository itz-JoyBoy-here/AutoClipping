import sys, tempfile, unittest, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import store

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / 'app.py').read_text(encoding='utf-8')
APPJS = (ROOT / 'app.js').read_text(encoding='utf-8')

class UploadedVideoMake(unittest.TestCase):
    def test_uploaded_source_keeps_upload_id_not_title_stem(self):
        # Regression 2026-12-18: "Backtrack 2026-12-15 22-09-34.mp4" is saved
        # title-named with underscores; using that stem as the source id made
        # export fail at ~58% with "400: Wait for source download...".
        self.assertIn("str(b.get('id')) if str(b.get('id') or '').isalnum() else src0.stem", APP)
        self.assertNotIn("else:sid,p=src0.stem,src0", APP)

    def test_resumed_checkpoint_underscore_sid_is_repaired(self):
        self.assertIn("sid=cached['sid'] if str(cached.get('sid') or '').isalnum()", APP)

    def test_upload_id_resolves_title_named_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            upload_id = uuid.uuid4().hex
            path = store.source_path_for(data, 'Backtrack 2026-12-15 22-09-34')
            path.write_bytes(b'x')
            store.register_source(data, upload_id, 'Backtrack 2026-12-15 22-09-34', path)
            self.assertIn('_', path.stem)
            self.assertFalse(path.stem.isalnum())          # old sid: export rejected it
            self.assertTrue(upload_id.isalnum())           # new sid: export accepts it
            self.assertEqual(store.source(data, upload_id), path)

    def test_new_upload_clears_stale_make_error(self):
        self.assertIn("$('make-results').hidden=true;", APPJS)
        self.assertIn("$('make-steps').innerHTML='';", APPJS)

if __name__ == '__main__':
    unittest.main()
