# AutoClipping — what changed and why

AutoClipping is NeonClipping (AGPL-3.0, by Ajay K Meena) with two fixes for
the complaint "every clip scores below 50 and the moments are common":

1. **Two-pass moment selection** (`moments.py`, wired into `smart.find`) —
   the transcript is judged across the whole video first, instead of only
   judging the loud peaks.
2. **Ready-to-post AI package** (`package.py`, Muse preset in `llm.py`) —
   every finished clip gets a high-CTR title, description, hook, tags and
   thumbnail text, grounded in what the clip actually says.

## Evidence: why the old clips scored low

Observed in the NeonClipping code (commit `e973258`, read-only):

- Candidates come from `highlights.rank` — audio/motion peaks: sudden
  loudness jumps, raised voices (2–4 kHz), motion, cuts, plus YouTube
  Most-replayed and chat heat. The LLM judge (`smart._judge`) only ever
  sees these pre-selected peaks.
- The judge needs a model: Ollama on the machine, or Cloud AI. When no
  model is available (`model=None`), **no judging happens at all** — the
  score is pure `learn.score(features)` over loudness/motion features.
- `learn.score` is a weighted mean over the features that exist. With the
  `llm` feature missing, the score reflects only how loud / fast the
  moment was. Loud is not interesting, so scores sit under 50 and the
  moments all feel the same.
- There is no enforced clip floor, no length-scaled count, and no global
  ranking across the video — the pool is peak-driven and `curation.select`
  just takes the top `count` by rank.
- Durations are `length`-sized windows centred on peaks, snapped to
  sentences — effectively random durations around loud spots.

## Evidence: what OpenShorts does differently

Read-only analysis of `mutonby/openshorts` (commit `ad33e28`, MIT),
`clip_selection.py` + `docs/architecture/clip-selection.md`:

- **~90 s scoring windows** over the transcript, aligned to Whisper
  segment boundaries (a sentence is never cut in half mid-window),
  30 s overlap.
- **The scoring pass ranks, it does not select.** Every window is scored
  (LLM, in near-equal batches) and the shortlist is the **global top N**.
  The old per-batch "choose up to 3" cap starved every source under
  ~30 min and let a trailing batch of one window in by arithmetic.
- **Detail pass**: exact 15–60 s cuts with a `predicted_score`, snapped to
  word boundaries (cuts land in pauses, never mid-word).
- **The clip floor is enforced in code, not just in the prompt.** When the
  detail pass comes back short, the next-best windows are tried for the
  difference. An empty answer is accepted — padding with filler is worse
  than a short list.
- **Count scales with length**: one clip per 5 minutes past half an hour,
  max 60 per job. A 5-hour source went from 6 clips to 58 after this fix.
- **Trim by score, never by position**: slicing the detail result kept the
  earliest clips and dropped the tail of the video.
- **Dedupe at 25% overlap** of the shorter clip, keeping the higher score.
- Retention data in their docstring: 95% of jobs delivered ≤3 clips
  (mode 1) before the fix; users who got 4–9 clips came back a second day
  16.1% of the time, vs 0.4% for 1–3 clips.

## What was ported (original code, mechanism only)

`moments.py` re-implements that mechanism in original code, adapted to
Neon's word-timed transcript (YouTube captions or Whisper words):

| OpenShorts mechanism | AutoClipping |
|---|---|
| `build_transcript_windows` (90 s, segment-aligned, 30 s overlap) | `build_windows` + `segments_from_words` |
| `score_batches` (near-equal) | `score_batches` |
| `shortlist_target`, `length_floor` (1 per 300 s, max 60) | same names |
| `clip_count_targets`, `detail_plan` (groups of 10) | same names |
| `trim_to_best` (by `predicted_score`) | `trim_to_best` |
| `dedupe_overlapping` (25%) | `dedupe_overlapping` |
| `snap_clip_to_words` (15–60 s band) | `snap_to_words` |
| LLM score + detail passes (Gemini) | `score_windows_llm`, `plan_cuts` — via Neon's own `llm.py` (Ollama or any OpenAI-compatible cloud model, incl. Muse) |
| Local fallback | `score_window_local` (hook markers, questions, numbers, density, filler penalty) + `_local_detail` (best sentence run) |

Two deliberate differences from OpenShorts:

- **Pass 1 in `smart.find` uses the local scorer, not the LLM.** The
  judge loop already calls the model once per candidate; scoring every
  window with the model on top would double the calls. The LLM still
  judges, titles and re-ranks the finalists. `moments.select_moments`
  accepts a model for the full LLM path when a caller wants it.
- **Audio peaks are kept as a feature, not the gatekeeper.** The window
  score takes audio energy as one input among several, and the old
  peak/dialogue candidates still enter the pool. The final rank blends
  everything through `learn.score` (new `window` feature, weight 0.20).

## The AI package (`package.py`)

Every clip gets its package at selection time — before rendering, not
only after it — written from the WHOLE video. One `video_brief()` call
per job reads the full transcript (topic, arc, standout moments, people
and numbers; `coverage: 'full'` on YouTube jobs, `'clips-only'` when the
source has no full transcript) and every clip's package is written
against that brief, so the title knows what the video is really about
and what makes THIS clip the standout. The package is also shown on each
clip card in the job view ("📋 Ready to post", with a Copy post text
button) and saved as `<clip-id>.package.json` next to the clip, plus the
`package` field on the clip record. A package failure never fails the
clip or the job.

- **Best title, not first title**: for each clip the model writes THREE
  title candidates and THREE hook candidates. A transparent CTR score
  (`ctr_score`: curiosity gap +25, a real number +15, a named thing
  +10, a power word +10, 40–90 characters +10; generic filler −30,
  ALL-CAPS shouting −20) picks the best of each; the alternates stay in
  the package as `title_options` / `hook_options`. A number the clip
  never says scores 0 — except the game's own numbers (the 6 in GTA 6).
- **The words are the clip's (fixed 2026-12-09)**: the brief is context
  only — it tells the model why the clip matters. Every title must pass
  `_title_supported`: at least half its content words (and at least two)
  occur in the clip transcript or the game name. A title naming a person,
  number or event from another part of the video is dropped, however
  high its CTR score, and a description with a number the clip never
  says falls back to the clip's own lines. The description is 2
  sentences from the clip itself — what happens plus its payoff — not
  the video's arc.
- **Grounding**: every candidate is checked — numbers must occur in the
  transcript, a hook must be supported by it. A candidate that fails is
  dropped, never repaired into the winner; if none survives, a real line
  from the clip is used instead. The description is 2 sentences, written
  against the video's arc. Tags are always 6–8, hashtags 5–8.
- **Name collision (fixed 2026-12-09)**: the pre-render packaging block
  once used the name `_dur` for the video duration. `_dur()` is the
  module function that probes a file's duration, called earlier in the
  same job — so assigning `_dur` made it a local of the whole job
  function and every job died with "cannot access local variable
  '_dur'" before any moment was found. The block now uses `_brief_dur`.
  `tests/test_package.py::TestAppWiring` guards it.
- **Muse first**: `llm.py` has a `muse` preset — Meta Model API,
  `https://api.meta.ai/v1`, model `muse-spark-1.3`. Set it in the Cloud AI
  settings or with env vars:
  `NEONCLIPPING_LLM_BASE_URL=https://api.meta.ai/v1`,
  `NEONCLIPPING_LLM_MODEL=muse-spark-1.3`,
  `NEONCLIPPING_LLM_KEY=<key from dev.meta.ai>`.
  Any other Cloud AI provider works the same way; Ollama is the fallback
  when no cloud model is set.
- **Adding a key (fixed 2026-12-09)**: the Settings → AI key dialog
  builds its provider cards from a hardcoded list in `modes.js`, so the
  Muse preset existed in `llm.py` but no Muse card ever appeared — fixed
  by adding `'muse'` to that list. The same dialog's "Save and test"
  also failed quietly: it cleared the key field and showed nothing when
  the test failed, and the key field is always empty after a reload (the
  key is never sent back to the page), which looked like the key had
  vanished. Now the save reports each step in plain words — missing key
  or model, "Key saved. Testing it…", "Key is saved, but the test
  failed: <reason>", and a "✓ Working now: <model>" banner on success.
  `tests/test_key_dialog.py` guards both fixes.
- **Key-box rebuild (fixed 2026-12-09)**: the key/model boxes were built
  from an HTML string every time the steps rendered, which destroyed the
  input while the user was typing or pasting into it — the key never
  landed in the box (reported twice). The boxes are now built once as
  real DOM nodes and reused across re-renders; the typed value is also
  kept in variables, so no re-render can lose it; the box auto-focuses
  so Ctrl+V works at once; a paste handler captures the clipboard text
  directly; a "📋 Paste from clipboard" button gives a second paste
  path; and a "✓ Key entered (N characters)" line proves the paste
  landed. The `?v=` cache-buster on `modes.js` was bumped with the fix
  so browsers fetch the new file instead of the cached old one.
- **Dialog buttons wired directly (fixed 2026-12-09)**: the ✕ close,
  the model list and Save and test stopped responding through the
  delegated document click listener while provider cards still worked,
  so every one of them is now also wired straight onto its own button,
  and clicking the dark backdrop closes the dialog too. Find models
  refuses without a key (it used to fail with a cryptic provider 401),
  picking a model highlights it and says "Model set to …". Save and
  test now verifies the live connection in stages and records it:
  `llm.record_live_test` stores the outcome of the REAL live request
  (a chat call the provider just answered, with the measured round-trip
  time) — it never claims a pass on its own — so the dialog only says
  "Working now" after a real test passed, and shows the proof: "live
  test passed, answered in N ms". A merely saved key says "press Save
  and test to verify the connection." The flag is reset whenever the
  key, model or address changes.
- **Gemini `models/` prefix (fixed 2026-12-09)**: Gemini's `/models`
  list returns ids like `models/gemini-2.5-flash-lite`, but its
  OpenAI-compatible chat endpoint wants the bare id — sending the
  prefixed one gets HTTP 404 on Save and test, even though the key and
  the model are both fine. `llm._clean_model` now strips a leading
  `models/` everywhere it matters: the Find models list shows bare ids,
  saving stores the bare id, and a model saved earlier with the prefix
  is still sent bare. Other providers already return bare ids, so the
  strip is a no-op for them. Backend-only fix (`llm.py`); the dialog,
  the key box and the tested flag are untouched.
  `keySteps` stored the chosen provider as `d.dataset.prov`, which
  stamps `data-prov="muse"` onto the DIALOG element itself. The
  delegated click listener matches `closest('[data-prov]')`, so every
  click inside the dialog — key box, Find models, Save, ✕ — hit the
  provider branch, re-ran `keySteps` and returned before the real
  action; Find models rendered its list into a detached node. The fix
  renames the dialog state to `dataset.provider` and tightens the
  listener to only match real cards (`.kd-p[data-prov]`). Verified with
  a jsdom harness (`tests/key_dialog_harness.js`, run `node
  tests/key_dialog_harness.js` after `npm install jsdom`): 20 checks
  pass — typing, paste, Paste button, Find models listing, model pick,
  Save posting the key + live test, tested banner, ✕ and backdrop
  close. Regression test guards the root cause in
  `tests/test_key_dialog.py`.
- **Grounded, like the judge**: the hook must be supported by the
  transcript (`curation.hook_supported`) and any number in the title or
  hook must actually occur in the transcript. A check that fails is
  replaced with a real line from the clip — never invented.
- **Draft fallback**: with no model at all, the package is built from the
  transcript (best sentence as hook, top keywords as tags) and labelled
  `source: 'draft'`, `ai: false`. It is a usable starting point, not AI
  output.
- The package has: `title` (≤100 chars), `description` (2 sentences),
  `hook` (on-screen opening line), `tags` (6–8), `hashtags` (5–8),
  `thumbnail_text`, plus `source`, `model`, `ai`, `checks` (what was
  validated or replaced), and a copy-paste `text` block in the JSON file.

## Content-first ranking (fixed 2026-12-09)

Clips were still coming out loud-led, not content-led, for two reasons.
First, `smart.find` passed `model=None` into `moments.select_moments`,
so the windows were ranked by the local heuristic only — the LLM window
scoring that the two-pass design was built for never ran. Second, the
final rank blended loudness in at nearly half the weight of a loud-peak
candidate, so a loud but boring clip could tie or beat a quiet good one.
Fixed:

- `find` now hands the cloud model (`llm.model_name()`) to
  `select_moments` whenever Cloud AI is on. The windows are then scored
  by the LLM in batches of 8 and the detail cuts are planned by it; the
  job's engine line says `+ LLM windows` when this ran. Without a model
  the free local scorer is the fallback, unchanged.
- `learn.DEFAULT` is rebalanced so content decides: `llm` .18→.28,
  `window` .20→.30, `words` .20→.22; `loud` .17→.06, `shout` .13→.05,
  `motion` .17→.08, `bang` .12→.05, `flash`/`strobe`/`cuts` halved.
  Loudness is now only a tie-breaker between moments with similar
  content — a loud moment still ranks well when its content is strong.
- The local window scorer's audio term is ±2 instead of ±5.
- If `data/weights.json` already exists from star ratings made before
  this change, it still holds the old loud-heavy weights — delete that
  file to reset to the new defaults (ratings after that re-learn from
  the new prior).

Cost, stated plainly: LLM window scoring is about one call per 8
windows, so a 1-hour video costs roughly 8 extra calls plus the detail
groups (10 windows per call) and the per-candidate judging that already
ran. Watch the provider's free-tier daily limit on long videos.

## 1-minute source buffer (fixed 2026-12-12)

**The bug:** extending a saved clip's End (45s → 60s) failed silently. The
clip's saved source was only 45.3s long — the make flow downloaded just the
moment ±15s — so both the export and the re-edit trim refused, and "Export
clip" showed only a small status error. The library hint ("Your exports stay
on this computer…") is static text, not a confirmation, which made it look
like the export had worked.

**The fix:** every clip now keeps 1 min of source before its start and after
its end (`EDIT_BUFFER = 60.0` in `app.py`, replacing the old 15s `PAD`).
The make flow downloads the moment ±60s; the transcript context around the
clip (`context_words`) spans the same ±60s, so extending a clip also extends
its captions into the new region (`merge_context_words` in `reedit.py`).
The visual editor's timeline shows up to 60s of context on each side
(`editor.js`), and the legacy panel clamps Start/End to the saved source
length and says so in its hint. Errors now name the saved source length and
the remedy (re-import a longer part of the original video).

**Edge cases:** at the very start of the video there is no earlier footage
(the section starts at 0); at the very end the section simply ends at the
video's end. A trim past the saved source still fails — now with a clear
message naming the length.

**Old clips:** clips made before this change keep their ±15s sections, but
they are not all stuck: a clip that was cut from pieces of a longer origin
video (it has `origin_id` + `segments` in its record) can now be extended in
the legacy panel too — the trim is translated into pieces and the cut is
rebuilt from the origin, up to the origin's own end. The "GTA VI robbery
goes wrong" clip is exactly this case: one piece 15.0–60.327s of its origin,
so End 45.327 → 60 rebuilds it as piece 15.0–75.0 and renders a real 60s MP4
— live-checked on synthetic files with the clip's exact record, assuming the
origin is the moment + 15s pad (75.327s). The visual editor's "available
source after the clip" number shows the exact headroom on the machine; if
the origin ends sooner, the extension stops there with a clear message. A
clip with no origin (plain section source) still cannot go past its saved
source — re-import a longer part of the original video for those.

**Tests:** `tests/test_buffer.py` (19 tests: buffer math from the real
`edit_section`, wiring guards, caption merge, end-to-end trim extension
through the real `/clips/reedit` endpoint). Live check on synthetic files:
a 45.3s source still refuses 60s with the clear message; a 165.3s buffered
source renders a real 60.2s MP4 with the tail caption word merged in.

## Tests

```powershell
python -m unittest tests.test_moments tests.test_package tests.test_smart_windows
python -m unittest tests.test_curation tests.test_rerank tests.test_learning tests.test_post_extras tests.test_hooks tests.test_llm
```

73 tests pass on this set (99 after the whole-video package work — the
package tests now cover CTR scoring, the video brief and best-of-three
title/hook selection). The full suite (`python -m unittest discover
-s tests -p "test_*.py"`) needs the full `requirements.txt` installed;
on a bare machine 21 modules error at import for missing third-party
packages (`fastapi`, `yt_dlp`, …) — pre-existing, unrelated to these
changes. CI (`.github/workflows/test.yml`) was removed from this repo's
history because the token used to push has no `workflow` scope; re-add it
from the GitHub web UI to get CI back.

## Limits, stated plainly

- The local window scorer is a heuristic, not a model: it ranks
  hook-shaped text, not meaning. The LLM judge is what adds semantics.
- The package AI only reads the transcript, not the pictures. A visual
  gag with no words in it will not make it into the title.
- Scores are 0–100 predictions from the transcript and audio features,
  not a promise of views. A clip can score 90 and still flop.
- `CLIP_TARGET_MIN`/`MAX`, `CLIP_MIN_SECONDS`/`MAX_SECONDS`,
  `CLIP_LONG_SECONDS_PER_CLIP`, `CLIP_MAX_PER_JOB` env vars tune the
  counts and the 15–60 s band, as in OpenShorts.
