// Speed modes as three big tiles (Fast / Balanced / Best), a "What runs" panel where every feature is a tile you can switch on or off,
// and a "Put your API key" window with free providers (Muse, Groq, Google Gemini, NVIDIA, xAI Grok, OpenRouter).
// Endpoints: GET /modes, GET/POST /llm/settings, POST /llm/models, POST /llm/test. Feature choices are kept in this browser.
(function () {
  const $ = id => document.getElementById(id);
  const esc = t => String(t == null ? '' : t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const MODE_INFO = {
    fast: ['⚡', 'Fast', 'About 2-3 min. Every PC. Most features on.'],
    balanced: ['⚖', 'Balanced', 'A bit slower. AI fixes spellings and reads the whole talk.'],
    deep: ['🔬', 'Best', 'Slowest. Full video scan and the fairest comparing.'],
  };
  const LOAD = { light: ['Light', 'l'], medium: ['Medium', 'm'], heavy: ['Heavy', 'h'] };
  let cat = null, own = {};
  try { own = JSON.parse(localStorage.getItem('nc-features') || '{}') || {}; } catch (e) { own = {}; }
  const saveOwn = () => { try { localStorage.setItem('nc-features', JSON.stringify(own)); } catch (e) { } };
  const mode = () => (($('mode') || {}).value) || 'fast';
  const isOn = f => (f.key in own) ? own[f.key] : f.modes.includes(mode());
  let panelOpen = false;          // closed by default: the home screen stays calm
  const whatLabel = () => { const n = Object.keys(own).length, on = cat ? cat.features.filter(isOn).length : 0;
    return '☰ What runs in ' + esc((MODE_INFO[mode()] || [, mode()])[1]) + ' <small>' + on + ' on</small>' + (n ? ' <i>' + n + ' changed</i>' : '') + ' <b>' + (panelOpen ? '▴' : '▾') + '</b>'; };

  function ensureBalancedOption() {
    const sel = $('mode'); if (!sel || [...sel.options].some(o => o.value === 'balanced')) return;
    const o = document.createElement('option'); o.value = 'balanced'; o.textContent = '⚖ Balanced'; sel.insertBefore(o, sel.options[1] || null);
    sel.options[0].textContent = '⚡ Fast'; if (sel.options[2]) sel.options[2].textContent = '🔬 Best';
  }

  function draw() {
    const box = $('mode-tiles'); if (!box || !cat) return;
    const m = mode(), extra = Object.keys(own).length;
    box.innerHTML = '<div class="mt-row">' + cat.modes.map(x => { const [ic, name, line] = MODE_INFO[x.key] || ['', x.label, '']; return '<button type="button" class="mt' + (x.key === m ? ' on' : '') + '" data-mode="' + x.key + '"><span class="mt-ic">' + ic + '</span><b>' + esc(name) + '</b><small>' + esc(line) + '</small></button>'; }).join('') +
      '</div><div class="mt-foot"><button type="button" class="mt-link what' + (panelOpen ? ' open' : '') + '" id="mt-what" aria-expanded="' + panelOpen + '">' + whatLabel() + '</button></div>' +
      '<div class="mt-panel" id="mt-panel"' + (panelOpen ? '' : ' hidden') + '></div>';
    if (panelOpen) drawPanel();
  }

  function drawPanel() {
    const p = $('mt-panel'); if (!p || !cat) return;
    p.innerHTML = '<div class="mt-panel-head"><b>What runs in ' + esc((MODE_INFO[mode()] || [, mode()])[1]) + '</b><small>Tap a tile to switch it on or off. Your choice stays for next time.</small>' +
      (Object.keys(own).length ? '<button type="button" class="mt-link" id="mt-reset">Back to the mode\'s choice</button>' : '') + '</div><div class="mt-feats">' +
      cat.features.map(f => { const on = isOn(f), [ln, lc] = LOAD[f.load] || ['', '']; return '<button type="button" class="mf' + (on ? ' on' : '') + (f.key in own ? ' own' : '') + '" data-feat="' + f.key + '" aria-pressed="' + on + '"><span class="mf-top"><b>' + esc(f.name) + '</b><span class="ld ' + lc + '">' + ln + '</span></span><small>' + esc(f.line) + '</small><span class="mf-sw">' + (on ? 'ON' : 'OFF') + '</span></button>'; }).join('') + '</div>';
  }

  // ---------- Settings (left sidebar): AI key and Shortcut live here, not on the home screen
  let installPrompt = null;
  window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); installPrompt = e; });
  function settingsDialog(tab) {
    let d = $('key-dialog');
    if (!d) {
      d = document.createElement('dialog'); d.id = 'key-dialog'; d.className = 'key-dialog'; document.body.append(d);
      d.addEventListener('click', e => { if (e.target === d) d.close(); });   // click the dark backdrop closes it
    }
    d.innerHTML = '<div class="kd-head"><b>⚙ Settings</b><button type="button" class="mt-link" data-kd="close">✕</button></div>' +
      '<div class="st-tabs"><button type="button" data-st="key"' + (tab !== 'shortcut' ? ' class="on"' : '') + '>🔑 AI key (free)</button><button type="button" data-st="shortcut"' + (tab === 'shortcut' ? ' class="on"' : '') + '>📌 Shortcut</button><button type="button" data-st="auto"' + (tab === 'auto' ? ' class="on"' : '') + '>⚙ Automation</button></div><div id="st-body"></div>';
    d.querySelector('[data-kd="close"]').onclick = () => d.close();   // wired straight onto the button, not only through the document listener
    if (!d.open) d.showModal();
    if (tab === 'shortcut') shortcutPane(); else if (tab === 'auto') autoPane(); else keyDialog();
  }
  // ---------- Automation: watch folder, webhook, words to avoid
  async function autoPane() {
    const b = $('st-body'); b.innerHTML = 'Loading…'; let s = {};
    try { s = await request('/automation'); } catch (e) { b.textContent = e.message; return; }
    b.innerHTML = '<div class="au-card"><label class="au-sw"><input type="checkbox" id="au-on"' + (s.watch_on ? ' checked' : '') + '><b>📂 Watch a folder</b></label>' +
      '<small>Drop a finished recording into this folder and clips are made by themselves, even overnight. Status: <b id="au-status">' + esc(s.status || 'off') + '</b>' + (s.last ? ' · last: ' + esc(s.last) : '') + '</small>' +
      '<input id="au-folder" placeholder="Full folder path, e.g. D:\Recordings" value="' + esc(s.watch_folder || '') + '">' +
      '<div class="kd-row"><label>Clips per video <input id="au-count" type="number" min="1" max="12" value="' + (s.watch_count || 4) + '" style="width:70px"></label>' +
      '<label>Mode <select id="au-mode"><option value="fast"' + (s.watch_mode === 'fast' ? ' selected' : '') + '>Fast</option><option value="balanced"' + (s.watch_mode === 'balanced' ? ' selected' : '') + '>Balanced</option><option value="deep"' + (s.watch_mode === 'deep' ? ' selected' : '') + '>Best</option></select></label></div></div>' +
      '<div class="au-card"><b>🔔 Tell me when a clip is ready</b><small>A web address (Discord webhook, Zapier, your own script). It gets only the title, hook, score and hashtags; the video is never sent.</small>' +
      '<input id="au-hook" placeholder="https://… (leave empty for none)" value="' + esc(s.webhook_url || '') + '"></div>' +
      '<div class="au-card"><b>🚫 Words to avoid</b><small>A clip whose title, hook, description or captions contain one of these gets a red "Check before posting" tag.</small>' +
      '<textarea id="au-banned" rows="3" placeholder="one word per line or separated by commas">' + esc((s.banned || []).join(', ')) + '</textarea></div>' +
      '<div class="kd-row"><button type="button" class="primary" data-au="save">Save</button><span class="muted" id="au-note"></span></div>';
  }
  async function autoSave() {
    const note = t => { const n = $('au-note'); if (n) n.textContent = t; };
    note('Saving…');
    try {
      const s = await request('/automation', { watch_folder: $('au-folder').value.trim(), watch_on: $('au-on').checked, watch_count: Number($('au-count').value) || 4, watch_mode: $('au-mode').value, webhook_url: $('au-hook').value.trim(), banned: $('au-banned').value });
      note('✓ Saved' + (s.watch_on ? ' · watching ' + s.watch_folder : ''));
    } catch (e) { note('✗ ' + e.message); }
  }

  function shortcutPane() {
    $('st-body').innerHTML = '<p class="muted">Come back to NeonClipping in one click. The shortcut opens it if it is running and starts it if not.</p>' +
      '<div class="kd-grid"><button type="button" class="kd-p" data-sc="desk"><b>🖥 Desktop + Start Menu</b><small>An icon on your Desktop and in the Start Menu (Windows), or on the Desktop (Mac / Linux).</small></button>' +
      '<button type="button" class="kd-p" data-sc="app"><b>⬇ Install as an app</b><small>Its own window and taskbar icon from Chrome or Edge, no browser tabs.</small></button></div><p class="muted" id="sc-note"></p>';
  }
  async function shortcutAction(kind) {
    const note = t => { const n = $('sc-note'); if (n) n.innerHTML = t; };
    if (kind === 'desk') { note('Making it…'); try { const r = await request('/shortcut', {}); note(r.made && r.made.length ? '✓ ' + esc(r.note) : '✗ ' + esc(r.note)); } catch (e) { note('✗ ' + esc(e.message)); } return; }
    if (installPrompt) { installPrompt.prompt(); const c = await installPrompt.userChoice.catch(() => ({})); note(c.outcome === 'accepted' ? '✓ Installed. Find NeonClipping in your Start Menu / apps.' : 'Not installed.'); installPrompt = null; return; }
    note('In Chrome: menu <b>⋮</b> → <b>Cast, save and share</b> → <b>Install page as app</b>. In Edge: menu <b>…</b> → <b>Apps</b> → <b>Install this site as an app</b>.');
  }
  function addSidebarItem() {
    const side = document.querySelector('aside.sidebar'); if (!side || $('side-settings')) return;
    const navs = side.querySelectorAll('.nav'); const last = navs[navs.length - 1]; if (!last) return;
    const b = document.createElement('button'); b.type = 'button'; b.className = 'nav'; b.id = 'side-settings'; b.innerHTML = '⚙ &nbsp; Settings';
    b.onclick = () => settingsDialog('key');
    const campaigns = $('side-campaigns');
    if (campaigns) campaigns.before(b); else last.after(b);
  }

  // ---------- API key pane
  // The key/model boxes are built ONCE and reused, never rebuilt from an
  // HTML string: rebuilding the steps destroyed the input while the user
  // was typing or pasting into it, so the key never landed in the box
  // (reported twice, 2026-12-09). The typed value is also kept in plain
  // variables, so no re-render can ever lose it, and a "Paste from
  // clipboard" button gives a second paste path that needs no focus.
  let kdKey = '', kdModel = '', kdModelProv = '';
  let kdKeyInput = null, kdModelInput = null, kdKeyState = null;
  const kdKeyVal = () => (kdKey || (( $('kd-key') || {}).value) || '').trim();
  const kdModelVal = () => (kdModel || (( $('kd-model') || {}).value) || '').trim();
  function kdKeyStateSync() {
    if (kdKeyState) kdKeyState.textContent = kdKey ? '✓ Key entered (' + kdKey.length + ' characters) — hidden.' : '';
  }
  function kdKeyField() {
    if (kdKeyInput) return kdKeyInput;
    const f = document.createElement('input');
    f.id = 'kd-key'; f.type = 'password'; f.autocomplete = 'off'; f.placeholder = 'paste the key';
    f.addEventListener('input', () => { kdKey = f.value; kdKeyStateSync(); });
    f.addEventListener('paste', e => {
      const cd = e.clipboardData || window.clipboardData;
      const t = cd && cd.getData ? cd.getData('text') : '';
      if (t) { e.preventDefault(); f.value = t.trim(); kdKey = f.value; kdKeyStateSync(); }
    });
    kdKeyInput = f;
    return f;
  }
  function kdModelField() {
    if (kdModelInput) return kdModelInput;
    const f = document.createElement('input');
    f.id = 'kd-model'; f.placeholder = 'press Find models';
    f.addEventListener('input', () => { kdModel = f.value; });
    kdModelInput = f;
    return f;
  }
  function keyDialog() {
    const d = $('key-dialog');
    $('st-body').innerHTML = '<p class="muted">A free key lets an online AI do the thinking (picking moments, hooks, titles, spelling) so a slow PC still feels fast. Only the <b>text</b> of a clip is sent; your video and audio stay on this PC. You can switch it off any time.</p>' +
      '<div class="kd-grid" id="kd-grid">Loading…</div><div class="kd-steps" id="kd-steps" hidden></div>';
    request('/llm/settings').then(s => {
      const order = ['muse', 'groq', 'gemini', 'nvidia', 'xai', 'openrouter', 'openai', 'lmstudio'], pr = s.presets || {};
      $('kd-grid').innerHTML = order.filter(k => pr[k]).map(k => '<button type="button" class="kd-p" data-prov="' + k + '"><b>' + esc(pr[k].label) + '</b><small>' + esc(pr[k].free || '') + '</small></button>').join('');
      d.dataset.presets = JSON.stringify(pr);
      if (s.ready && s.tested) $('kd-grid').insertAdjacentHTML('beforebegin', '<p class="kd-ok">✓ Working now: ' + esc(s.tested_model || s.model) + ' (live test passed' + (s.tested_ms ? ', answered in ' + s.tested_ms + ' ms' : '') + ')</p>');
      else if (s.ready) $('kd-grid').insertAdjacentHTML('beforebegin', '<p class="muted">Key saved for ' + esc(s.model) + ' — press Save and test to verify the connection.</p>');
    }).catch(e => { $('kd-grid').textContent = e.message; });
  }
  function keySteps(k) {
    const d = $('key-dialog'), p = JSON.parse(d.dataset.presets || '{}')[k]; if (!p) return;
    d.dataset.provider = k;
    if (kdModelProv !== k) { kdModel = p.model || ''; kdModelProv = k; }
    const st = $('kd-steps'); st.hidden = false;
    st.replaceChildren();
    const mk = html => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstChild; };
    st.append(mk('<div class="kd-step"><span>1</span><div><b>Get a free key</b><a class="kd-go" href="' + esc(p.key_url) + '" target="_blank" rel="noopener">Open ' + esc(p.label) + ' ↗</a><small>Sign in, press "Create API key", copy it.</small></div></div>'));
    const s2 = mk('<div class="kd-step"><span>2</span><div><b>Paste it here</b></div></div>');
    const box = s2.querySelector('div');
    const kf = kdKeyField(); kf.value = kdKey; box.append(kf);
    const prow = document.createElement('div'); prow.className = 'kd-row';
    const pb = document.createElement('button'); pb.type = 'button'; pb.className = 'mt-link'; pb.setAttribute('data-kd', 'paste'); pb.textContent = '📋 Paste from clipboard';
    pb.onclick = () => keyAction('paste');
    prow.append(pb);
    kdKeyState = document.createElement('span'); kdKeyState.className = 'muted'; kdKeyState.id = 'kd-key-state';
    prow.append(kdKeyState);
    box.append(prow);
    st.append(s2);
    kdKeyStateSync();
    const s3 = mk('<div class="kd-step"><span>3</span><div><b>Model</b></div></div>');
    const mbox = s3.querySelector('div');
    const mrow = document.createElement('div'); mrow.className = 'kd-row';
    const mf = kdModelField(); mf.value = kdModel; mrow.append(mf);
    const fb = document.createElement('button'); fb.type = 'button'; fb.className = 'mt-link'; fb.setAttribute('data-kd', 'models'); fb.textContent = 'Find models';
    fb.onclick = () => keyAction('models');
    mrow.append(fb);
    mbox.append(mrow);
    const ml = document.createElement('div'); ml.className = 'kd-list'; ml.id = 'kd-list';
    mbox.append(ml);
    st.append(s3);
    const srow = mk('<div class="kd-row"><button type="button" class="primary" data-kd="save">Save and test</button><span class="muted" id="kd-note"></span></div>');
    srow.querySelector('[data-kd="save"]').onclick = () => keyAction('save');
    st.append(srow);
    kdKeyField().focus();
  }
  async function keyAction(a) {
    const d = $('key-dialog'), p = JSON.parse(d.dataset.presets || '{}')[d.dataset.provider] || {}, note = t => { const n = $('kd-note'); if (n) n.textContent = t; };
    if (a === 'close') { d.close(); return; }
    if (a === 'paste') {
      try {
        const t = await navigator.clipboard.readText();
        if (!t || !t.trim()) { note('Clipboard is empty — copy the key first, then press Paste.'); return; }
        kdKey = t.trim();
        const f = kdKeyField(); f.value = kdKey; kdKeyStateSync(); f.focus();
        note('✓ Key pasted from the clipboard.');
      } catch (e) { note('✗ The browser blocked the clipboard read — click the box and press Ctrl+V instead.'); }
      return;
    }
    if (a === 'models') {
      const l = $('kd-list');
      if (!kdKeyVal()) { l.textContent = 'Paste the key first — Find models needs a key.'; note('Paste the key first, then press Find models.'); return; }
      l.textContent = 'Asking the provider…';
      try {
        const r = await request('/llm/models', { base_url: p.base_url, api_key: kdKeyVal() });
        const models = (r.models || []).slice(0, 40);
        if (!models.length) { l.textContent = 'No models listed for this provider — type the model name in the box.'; return; }
        l.replaceChildren();
        models.forEach(m => {
          const b = document.createElement('button'); b.type = 'button'; b.className = 'kd-m'; b.textContent = m; b.setAttribute('data-model', m);
          b.onclick = () => {
            kdModel = m; const f = $('kd-model'); if (f) f.value = m;
            l.querySelectorAll('.kd-m').forEach(x => x.classList.toggle('on', x === b));
            note('✓ Model set to ' + m + '.');
          };
          l.append(b);
        });
      }
      catch (e) { l.textContent = e.message; }
      return;
    }
    if (a === 'save') {
      const key = kdKeyVal(), model = kdModelVal();
      if (!key) { note('✗ Paste the key first.'); return; }
      if (!model) { note('✗ Pick a model first (press Find models) or type one.'); return; }
      note('Saving the key…');
      try {
        await request('/llm/settings', { enabled: true, base_url: p.base_url, model: model, api_key: key });
      } catch (e) { note('✗ Key could not be saved: ' + e.message); return; }
      note('✓ Key saved. Testing the live connection with this key…');
      try {
        const r = await request('/llm/test', {});
        if (r.ok) {
          kdKey = ''; kdModel = ''; kdModelProv = '';
          kdKeyField().value = ''; kdModelField().value = '';
          const sum = $('mt-key'); if (sum) sum.classList.add('ok');
          keyDialog();
        } else {
          note('✗ Key is saved, but the test failed: ' + (r.error || 'Check the key and the model.') + ' The key is stored — fix the key or model and press Save and test again.');
        }
      } catch (e) { note('✗ Key is saved, but the test could not run: ' + e.message); }
    }
  }

  document.addEventListener('click', e => {
    if (e.target.closest('[data-qs="close"]')) { try { localStorage.setItem('nc-quick', '1'); } catch (x) { } const q = $('quick-start'); if (q) q.remove(); return; }
    const b = e.target.closest('[data-mode]'); if (b && $('mode')) { $('mode').value = b.dataset.mode; $('mode').dispatchEvent(new Event('change', { bubbles: true })); draw(); return; }
    if (e.target.closest('#mt-what')) { panelOpen = !panelOpen; draw(); return; }
    if (e.target.closest('#mt-reset')) { own = {}; saveOwn(); draw(); return; }
    if (e.target.closest('[data-au="save"]')) { autoSave(); return; }
    if (e.target.closest('[data-sc]')) { shortcutAction(e.target.closest('[data-sc]').dataset.sc); return; }
    const f = e.target.closest('[data-feat]'); if (f && cat) { const feat = cat.features.find(x => x.key === f.dataset.feat); const def = feat.modes.includes(mode()); const next = !isOn(feat); if (next === def) delete own[feat.key]; else own[feat.key] = next; saveOwn(); draw(); return; }
    const stt = e.target.closest('[data-st]'); if (stt) { document.querySelectorAll('.st-tabs button').forEach(x => x.classList.toggle('on', x === stt)); if (stt.dataset.st === 'shortcut') shortcutPane(); else if (stt.dataset.st === 'auto') autoPane(); else keyDialog(); return; }
    const pv = e.target.closest('.kd-p[data-prov]'); if (pv) { document.querySelectorAll('.kd-p').forEach(x => x.classList.toggle('on', x === pv)); keySteps(pv.dataset.prov); return; }
    const mm = e.target.closest('[data-model]'); if (mm) { kdModel = mm.dataset.model; const f = $('kd-model'); if (f) f.value = kdModel; return; }
    const ka = e.target.closest('[data-kd]'); if (ka) keyAction(ka.dataset.kd);
  });
  document.addEventListener('change', e => { if (e.target && e.target.id === 'mode') { draw(); const p = $('mt-panel'); if (p && !p.hidden) drawPanel(); } });

  // every Make clips request carries the feature tiles you changed
  const wrap = () => {
    if (!window.request || window.request._modes) return;
    const orig = window.request;
    window.request = function (path, body) { if (path === '/make' && body && Object.keys(own).length) body = { ...body, features: { ...own } }; return orig(path, body); };
    window.request._modes = true;
  };

  async function init() {
    ensureBalancedOption(); wrap(); addSidebarItem(); setTimeout(addSidebarItem, 800);
    const ls = $('link-status');      // the default help line under the link box only shows once something happens
    if (ls) { const upd = () => ls.classList.toggle('quiet', /^Frames arrive first/.test(ls.textContent.trim())); upd(); new MutationObserver(upd).observe(ls, { childList: true, characterData: true, subtree: true }); }
    let seen = false; try { seen = localStorage.getItem('nc-quick') === '1'; } catch (e) { }      // first-run quick start: three steps, gone for good after one click
    const row = $('make') && $('make').closest('.url-row');
    if (!seen && row && !$('quick-start')) {
      const q = document.createElement('div'); q.id = 'quick-start'; q.className = 'qs';
      q.innerHTML = '<div class="qs-steps"><span><b>1</b> Paste a video link</span><i>→</i><span><b>2</b> Pick <em>Fast</em></span><i>→</i><span><b>3</b> Press <em>Make clips</em></span></div>' +
        '<small>That is all. Everything else (caption style, layout, Settings) is optional and is applied when you press Make clips.</small><button type="button" data-qs="close">Got it</button>';
      row.before(q);
    }
    const make = document.querySelector('.make-row') || ($('make') && $('make').closest('.url-row'));
    if (!make || $('mode-tiles')) return;
    const box = document.createElement('div'); box.id = 'mode-tiles'; box.className = 'mode-tiles'; make.after(box);
    try { cat = await request('/modes'); } catch (e) { box.remove(); return; }
    draw();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(init, 0)); else setTimeout(init, 0);
})();
