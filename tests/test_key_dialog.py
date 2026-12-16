"""Static checks for the Settings -> AI key dialog (modes.js) and the legacy
Cloud AI panel (app.js): the Muse card must be listed, and no save path may
fail silently — every outcome must say so in plain words.

These are static because the dialog is browser JS; the backend half (save /
test / presets) is covered by tests/test_package.py and tests/test_llm.py.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm  # noqa: E402


def _read(name):
    return (ROOT / name).read_text(encoding='utf-8')


class KeyDialog(unittest.TestCase):
    def test_muse_card_is_listed(self):
        js = _read('modes.js')
        m = re.search(r"const order = \[([^\]]+)\]", js)
        self.assertIsNotNone(m, 'provider order array not found in modes.js')
        order = re.findall(r"'([a-z]+)'", m.group(1))
        self.assertIn('muse', order, 'Muse card missing from Settings provider list')
        self.assertEqual(order[0], 'muse', 'Muse should be the first provider card')
        for key in order:
            self.assertIn(key, llm.PRESETS, f'provider {key!r} listed in modes.js but missing from llm.PRESETS')
        self.assertEqual(llm.PRESETS['muse']['model'], 'muse-spark-1.3')
        self.assertEqual(llm.PRESETS['muse']['base_url'], 'https://api.meta.ai/v1')
        self.assertEqual(llm.PRESETS['muse']['key_url'], 'https://dev.meta.ai')

    def test_save_never_fails_silently(self):
        js = _read('modes.js')
        block = js[js.index("if (a === 'save')"):js.index("if (a === 'save')") + 1400]
        for msg in (
            'Paste the key first',
            'Pick a model first',
            'Key could not be saved',
            'Testing the live connection with this key',
            'Key is saved, but the test failed',
            'Key is saved, but the test could not run',
        ):
            self.assertIn(msg, block, f'save handler is missing the message: {msg!r}')
        self.assertNotIn("note('Saving and testing…')", block,
                         'old one-line save/test message is back (it hid which step failed)')

    def test_legacy_panel_says_when_key_is_saved(self):
        js = _read('app.js')
        self.assertIn('Key saved, but the setup is not complete', js,
                      'Cloud AI panel still says "Not complete" even when the key is saved')

    def test_edited_scripts_have_fresh_cache_busters(self):
        # The browser caches by full URL including ?v=, so a fix that edits
        # modes.js/app.js without bumping the version keeps serving the old
        # file (the 2026-12-09 "no Muse card" report). Guard the bump.
        html = _read('index.html')
        self.assertIn('/assets/modes.js?v=20261209-fix5', html)
        self.assertIn('/assets/app.js?v=20261216-editor1', html)
        self.assertIn('/assets/editor.js?v=20261216-editor1', html)
        self.assertIn('/assets/editor.css?v=20261216-heading1', html)
        self.assertNotIn('modes.js?v=20261124-r6', html)
        self.assertNotIn('modes.js?v=20261209-fix4', html)
        self.assertNotIn('app.js?v=20261124-fix2', html)
        self.assertNotIn('app.js?v=20261209-fix2', html)
        self.assertNotIn('app.js?v=20261209-fix3', html)

    def test_key_box_is_built_once_and_rebound(self):
        # Rebuilding the steps from an HTML string destroyed the key input
        # while the user typed/pasted into it, so the key never landed
        # (reported twice, 2026-12-09). The box must be one persistent node
        # with the value kept in variables and an explicit paste path.
        js = _read('modes.js')
        self.assertNotIn('<input id="kd-key" type="password"', js,
                         'key box is built from an HTML string again — it gets destroyed on re-render')
        for frag in (
            'function kdKeyField()',
            "document.createElement('input')",
            "addEventListener('paste'",
            'navigator.clipboard.readText',
            'Paste from clipboard',
            'kdKeyStateSync',
            'kdKeyVal()',
        ):
            self.assertIn(frag, js, f'key-box rebuild is missing: {frag!r}')
        self.assertIn("const key = kdKeyVal(), model = kdModelVal();", js,
                      'Save must read the stored key value, not only the field')

    def test_close_model_and_test_are_wired_directly(self):
        # 2026-12-09: the ✕ close, the model list and Save and test all
        # stopped responding through the delegated document listener, while
        # provider cards still worked. Every one of them is now wired
        # straight onto its own button as well, and the connection state is
        # an honest tested flag instead of "config complete".
        js = _read('modes.js')
        for frag in (
            "querySelector('[data-kd=\"close\"]').onclick",
            'e.target === d',
            'Paste the key first — Find models needs a key',
            'Model set to ',
            'live test passed',
        ):
            self.assertIn(frag, js, f'direct wiring is missing: {frag!r}')
        self.assertIn('.kd-m.on', _read('modes.css'),
                      'chosen model has no highlight style')
        py = _read('llm.py')
        for frag in ('def record_live_test', "'tested':", "'tested_model':"):
            self.assertIn(frag, py, f'tested flag is missing from llm.py: {frag!r}')
        self.assertIn('llm.record_live_test', _read('app.py'),
                      '/llm/test does not record the verification')

    def test_dialog_state_never_poison_the_provider_branch(self):
        # ROOT CAUSE, 2026-12-09: keySteps stored the chosen provider as
        # d.dataset.prov, which stamps data-prov="muse" onto the DIALOG
        # element itself. The delegated click listener matches
        # closest('[data-prov]'), so EVERY click inside the dialog (key
        # box, Find models, Save, X) hit the provider branch, re-ran
        # keySteps and returned before the real action — and Find models
        # rendered its list into a detached node. The dialog must never
        # carry data-prov, and the branch must only match real cards.
        js = _read('modes.js')
        # 'd.dataset.prov' as a whole name (not the 'provider' in
        # 'd.dataset.provider', and not 'pv.dataset.prov' on the card).
        self.assertIsNone(re.search(r"d\.dataset\.prov(?![a-z])", js),
                          'dialog state uses d.dataset.prov again — it stamps data-prov onto the dialog')
        self.assertIn('dataset.provider', js)
        self.assertIn("closest('.kd-p[data-prov]')", js,
                      'provider branch must match only real provider cards')


if __name__ == '__main__':
    unittest.main()
