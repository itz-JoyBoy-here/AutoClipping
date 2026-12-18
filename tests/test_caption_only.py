import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import package

APP = (Path(__file__).resolve().parent.parent / 'app.py').read_text(encoding='utf-8')
APPJS = (Path(__file__).resolve().parent.parent / 'app.js').read_text(encoding='utf-8')

class CaptionOnly(unittest.TestCase):
    def test_whole_flag_survives_and_export_cap_bypassed(self):
        self.assertIn("'whole':bool(m.get('whole'))", APP)
        self.assertIn("'whole_video':bool(c.get('whole'))", APP)
        self.assertIn("end-start>600 and not b.get('whole_video')", APP)
    def test_unknown_duration_fails_plainly(self):
        self.assertIn('caption-only mode cannot start', APP)
    def test_no_opening_heading_on_whole_video(self):
        self.assertIn("not c.get('whole') and c.get('transcript')", APP)
    def test_description_synced_and_shown_on_my_clips(self):
        self.assertIn("body['description']=c.get('description','')", APP)
        self.assertIn("clip.description||clip.settings.description", APPJS)
        self.assertIn("'.package.json'", APP)  # old clips surface saved package description
    def test_package_from_transcript_has_title_and_description(self):
        words=[{'start':i*.4,'end':i*.4+.3,'text':w} for i,w in enumerate(
            'police ne car roki aur phir chase shuru ho gayi. driver ne gaadi bhaga di aur sab hairaan reh gaye.'.split())]
        pack=package.build_package({'start':0,'end':120,'score':50,'words':words}, model=False)
        self.assertTrue(pack['title'] and pack['title']!='Clip')
        self.assertTrue(pack['description'])

if __name__=='__main__': unittest.main()
