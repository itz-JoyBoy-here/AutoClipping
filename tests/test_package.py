"""Tests for package.py — the ready-to-post AI package.

The LLM paths use a stubbed llm.complete, so no model, key or network
is needed. Grounding rules are tested directly: invented numbers and
unsupported hooks must never reach the package.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm
import package

TRANSCRIPT = (
    "Speed wins on time with 422 thousand in the bank. Wait, why did the "
    "keys end up in his pocket?! Nobody tells you this about the old car. "
    "He finally found the mistake after three hours of searching."
)


def clip(**over):
    base = {'transcript': TRANSCRIPT, 'start': 10.0, 'end': 55.0,
            'score': 82, 'kind': 'story', 'game': 'GTA 6'}
    base.update(over)
    return base


GOOD = {
    'title': 'He Won On Time With 422 Thousand In The Bank',
    'description': 'Speed takes the win as the timer ends. The keys were in his pocket the whole time.',
    'hook': 'Why did the keys end up in his pocket?!',
    'tags': ['gta 6', 'speed', 'keys', 'pocket', 'win', 'timer'],
    'hashtags': ['gta6', 'speed', 'gaming', 'shorts'],
    'thumbnail_text': 'KEYS IN HIS POCKET?!',
}


class TestDraft(unittest.TestCase):
    def test_draft_is_labelled_not_ai(self):
        pkg = package.build_package(clip(), model=False)
        self.assertEqual(pkg['source'], 'draft')
        self.assertFalse(pkg['ai'])
        self.assertIn('Draft', pkg['note'])
        self.assertLessEqual(len(pkg['title']), 100)
        self.assertTrue(pkg['tags'])
        self.assertTrue(pkg['hook'])

    def test_draft_hook_is_a_real_line(self):
        pkg = package.build_package(clip(), model=False)
        self.assertIn(pkg['hook'][:20].lower(), TRANSCRIPT.lower())

    def test_empty_transcript(self):
        pkg = package.build_package(clip(transcript=''), model=False)
        self.assertEqual(pkg['source'], 'draft')
        self.assertIn('no transcript', ' '.join(pkg['checks']))


class TestLLM(unittest.TestCase):
    def test_good_answer_kept(self):
        with mock.patch('llm.complete', return_value=json.dumps(GOOD)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertTrue(pkg['ai'])
        self.assertEqual(pkg['source'], 'ollama')
        self.assertEqual(pkg['title'], GOOD['title'])
        self.assertEqual(pkg['hook'], GOOD['hook'])
        self.assertEqual(pkg['checks'], [])

    def test_muse_source(self):
        with mock.patch('llm.complete', return_value=json.dumps(GOOD)):
            pkg = package.build_package(clip(), model='cloud:muse-spark-1.3')
        self.assertEqual(pkg['source'], 'muse')

    def test_invented_number_in_title_rejected(self):
        bad = dict(GOOD, title='He Won $1,000,000 In One Night')
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotIn('1,000,000', pkg['title'])
        self.assertTrue(any('number' in c for c in pkg['checks']))

    def test_unsupported_hook_replaced(self):
        bad = dict(GOOD, hook='Epic moment watch this now')
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotEqual(pkg['hook'], 'Epic moment watch this now')
        self.assertIn(pkg['hook'][:20].lower(), TRANSCRIPT.lower())

    def test_long_title_trimmed(self):
        bad = dict(GOOD, title='A very long title ' * 10)
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertLessEqual(len(pkg['title']), 100)

    def test_thin_tags_topped_up(self):
        bad = dict(GOOD, tags=['gta'])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertGreaterEqual(len(pkg['tags']), 6)

    def test_llm_failure_falls_back_to_draft(self):
        with mock.patch('llm.complete', side_effect=RuntimeError('boom')):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertFalse(pkg['ai'])
        self.assertEqual(pkg['source'], 'draft')
        self.assertTrue(any('failed' in c for c in pkg['checks']))

    def test_non_json_answer_falls_back(self):
        with mock.patch('llm.complete', return_value='not json at all'):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertFalse(pkg['ai'])


class TestPresetAndSave(unittest.TestCase):
    def test_muse_preset(self):
        preset = llm.PRESETS['muse']
        self.assertEqual(preset['base_url'], 'https://api.meta.ai/v1')
        self.assertEqual(preset['model'], 'muse-spark-1.3')

    def test_save_package(self):
        pkg = package.build_package(clip(), model=False)
        with tempfile.TemporaryDirectory() as d:
            path = package.save_package(d, 'abc123', pkg)
            saved = json.loads(open(path, encoding='utf-8').read())
        self.assertEqual(saved['title'], pkg['title'])
        self.assertIn('TITLE:', saved['text'])
        self.assertIn('HASHTAGS:', saved['text'])


if __name__ == '__main__':
    unittest.main()
