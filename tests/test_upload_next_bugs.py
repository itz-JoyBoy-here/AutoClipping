import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import segments

ROOT = Path(__file__).resolve().parent.parent

class UploadNextBugs(unittest.TestCase):
    def test_editor_pieces_restored_alongside_long_stream_segments(self):
        # d82e5a0 overwrote segments.py and deleted validate/build; Editor
        # cutting then 500'd. Both jobs must live in the module.
        self.assertEqual(segments.validate([{'start': 5, 'end': 35}], 176.0), [(5.0, 35.0)])
        self.assertTrue(callable(segments.build))
        self.assertEqual(len(segments.plan(4 * 3600)), 2)

    def test_facecam_detect_resolves_title_named_source(self):
        src = (ROOT / 'facecam_detect.py').read_text(encoding='utf-8')
        self.assertIn('store.source(data, sid)', src)

    def test_find_highlights_keeps_upload_id(self):
        src = (ROOT / 'standalone.py').read_text(encoding='utf-8')
        self.assertIn("str(body.get('id')) if str(body.get('id') or '').isalnum() else src.stem", src)

    def test_upload_hides_stale_resume_and_clears_file_input(self):
        js = (ROOT / 'app.js').read_text(encoding='utf-8')
        self.assertIn("$('resume-make').hidden=true", js)
        self.assertIn("finally{$('file').value='';}", js)

if __name__ == '__main__':
    unittest.main()
