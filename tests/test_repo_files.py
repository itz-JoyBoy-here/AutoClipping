import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RepoFiles(unittest.TestCase):
    def test_issue_forms_parse(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML not installed')
        for f in (ROOT / '.github' / 'ISSUE_TEMPLATE').glob('*.yml'):
            data = yaml.safe_load(f.read_text(encoding='utf-8'))
            self.assertIsInstance(data.get('description', ''), str, f.name)

    def test_website_has_no_dead_guide_link(self):
        html = (ROOT / 'docs' / 'index.html').read_text(encoding='utf-8')
        self.assertNotIn('NeonClipping-Guide-EN-HI.pdf', html)
        self.assertTrue((ROOT / 'docs' / 'NeonClipping-Guide-English.pdf').exists())
        self.assertTrue((ROOT / 'docs' / 'NeonClipping-Guide-Hindi.pdf').exists())


if __name__ == '__main__':
    unittest.main()
