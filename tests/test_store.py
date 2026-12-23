import json, tempfile, time, unittest
from pathlib import Path
import store

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.data = Path(self.tmp.name); store.ensure(self.data); self.today = time.strftime('%Y-%m-%d')
    def tearDown(self): self.tmp.cleanup()
    def test_export_versions(self):
        a = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!'); a.write_bytes(b'x')
        b = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!'); b.write_bytes(b'x')
        c = store.export_path(self.data, 'GTA 6 Car Theft Gone Wrong!')
        self.assertEqual([a.name, b.name, c.name],
                         ['gta_6_car_theft_gone_wrong.mp4', 'gta_6_car_theft_gone_wrong_1.mp4', 'gta_6_car_theft_gone_wrong_2.mp4'])
        self.assertEqual(a.parent.parent.name, 'exports'); self.assertEqual(a.parent.name, self.today)
    def test_media_resolves_export_name(self):
        job = 'a' * 32
        (store.exports(self.data) / 'my-clip.mp4').write_bytes(b'x')
        (store.records(self.data) / (job + '.json')).write_text(json.dumps({'result': {'export_name': 'my-clip.mp4'}}))
        self.assertEqual(store.media(self.data, job).name, 'my-clip.mp4')
    def test_migrate_flat_files(self):
        clip, src = 'b' * 32, 'c' * 32
        (self.data / (clip + '.mp4')).write_bytes(b'x')
        (self.data / (clip + '.json')).write_text(json.dumps({'result': {'status': 'done'}}))
        (self.data / (clip + '.srt')).write_text('x')
        (self.data / (clip + '.cover.jpg')).write_bytes(b'x')
        (self.data / (src + '.mp4')).write_bytes(b'x')
        (self.data / 'weights.json').write_text('{}')
        moved = store.migrate(self.data)
        self.assertEqual(moved, 8)  # 5 moves + export/subtitle/cover renames
        self.assertTrue((self.data / 'exports' / self.today / 'clip.mp4').exists())
        self.assertTrue((self.data / 'records' / self.today / (clip + '.json')).exists())
        self.assertTrue((self.data / 'subtitles' / self.today / 'clip.srt').exists())
        self.assertTrue((self.data / 'thumbnails' / self.today / 'clip_cover.jpg').exists())
        self.assertTrue((self.data / 'sources' / self.today / (src + '.mp4')).exists())
        self.assertTrue((self.data / 'weights.json').exists())
    def test_migrate_leftovers(self):
        (self.data / ('d' * 32 + '.package.json')).write_text('{}')
        (self.data / 'llm.json').write_text('{}')
        (self.data / 'errors.log').write_text('x')
        (self.data / 'jobs.sqlite3').write_bytes(b'x')
        (self.data / 'youtube-feed.store').write_text('{}')
        (self.data / '.ytdlp_checked').write_text('x')
        (self.data / 'chat-abc.live_chat.json').write_text('{}')
        (self.data / ('e' * 32)).mkdir()
        (self.data / 'models').mkdir()
        store.migrate(self.data)
        self.assertTrue((self.data / 'records' / self.today / ('d' * 32 + '.package.json')).exists())
        self.assertTrue((self.data / 'config' / 'llm.json').exists())
        self.assertTrue((self.data / 'logs' / 'errors.log').exists())
        self.assertTrue((self.data / 'records' / 'jobs.sqlite3').exists())
        self.assertTrue((self.data / 'records' / 'youtube-feed.store').exists())
        self.assertTrue((self.data / 'cache' / '.ytdlp_checked').exists())
        self.assertTrue((self.data / 'cache' / 'chat-abc.live_chat.json').exists())
        self.assertTrue((self.data / 'cache' / ('e' * 32)).is_dir())
        self.assertTrue((self.data / 'models').is_dir())
    def test_migrate_never_overwrites(self):
        (self.data / 'x.srt').write_text('old')
        (store.subtitles(self.data) / 'x.srt').write_text('new')
        store.migrate(self.data)
        self.assertEqual((store.subtitles(self.data) / 'x.srt').read_text(), 'new')
        self.assertTrue((self.data / 'x.srt').exists())

class RenameExportTests(unittest.TestCase):
    def test_old_hex_export_gets_title_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            job = 'a' * 32
            old = store.exports(data) / (job + '.mp4'); old.write_bytes(b'x')
            record = {'settings': {'title': 'GTA 6 Car Theft Gone Wrong'}, 'result': {'status': 'done', 'file': job}}
            (store.records(data) / (job + '.json')).write_text(json.dumps(record))
            store.migrate(data)
            renamed = list((data / 'exports').rglob('gta_6_car_theft_gone_wrong.mp4'))
            self.assertEqual(len(renamed), 1)
            saved = json.loads(store.record_path(data, job).read_text())
            self.assertEqual(saved['result']['export_name'], 'gta_6_car_theft_gone_wrong.mp4')
            self.assertEqual(store.media(data, job).name, 'gta_6_car_theft_gone_wrong.mp4')

class DateFolderTests(unittest.TestCase):
    def test_new_files_go_to_today_and_resolver_finds_old_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            today = time.strftime('%Y-%m-%d')
            self.assertEqual(store.sources(data).name, today)
            old = data / 'sources' / '2026-12-01'; old.mkdir(parents=True)
            (old / ('f' * 32 + '.mp4')).write_bytes(b'x')
            self.assertEqual(store.source(data, 'f' * 32).parent.name, '2026-12-01')
            flat = data / 'exports' / 'old_clip.mp4'; flat.write_bytes(b'x')
            store.migrate(data)
            self.assertTrue((data / 'exports' / today / 'old_clip.mp4').exists())

class SourceNameTests(unittest.TestCase):
    def test_source_named_by_title_and_found_by_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            path = store.source_path_for(data, 'GTA VI Secret Places LIVE!')
            path.write_bytes(b'x')
            store.register_source(data, 'a' * 32, 'GTA VI Secret Places LIVE!', path)
            self.assertEqual(path.name, 'gta_vi_secret_places_live.mp4')
            self.assertEqual(store.source(data, 'a' * 32).name, 'gta_vi_secret_places_live.mp4')
    def test_old_hex_source_renamed_from_request_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            job = 'b' * 32
            (store.sources(data) / (job + '.mp4')).write_bytes(b'x')
            (store.records(data) / (job + '.request.json')).write_text(json.dumps({'url': 'u', 'title': 'My Stream Title'}))
            store.migrate(data)
            self.assertEqual(store.source(data, job).name, 'my_stream_title.mp4')


class LegacyFolderTests(unittest.TestCase):
    def test_editor_exports_bundles_and_previews_move_into_dated_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data); today = time.strftime('%Y-%m-%d')
            (data / 'editor-exports').mkdir(); (data / 'editor-exports' / 'a.zip').write_bytes(b'x')
            (data / 'bundles').mkdir(); (data / 'bundles' / 'b.zip').write_bytes(b'x')
            preview = data / 'thumbnails' / ('c' * 32 + '-preview'); preview.mkdir(parents=True)
            (preview / '0.jpg').write_bytes(b'x')
            store.migrate(data)
            self.assertTrue((data / 'exports' / today / 'a.zip').exists())
            self.assertTrue((data / 'exports' / today / 'b.zip').exists())
            self.assertFalse((data / 'editor-exports').exists())
            self.assertTrue((data / 'thumbnails' / today / ('c' * 32 + '_preview') / '0.jpg').exists())



class RelinkTests(unittest.TestCase):
    def test_media_finds_renamed_export_by_title(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            exp = store.exports(data) / "lucia_mom_discovers_a_scam.mp4"
            exp.write_bytes(b"v")
            rec = store.records(data) / "abc123.json"
            rec.write_text(_json.dumps({"settings": {"title": "Lucia mom discovers a scam"},
                                         "result": {"status": "done", "export_name": "abc123.mp4"}}))
            self.assertEqual(store.media(data, "abc123").name, exp.name)
            store.relink_exports(data)
            payload = _json.loads(rec.read_text())
            self.assertEqual(payload["result"]["export_name"], exp.name)


class RenameClipTests(unittest.TestCase):
    def test_rename_updates_title_and_files_everywhere(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            exp = store.exports(data) / "gta_6_player_discovers_a_scam.mp4"
            exp.write_bytes(b"v")
            sub = store.subtitles(data) / "gta_6_player_discovers_a_scam.srt"
            sub.write_text("x")
            cover = store.folder(data, "thumbnails") / "gta_6_player_discovers_a_scam_cover.jpg"
            cover.write_bytes(b"j")
            rec = store.records(data) / "abc123.json"
            rec.write_text(_json.dumps({"settings": {"title": "GTA 6 player discovers a scam"},
                                         "result": {"status": "done", "export_name": exp.name}}))
            out = store.rename_clip(data, "abc123", "Lucia mom discovers a scam")
            self.assertEqual(out["export_name"], "lucia_mom_discovers_a_scam.mp4")
            self.assertTrue((exp.parent / "lucia_mom_discovers_a_scam.mp4").exists())
            self.assertTrue((sub.parent / "lucia_mom_discovers_a_scam.srt").exists())
            self.assertTrue((cover.parent / "lucia_mom_discovers_a_scam_cover.jpg").exists())
            payload = _json.loads(rec.read_text())
            self.assertEqual(payload["settings"]["title"], "Lucia mom discovers a scam")
            self.assertEqual(store.media(data, "abc123").name, "lucia_mom_discovers_a_scam.mp4")

    def test_rename_syncs_post_caption_and_package_title(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            exp = store.exports(data) / "old_title.mp4"
            exp.write_bytes(b"v")
            rec = store.records(data) / "abc123.json"
            rec.write_text(_json.dumps({
                "settings": {"title": "Old title",
                             "post_caption": "Old title\n\nWatch this\n\n#gta6"},
                "result": {"status": "done", "export_name": exp.name}}))
            package_file = store.records(data) / "abc123.package.json"
            package_file.write_text(_json.dumps({
                "title": "Old title", "description": "Keep me", "hook": "Keep hook",
                "title_options": [{"title": "Old title"}, {"title": "Other option"}],
                "text": "TITLE: Old title\nCTR: 80/100\n\nDESCRIPTION: Keep me"}))
            store.rename_clip(data, "abc123", "New title")
            payload = _json.loads(rec.read_text())
            self.assertEqual(payload["settings"]["post_caption"],
                             "New title\n\nWatch this\n\n#gta6")
            package = _json.loads(package_file.read_text())
            self.assertEqual(package["title"], "New title")
            self.assertEqual(package["title_options"][0]["title"], "New title")
            self.assertEqual(package["title_options"][1]["title"], "Other option")
            self.assertTrue(package["text"].startswith("TITLE: New title"))
            self.assertEqual(package["description"], "Keep me")
            self.assertEqual(package["hook"], "Keep hook")


class ReadyToggleTests(unittest.TestCase):
    def test_ready_moves_between_exports_and_ready_to_post_same_date(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            exp_dir = data / "exports" / "2026-12-16"
            exp_dir.mkdir(parents=True)
            exp = exp_dir / "my_clip.mp4"
            exp.write_bytes(b"v")
            rec = store.records(data) / "abc123.json"
            rec.write_text(_json.dumps({"settings": {"title": "My clip"},
                                         "result": {"status": "done", "export_name": "my_clip.mp4"}}))
            out = store.set_ready(data, "abc123", True)
            self.assertTrue(out["ready"])
            self.assertEqual(out["folder"], "ready_to_post/2026-12-16")
            self.assertTrue((data / "ready_to_post" / "2026-12-16" / "my_clip.mp4").exists())
            self.assertFalse(exp.exists())
            self.assertEqual(store.media(data, "abc123").parent.parent.name, "ready_to_post")
            payload = _json.loads(rec.read_text())
            self.assertTrue(payload["settings"]["ready"])
            out = store.set_ready(data, "abc123", False)
            self.assertFalse(out["ready"])
            self.assertEqual(out["folder"], "exports/2026-12-16")
            self.assertTrue(exp.exists())
            self.assertFalse(_json.loads(rec.read_text())["settings"]["ready"])

    def test_refresh_ready_rereads_record_over_stale_result_card(self):
        # A result card rebuilt from an old job/checkpoint carries the flag
        # from render time (or none at all, pre-Ready-toggle checkpoints).
        # Toggling Ready in My Clips/Editor afterwards must win.
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            rec = store.records(data) / "abc123.json"
            rec.write_text(_json.dumps({"settings": {"title": "My clip", "ready": True},
                                         "result": {"status": "done"}}))
            stale = [{"file": "abc123", "ready": False, "title": "My clip"},
                     {"file": "def456", "title": "No record, no flag"}]
            out = store.refresh_ready(data, stale)
            self.assertTrue(out[0]["ready"])
            self.assertFalse(out[1]["ready"])
            self.assertFalse(stale[0]["ready"])  # caller's dict untouched
            rec.write_text(_json.dumps({"settings": {"ready": False}}))
            self.assertFalse(store.refresh_ready(data, out)[0]["ready"])
            self.assertFalse(store.clip_ready(data, "../etc/passwd"))


class ReadyReexportTests(unittest.TestCase):
    def test_ready_reexport_lands_in_ready_to_post_and_names_stay_unique(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp); store.ensure(data)
            today = time.strftime('%Y-%m-%d')
            # existing ready clip
            ready_dir = data / "ready_to_post" / "2026-12-16"; ready_dir.mkdir(parents=True)
            (ready_dir / "my_clip.mp4").write_bytes(b"old")
            # re-export of a ready clip goes to ready_to_post/<today>, versioned
            out = store.export_path(data, "My clip", ready=True)
            self.assertEqual(out.parent.parent.name, "ready_to_post")
            self.assertEqual(out.parent.name, today)
            self.assertEqual(out.name, "my_clip_1.mp4")
            out.write_bytes(b"new")
            # a normal export of same title must not reuse either name
            out2 = store.export_path(data, "My clip")
            self.assertEqual(out2.parent.parent.name, "exports")
            self.assertEqual(out2.name, "my_clip_2.mp4"); out2.write_bytes(b"y")
            # rename must not collide with a ready_to_post name either
            rec = store.records(data) / "def456.json"
            exp = store.exports(data) / "other.mp4"; exp.write_bytes(b"x")
            rec.write_text(_json.dumps({"settings": {"title": "Other"},
                                         "result": {"status": "done", "export_name": "other.mp4"}}))
            store.rename_clip(data, "def456", "My clip")
            renamed = _json.loads(rec.read_text())["result"]["export_name"]
            self.assertEqual(renamed, "my_clip_3.mp4")
