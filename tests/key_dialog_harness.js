/* Harness: load the real modes.js in jsdom and drive the Settings -> AI key
   dialog exactly like a user would: open, pick Muse, paste/type a key,
   Find models, pick a model, Save and test, close with X and backdrop.
   Prints PASS/FAIL per step. Usage: node harness.js /path/to/AutoClipping */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = process.argv[2] || '/home/hatch/workspace/AutoClipping';
const modesSrc = fs.readFileSync(path.join(ROOT, 'modes.js'), 'utf-8');

const PRESETS = {
  muse: { label: 'Muse (Meta Model API)', base_url: 'https://api.meta.ai/v1', model: 'muse-spark-1.3', key_url: 'https://dev.meta.ai', free: 'Create a key at dev.meta.ai' },
  groq: { label: 'Groq (fast, free tier)', base_url: 'https://api.groq.com/openai/v1', model: 'llama-3.3-70b-versatile', key_url: 'https://console.groq.com/keys', free: 'Free tier' },
};

const dom = new JSDOM('<!doctype html><html><body><main></main></body></html>', {
  url: 'http://127.0.0.1:8770/',
  runScripts: 'dangerously',
  pretendToBeVisual: true,
});
const { window } = dom;
const { document } = window;

// showModal/close are not implemented in jsdom; polyfill the open flag.
window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
window.HTMLDialogElement.prototype.close = function () { this.open = false; };
// clipboard.readText for the Paste button
window.navigator.clipboard = { readText: async () => 'sk-paste-button-key-999' };

const calls = [];
let testedState = false;
let testedMs = 0;
window.request = async (p, body) => {
  calls.push({ path: p, body });
  if (p === '/llm/settings' && body === undefined) {
    return { enabled: true, base_url: 'https://api.meta.ai/v1', model: 'muse-spark-1.3', has_key: true, ready: true, tested: testedState, tested_model: testedState ? 'muse-spark-1.3' : '', tested_ms: testedMs, presets: PRESETS };
  }
  if (p === '/llm/settings') {
    testedState = false; // a save with a (possibly new) key resets verification, like the real llm.save
    return { enabled: true, base_url: body.base_url, model: body.model, has_key: true, ready: true, tested: false, presets: PRESETS };
  }
  if (p === '/llm/models') return { models: ['muse-spark-1.3', 'muse-spark-1.3-thinking'] };
  if (p === '/llm/test') { testedState = true; testedMs = 123; return { ok: true, ms: 123, model: 'muse-spark-1.3' }; }
  if (p === '/modes') return { modes: [] };
  throw new Error('unexpected request ' + p);
};

const tick = (n = 5) => new Promise(r => { const f = i => (i <= 0 ? r() : setTimeout(() => f(i - 1), 0)); f(n); });
let pass = 0, fail = 0;
function check(name, cond, extra = '') {
  if (cond) { pass++; console.log('PASS', name); }
  else { fail++; console.log('FAIL', name, extra); }
}

(async () => {
  // load the real modes.js into the jsdom window
  const script = document.createElement('script');
  script.textContent = modesSrc;
  document.body.append(script);
  await tick();

  // 1. open Settings -> AI key (call the sidebar flow via a synthetic button)
  const side = document.createElement('aside'); side.className = 'sidebar';
  const nav = document.createElement('button'); nav.className = 'nav'; side.append(nav);
  document.body.append(side);
  await tick(10); // init's setTimeout(addSidebarItem, 800) won't have fired; call it via the settings button instead
  // modes.js adds #side-settings in init; if it is missing, open the dialog the same way it does:
  // find the dialog by triggering settingsDialog through the sidebar button if present, else eval it.
  let settingsBtn = document.getElementById('side-settings');
  if (!settingsBtn) {
    // init's setTimeout(addSidebarItem, 800) creates it once the aside exists
    await new Promise(r => setTimeout(r, 900));
    settingsBtn = document.getElementById('side-settings');
  }
  check('sidebar Settings button exists', !!settingsBtn);
  if (!settingsBtn) { console.log('calls so far:', JSON.stringify(calls)); process.exit(1); }
  settingsBtn.click();
  await tick();
  const dlg = document.getElementById('key-dialog');
  check('dialog opens (showModal)', !!dlg && dlg.open === true);
  await tick();
  const cards = [...document.querySelectorAll('.kd-p')].map(b => b.textContent);
  check('Muse card is first', cards.length === 2 && /Muse/.test(cards[0]), JSON.stringify(cards));

  // 2. click Muse card -> steps render, key box exists and is focused
  document.querySelector('[data-prov="muse"]').click();
  await tick();
  const keyInput1 = document.getElementById('kd-key');
  check('key box renders after Muse click', !!keyInput1);
  check('key box is focused (Ctrl+V works at once)', document.activeElement === keyInput1);

  // 3. type into the box -> stored value survives a re-render (click Muse again)
  keyInput1.value = 'sk-typed-key-123';
  keyInput1.dispatchEvent(new window.Event('input', { bubbles: true }));
  const state = document.getElementById('kd-key-state');
  check('typing shows "Key entered" proof', !!state && /Key entered \(16 characters\)/.test(state.textContent), state ? state.textContent : 'no state span');
  document.querySelector('[data-prov="muse"]').click();
  await tick();
  const keyInput2 = document.getElementById('kd-key');
  check('key box is the SAME node after re-render (never destroyed)', keyInput1 === keyInput2);
  check('typed key survives re-render', keyInput2 && keyInput2.value === 'sk-typed-key-123', keyInput2 ? keyInput2.value : 'no input');

  // 4. paste event with clipboard data
  keyInput2.value = '';
  keyInput2.dispatchEvent(new window.Event('input', { bubbles: true }));
  const pev = new window.Event('paste', { bubbles: true, cancelable: true });
  pev.clipboardData = { getData: () => 'sk-pasted-key-456' };
  keyInput2.dispatchEvent(pev);
  check('paste event lands the key', keyInput2.value === 'sk-pasted-key-456', keyInput2.value);
  check('paste shows proof line', /Key entered \(17 characters\)/.test(document.getElementById('kd-key-state').textContent));

  // 5. Paste-from-clipboard button
  keyInput2.value = '';
  keyInput2.dispatchEvent(new window.Event('input', { bubbles: true }));
  document.querySelector('[data-kd="paste"]').click();
  await tick();
  check('Paste button fills the key', keyInput2.value === 'sk-paste-button-key-999', keyInput2.value);

  // 6. Find models -> list renders -> click a model -> model box set + confirmed
  document.querySelector('[data-kd="models"]').click();
  await tick();
  const modelBtns = [...document.querySelectorAll('.kd-m')];
  check('Find models lists models', modelBtns.length === 2, 'got ' + modelBtns.length);
  modelBtns[1].click();
  await tick();
  check('clicking a model fills the model box', document.getElementById('kd-model').value === 'muse-spark-1.3-thinking', document.getElementById('kd-model').value);
  check('model pick is confirmed', /Model set to muse-spark-1\.3-thinking/.test(document.getElementById('kd-note').textContent), document.getElementById('kd-note').textContent);

  // 7. Save and test -> settings saved with the key, live test runs, banner shows tested
  document.querySelector('[data-kd="save"]').click();
  await tick(10);
  const saved = calls.find(c => c.path === '/llm/settings' && c.body && c.body.api_key);
  check('Save posts the pasted key', !!saved && saved.body.api_key === 'sk-paste-button-key-999', JSON.stringify(saved && saved.body));
  check('Save runs the live test', calls.some(c => c.path === '/llm/test'));
  await tick(10);
  check('success banner shows the live test proof (measured ms)', /Working now: muse-spark-1\.3 \(live test passed, answered in 123 ms\)/.test(document.body.textContent), document.querySelector('.kd-ok') ? document.querySelector('.kd-ok').textContent : 'no banner');

  // 8. X button closes the dialog
  document.querySelector('[data-kd="close"]').click();
  await tick();
  check('X button closes the dialog', dlg.open === false, 'open=' + dlg.open);

  // 9. backdrop click closes the dialog
  settingsBtn.click();
  await tick();
  check('dialog reopens', dlg.open === true);
  dlg.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  await tick();
  check('backdrop click closes the dialog', dlg.open === false, 'open=' + dlg.open);

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('HARNESS ERROR', e); process.exit(2); });
