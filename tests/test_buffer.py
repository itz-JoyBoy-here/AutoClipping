"""Tests for the 1-minute source buffer (EDIT_BUFFER).

Every clip keeps 1 min of source before its start and after its end, so
Start/End can move later without re-downloading. Edge cases: at the very
start of the video there is no earlier footage (clamped to 0); at the very
end there is nothing past the video (the section simply ends there).

Run: python -m unittest discover -s tests -v. No network, models or GPU required.
"""
import ast
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, HTTPException
from reedit import (attach, context_to_derived, merge_context_words,
                    origin_to_derived, trim_pieces)

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP_SRC = (ROOT / 'app.py').read_text(encoding='utf-8')
EDITOR_SRC = (ROOT / 'editor.js').read_text(encoding='utf-8')
APPJS_SRC = (ROOT / 'app.js').read_text(encoding='utf-8')
INDEX_SRC = (ROOT / 'index.html').read_text(encoding='utf-8')


def load_edit_section():
    """Exec the real edit_section + EDIT_BUFFER out of app.py (app.py itself
    needs yt-dlp, whisper and other heavy deps, so it is never imported here)."""
    tree = ast.parse(APP_SRC)
    namespace = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'EDIT_BUFFER' for t in node.targets):
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'app.py', 'exec'), namespace)
        if isinstance(node, ast.FunctionDef) and node.name == 'edit_section':
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'app.py', 'exec'), namespace)
    return namespace['EDIT_BUFFER'], namespace['edit_section']


class TestEditBuffer(unittest.TestCase):
    def setUp(self):
        self.buffer, self.edit_section = load_edit_section()

    def test_buffer_is_one_minute(self):
        self.assertEqual(self.buffer, 60.0)

    def test_robbery_moment_gets_a_minute_each_side(self):
        # The moment from the live bug report: 1065.4-1095.7s of the source video.
        self.assertEqual(self.edit_section(1065.4, 1095.7), (1005.4, 1155.7))

    def test_start_clamps_at_zero(self):
        # A clip starting 30s into the video: no footage before 0 exists.
        self.assertEqual(self.edit_section(30, 45), (0.0, 105.0))

    def test_clip_at_zero_still_gets_a_minute_after(self):
        self.assertEqual(self.edit_section(0, 45.327), (0.0, 105.327))

    def test_section_is_moment_plus_two_minutes(self):
        lo, hi = self.edit_section(100, 130)
        self.assertEqual(hi - lo, 150.0)


class TestBufferWiring(unittest.TestCase):
    def test_no_15s_pad_left(self):
        self.assertNotIn('PAD', APP_SRC)

    def test_section_download_uses_edit_section(self):
        self.assertIn("download_range_func(None,[edit_section(c['start'],c['end'])])", APP_SRC)

    def test_section_start_uses_edit_section(self):
        self.assertIn("section_start(p,DATA/(sid2+'.mp4'),edit_section(c['start'],c['end'])[0])", APP_SRC)

    def test_context_words_span_the_buffer(self):
        self.assertIn('start-EDIT_BUFFER', APP_SRC)
        self.assertIn('end+EDIT_BUFFER', APP_SRC)

    def test_visual_editor_shows_a_minute_of_context(self):
        self.assertIn('Math.min(60, first.start)', EDITOR_SRC)
        self.assertIn('Math.min(60, Math.max(0, st.base - last.end))', EDITOR_SRC)

    def test_legacy_panel_clamps_end_to_source_length(self):
        self.assertIn("$('end').max=j.duration.toFixed(1)", APPJS_SRC)
        self.assertIn("$('start').max=j.duration.toFixed(1)", APPJS_SRC)

    def test_saved_edit_hint_mentions_extending(self):
        self.assertIn('You can also extend it', INDEX_SRC)
        self.assertIn('1 min of source', INDEX_SRC)


class TestMergeContextWords(unittest.TestCase):
    def test_tail_word_appears_when_end_extends(self):
        words = [{'start': 0, 'end': 1, 'text': 'a'}]
        context = [{'start': 50, 'end': 51, 'text': 'tail'}]
        merged = merge_context_words(words, context, 0, 60)
        self.assertEqual([w['text'] for w in merged], ['a', 'tail'])
        self.assertEqual(merged[1]['start'], 50)

    def test_words_past_the_new_end_are_dropped(self):
        words = [{'start': 0, 'end': 1, 'text': 'a'}]
        context = [{'start': 70, 'end': 71, 'text': 'far'}]
        self.assertEqual([w['text'] for w in merge_context_words(words, context, 0, 60)], ['a'])

    def test_earlier_start_pulls_in_leading_words(self):
        words = [{'start': 10, 'end': 11, 'text': 'mid'}]
        context = [{'start': 12, 'end': 13, 'text': 'lead'}]
        merged = merge_context_words(words, context, 10, 60)
        self.assertEqual([(w['text'], w['start']) for w in merged], [('lead', 2), ('mid', 10)])

    def test_no_duplicates_when_word_already_present(self):
        words = [{'start': 50, 'end': 51, 'text': 'tail'}]
        context = [{'start': 50, 'end': 51, 'text': 'tail'}]
        self.assertEqual(len(merge_context_words(words, context, 0, 60)), 1)

    def test_no_context_words_is_a_no_op(self):
        words = [{'start': 0, 'end': 1, 'text': 'a'}]
        self.assertEqual(merge_context_words(words, None, 0, 60), words)


class TestTrimExtension(unittest.TestCase):
    """End-to-end through the real /clips/reedit endpoint with a stubbed probe
    (saved source 100s) and a stubbed export: the robbery-clip scenario, but
    with the 1-min buffer the extension to 60s must now succeed."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.state = {}
        self.submitted = []
        self.app = FastAPI()
        (self.data / 'asource.mp4').write_bytes(b'local source placeholder')
        settings = {'id': 'asource', 'start': 0, 'end': 45, 'layout': 'stack',
                    'top': .32, 'cam': {'x': .8, 'y': 0, 'w': .2, 'h': .3},
                    'game': {'x': 0, 'y': 0, 'w': .8, 'h': 1},
                    'captions': True, 'caption_style': 'gta', 'caption_y': 1450,
                    'title': 'a', 'source_url': 'https://www.youtube.com/watch?v=example',
                    'words': [{'start': 0, 'end': 1, 'text': 'a'}],
                    'context_words': [{'start': 50, 'end': 51, 'text': 'tail'},
                                      {'start': 70, 'end': 71, 'text': 'far'}]}
        record = {'source': 'asource', 'settings': settings,
                  'result': {'status': 'done', 'caption_words': 1}}
        (self.data / 'a.json').write_text(json.dumps(record))
        (self.data / 'a.mp4').write_bytes(b'previous export')

        def save(job, fields):
            self.state[job] = {**self.state.get(job, {}), **copy.deepcopy(fields)}

        def export(settings):
            self.submitted.append(copy.deepcopy(settings))
            job = 'new' + str(len(self.submitted))
            result = {'status': 'done', 'file': job, 'srt': '/text/' + job + '/srt'}
            (self.data / (job + '.json')).write_text(json.dumps(
                {'source': settings['id'], 'settings': settings, 'result': result}))
            self.state[job] = result
            return {'job': job}

        attach(self.app, self.data, self.state,
               lambda p: {'w': 1280, 'h': 720, 'duration': 100}, export, save)
        self.endpoints = {route.path: route.endpoint for route in self.app.routes}

    def wait(self, job):
        deadline = time.monotonic() + 3
        while self.state[job]['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.state[job]['status'], 'done', self.state[job])

    def test_extend_end_into_buffer_succeeds_and_captions_follow(self):
        result = self.endpoints['/clips/reedit'](
            {'file': 'a', 'trim': {'start': 0, 'end': 60}})
        self.wait(result['job'])
        self.assertEqual(len(self.submitted), 1)
        settings = self.submitted[0]
        self.assertEqual((settings['start'], settings['end']), (0, 60))
        self.assertEqual([w['text'] for w in settings['words']], ['a', 'tail'])
        self.assertEqual(settings['words'][1]['start'], 50)

    def test_extend_past_saved_source_still_fails_with_the_length(self):
        with self.assertRaises(HTTPException) as caught:
            self.endpoints['/clips/reedit']({'file': 'a', 'trim': {'start': 0, 'end': 120}})
        self.assertIn('100.0s', str(caught.exception.detail))
        self.assertEqual(len(self.submitted), 0)


class TestTrimPieces(unittest.TestCase):
    def test_single_piece_robbery_clip(self):
        # The live clip: one piece 15.0-60.327 of the origin, extended to 60s.
        self.assertEqual(trim_pieces([(15.0, 60.327)], 0, 60), [(15.0, 75.0)])

    def test_range_inside_the_cut_just_re_cuts(self):
        self.assertEqual(trim_pieces([(15.0, 60.327)], 10, 30), [(25.0, 45.0)])

    def test_multi_piece_spans_and_extends_last(self):
        self.assertEqual(trim_pieces([(10.0, 20.0), (30.0, 40.0)], 5, 25),
                         [(15.0, 20.0), (30.0, 45.0)])

    def test_start_past_the_cut_has_no_pieces(self):
        self.assertEqual(trim_pieces([(15.0, 60.327)], 50, 60), [])


class TestOriginToDerived(unittest.TestCase):
    PIECES = [(15.0, 60.327)]

    def test_inside_piece_maps(self):
        self.assertEqual(origin_to_derived(30.0, self.PIECES), 15.0)

    def test_before_first_piece_is_none(self):
        self.assertIsNone(origin_to_derived(10.0, self.PIECES))

    def test_past_last_piece_is_none(self):
        self.assertIsNone(origin_to_derived(70.0, self.PIECES))


class TestContextToDerived(unittest.TestCase):
    PIECES = [(15.0, 60.327)]

    def test_word_inside_piece_maps(self):
        out = context_to_derived([{'start': 30, 'end': 31, 'text': 'mid'}], self.PIECES)
        self.assertEqual(out, [{'start': 15.0, 'end': 16.0, 'text': 'mid'}])

    def test_word_in_cut_out_region_is_dropped(self):
        self.assertEqual(context_to_derived([{'start': 5, 'end': 6, 'text': 'pad'}], self.PIECES), [])

    def test_word_running_past_piece_end_is_clamped(self):
        out = context_to_derived([{'start': 59, 'end': 62, 'text': 'edge'}], self.PIECES)
        self.assertEqual(out, [{'start': 44.0, 'end': 45.327, 'text': 'edge'}])


def ffprobe_duration(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                        '-of', 'csv=p=0', str(path)], capture_output=True, text=True)
    return float(r.stdout.strip())


class TestSegmentsTrimExtension(unittest.TestCase):
    """A clip cut from pieces of a longer origin video: the legacy panel's
    trim must extend the last piece into the origin, not fail on the short
    derived file. Real ffmpeg build, stubbed export/probe."""

    def setUp(self):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.skipTest('ffmpeg/ffprobe not installed')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.state = {}
        self.submitted = []
        self.app = FastAPI()
        # Real 30s origin video: the clip is pieces [(5, 20)] of it (15s).
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=c=black:s=640x360:r=30:d=30', '-f', 'lavfi', '-i',
                        'sine=frequency=440:d=30', '-shortest', '-c:v', 'libx264',
                        '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                        str(self.data / 'org.mp4')], check=True)
        (self.data / 'sgold.mp4').write_bytes(b'previous derived cut')
        settings = {'id': 'sgold', 'start': 0, 'end': 15, 'layout': 'stack',
                    'top': .32, 'cam': {'x': .8, 'y': 0, 'w': .2, 'h': .3},
                    'game': {'x': 0, 'y': 0, 'w': .8, 'h': 1},
                    'captions': True, 'caption_style': 'gta', 'caption_y': 1450,
                    'title': 's', 'source_url': 'https://www.youtube.com/watch?v=example',
                    'origin_id': 'org', 'segments': [{'start': 5, 'end': 20}],
                    'words': [{'start': 0, 'end': 1, 'text': 'clip'}],
                    'context_words': [{'start': 13, 'end': 14, 'text': 'inner'},
                                      {'start': 22, 'end': 23, 'text': 'tail'}]}
        record = {'source': 'sgold', 'settings': settings,
                  'result': {'status': 'done', 'caption_words': 1}}
        (self.data / 's.json').write_text(json.dumps(record))
        (self.data / 's.mp4').write_bytes(b'previous export')

        def save(job, fields):
            self.state[job] = {**self.state.get(job, {}), **copy.deepcopy(fields)}

        def export(settings):
            self.submitted.append(copy.deepcopy(settings))
            job = 'new' + str(len(self.submitted))
            result = {'status': 'done', 'file': job, 'srt': '/text/' + job + '/srt'}
            (self.data / (job + '.json')).write_text(json.dumps(
                {'source': settings['id'], 'settings': settings, 'result': result}))
            self.state[job] = result
            return {'job': job}

        attach(self.app, self.data, self.state,
               lambda p: {'w': 640, 'h': 360, 'duration': 30}, export, save)
        self.endpoints = {route.path: route.endpoint for route in self.app.routes}

    def wait(self, job):
        deadline = time.monotonic() + 10
        while self.state[job]['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.state[job]['status'], 'done', self.state[job])

    def test_extend_past_derived_file_rebuilds_from_origin(self):
        result = self.endpoints['/clips/reedit'](
            {'file': 's', 'trim': {'start': 0, 'end': 25}})
        self.wait(result['job'])
        self.assertEqual(len(self.submitted), 1)
        settings = self.submitted[0]
        self.assertEqual((settings['start'], settings['end']), (0, 25))
        self.assertEqual(settings['segments'], [{'start': 5, 'end': 30}])
        self.assertNotEqual(settings['id'], 'sgold')
        built = self.data / (settings['id'] + '.mp4')
        self.assertTrue(built.exists())
        self.assertAlmostEqual(ffprobe_duration(built), 25, delta=0.5)
        self.assertEqual([w['text'] for w in settings['words']], ['clip', 'inner', 'tail'])
        self.assertEqual([w['start'] for w in settings['words']], [0, 8, 17])

    def test_trim_inside_derived_file_needs_no_rebuild(self):
        result = self.endpoints['/clips/reedit'](
            {'file': 's', 'trim': {'start': 5, 'end': 12}})
        self.wait(result['job'])
        settings = self.submitted[0]
        self.assertEqual(settings['id'], 'sgold')
        self.assertEqual((settings['start'], settings['end']), (5, 12))
        self.assertEqual([w['text'] for w in settings['words']], ['inner'])
        self.assertEqual(settings['words'][0]['start'], 3)

    def test_extend_past_origin_still_fails(self):
        with self.assertRaises(HTTPException) as caught:
            self.endpoints['/clips/reedit']({'file': 's', 'trim': {'start': 0, 'end': 40}})
        self.assertIn('25.0s', str(caught.exception.detail))
        self.assertIn('30.0s', str(caught.exception.detail))
        self.assertEqual(len(self.submitted), 0)


if __name__ == '__main__':
    unittest.main()
