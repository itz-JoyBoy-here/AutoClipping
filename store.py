"""Professional on-disk layout for everything AutoClipping saves.

data/
  sources/       downloaded / uploaded / section source videos (input)
  exports/       finished ready-to-post clips (output), named by title,
                 re-exports get -1, -2, ... suffixes
  subtitles/     .srt / .vtt / .ass for exported clips
  thumbnails/    cover images and preview frames
  records/       clip/job JSON records (settings, results, resume state)
  cache/         transcription cache and temporary audio
  preferences/   caption profiles etc. (unchanged)

Old flat files directly in data/ are still found by the resolvers, and
migrate() moves them into the folders once at startup (never overwriting).
"""
import json
import re
import shutil
import time
from pathlib import Path

FOLDERS = ("sources", "exports", "ready_to_post", "subtitles", "thumbnails", "records", "cache", "config", "logs")


def ensure(data):
    data = Path(data)
    for name in FOLDERS:
        (data / name).mkdir(parents=True, exist_ok=True)
    return data


DATED = ("sources", "exports", "ready_to_post", "subtitles", "thumbnails", "records")


def base(data, name):
    """The typed folder itself (for searching across all dates)."""
    path = Path(data) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def folder(data, name, when=None):
    """Where new files go: data/<type>/<YYYY-MM-DD>/ for dated types."""
    path = Path(data) / name
    if name in DATED:
        path = path / time.strftime("%Y-%m-%d", time.localtime(when))
    path.mkdir(parents=True, exist_ok=True)
    return path


def sources(data):
    return folder(data, "sources")


def exports(data):
    return folder(data, "exports")


def subtitles(data):
    return folder(data, "subtitles")


def thumbnails(data):
    return folder(data, "thumbnails")


def records(data):
    return folder(data, "records")


def cache(data):
    return folder(data, "cache")


def config(data):
    return folder(data, "config")


def logs(data):
    return folder(data, "logs")


def _find(data, filename, folders):
    data = Path(data)
    for name in folders:
        root = data / name
        candidate = root / filename
        if candidate.exists():
            return candidate
        if root.exists():
            for found in sorted(root.rglob(filename)):
                if found.is_file():
                    return found
    legacy = data / filename
    return legacy  # may not exist; callers check .exists() as before


def media(data, file_id):
    """Path of a video by id: exported clip first, then source, then legacy flat."""
    data = Path(data)
    record = record_path(data, file_id)
    if record.exists():
        try:
            name = json.loads(record.read_text(encoding="utf-8")).get("result", {}).get("export_name")
        except (ValueError, OSError):
            name = None
        if name:
            candidate = _find(data, Path(str(name)).name, ("exports", "ready_to_post"))
            if candidate.exists():
                return candidate
    found = _find(data, file_id + ".mp4", ("exports", "ready_to_post", "sources"))
    if found.exists():
        return found
    # last resort: the export was renamed to the clip title but the record
    # still names the old file — find it by title slug
    if record.exists():
        try:
            title = (json.loads(record.read_text(encoding="utf-8")).get("settings") or {}).get("title")
        except (ValueError, OSError):
            title = None
        if title:
            stem = slug(title)
            for root_name in ("exports", "ready_to_post"):
                exports_root = data / root_name
                if not exports_root.exists():
                    continue
                for candidate in sorted(exports_root.rglob(stem + "*.mp4")):
                    if candidate.stem == stem or candidate.stem.startswith(stem + "_"):
                        return candidate
    return found


def source(data, file_id):
    mapping = _find(data, file_id + ".source.json", ("records",))
    if mapping.exists():
        try:
            name = json.loads(mapping.read_text(encoding="utf-8")).get("file_name")
        except (ValueError, OSError):
            name = None
        if name:
            candidate = _find(data, name, ("sources", "exports"))
            if candidate.exists():
                return candidate
    return _find(data, file_id + ".mp4", ("sources", "exports"))


def source_path_for(data, title):
    """Next free source filename from the video title: title.mp4, title-1.mp4..."""
    folder_path = sources(data)
    base_name = slug(title, "source-video")
    taken = {f.name for f in (Path(data) / "sources").rglob("*.mp4")}
    candidate = folder_path / (base_name + ".mp4")
    version = 1
    while candidate.name in taken:
        candidate = folder_path / ("%s_%d.mp4" % (base_name, version))
        version += 1
    return candidate


def register_source(data, file_id, title, path):
    record = records(data) / (file_id + ".source.json")
    record.write_text(json.dumps({"title": title or "", "file_name": Path(path).name}, indent=2), encoding="utf-8")
    return path


def rename_sources(data):
    """Rename old hex-named source videos to their YouTube title where known."""
    data = Path(data)
    renamed = 0
    root = data / "sources"
    if not root.exists():
        return 0
    for path in sorted(root.rglob("*.mp4")):
        if not _HEX.match(path.stem):
            continue
        title = ""
        for suffix in (".source.json", ".request.json", ".state.json"):
            record = _find(data, path.stem + suffix, ("records",))
            if record.exists():
                try:
                    info = json.loads(record.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    continue
                title = info.get("title") or (info.get("source") or {}).get("title") or ""
                if title:
                    break
        if not title:
            continue
        destination = source_path_for(data, title)
        destination = path.parent / destination.name
        version = 1
        taken = {f.name for f in root.rglob("*.mp4")}
        while destination.name in taken:
            destination = path.parent / ("%s_%d.mp4" % (slug(title, "source-video"), version))
            version += 1
        try:
            path.rename(destination)
            register_source(data, path.stem, title, destination)
            renamed += 1
        except OSError:
            continue
    return renamed


def record_path(data, file_id):
    return _find(data, file_id + ".json", ("records",))


def clip_ready(data, file_id):
    """Current Ready flag from the clip's own record (the source of truth).

    Result cards rebuilt from an old job/checkpoint carry the flag as it was
    when the clip rendered; toggling Ready in My Clips/Editor afterwards
    must still show correctly there, so callers refresh through this.
    """
    if not str(file_id or "").isalnum():
        return False
    record = record_path(data, str(file_id))
    try:
        settings = json.loads(record.read_text(encoding="utf-8")).get("settings") or {}
    except (ValueError, OSError):
        return False
    return bool(settings.get("ready"))


def refresh_ready(data, clips):
    """Copies of result-card dicts with Ready re-read from each clip record."""
    refreshed = []
    for clip in clips or []:
        if isinstance(clip, dict) and clip.get("file"):
            clip = {**clip, "ready": clip_ready(data, clip["file"])}
        refreshed.append(clip)
    return refreshed


def subtitle(data, file_id, kind):
    record = record_path(data, file_id)
    if record.exists():
        try:
            name = json.loads(record.read_text(encoding="utf-8")).get("result", {}).get("export_name")
        except (ValueError, OSError):
            name = None
        if name:
            candidate = _find(data, Path(name).stem + "." + kind, ("subtitles",))
            if candidate.exists():
                return candidate
    return _find(data, file_id + "." + kind, ("subtitles",))


def slug(title, fallback="clip"):
    text = re.sub(r"[^A-Za-z0-9]+", "_", str(title or "")).strip("_").lower()
    return (text[:60].strip("_") or fallback)


def _clip_names(data):
    """Every clip filename in exports/ and ready_to_post/ (names must stay
    unique across both, since clips are looked up by name in either)."""
    names = set()
    for root_name in ("exports", "ready_to_post"):
        root = Path(data) / root_name
        if root.exists():
            names.update(f.name for f in root.rglob("*.mp4"))
    return names


def export_path(data, title, ready=False):
    """Next free clip filename for a title: name.mp4, name_1.mp4, name_2.mp4...
    A clip already marked ready re-exports straight into ready_to_post/<date>/
    so the green toggle and the folder never disagree."""
    folder_path = folder(data, "ready_to_post") if ready else exports(data)
    base_name = slug(title)
    taken = _clip_names(data)
    candidate = folder_path / (base_name + ".mp4")
    version = 1
    while candidate.name in taken:
        candidate = folder_path / ("%s_%d.mp4" % (base_name, version))
        version += 1
    return candidate


_HEX = re.compile(r"^[0-9a-f]{16,}$")


def _destination(data, path):
    name = path.name
    stem = path.stem
    suffix = path.suffix.lower()
    if suffix in (".srt", ".vtt", ".ass"):
        return "subtitles"
    if name.endswith(".cover.jpg") or name.endswith(("-preview", "_preview")):
        return "thumbnails"
    if ".audio." in name or suffix in (".part", ".ytdl"):
        return "cache"
    if suffix == ".json" and (_HEX.match(stem) or name.endswith((".state.json", ".request.json", ".resume.json", ".words.json"))):
        return "records"
    if name.endswith(".package.json") or name in ("jobs.sqlite3", "youtube-feed.store"):
        return "records"
    if name == "llm.json":
        return "config"
    if name == "errors.log":
        return "logs"
    if name == ".ytdlp_checked" or name.endswith(".live_chat.json"):
        return "cache"
    if path.is_dir() and _HEX.match(name):
        return "cache"  # leftover download temp folder
    if suffix == ".mp4":
        record = _find(data, stem + ".json", ("records",))
        legacy_record = Path(data) / (stem + ".json")
        for candidate in (record, legacy_record):
            if candidate.exists():
                try:
                    if json.loads(candidate.read_text(encoding="utf-8")).get("result", {}).get("status") == "done":
                        return "exports"
                except (ValueError, OSError):
                    pass
        return "sources"
    return None


def migrate(data):
    """Move legacy flat files in data/ into the typed folders. Never overwrites."""
    data = ensure(data)
    moved = 0
    for path in sorted(data.iterdir()):
        if path.name in FOLDERS or path.name in ("preferences", "models", "transcripts", "bundles"):
            continue
        target_folder = _destination(data, path)
        if not target_folder:
            continue
        if path.name in ("jobs.sqlite3", "youtube-feed.store", "llm.json", "errors.log"):
            destination = base(data, target_folder) / path.name
        else:
            destination = folder(data, target_folder, path.stat().st_mtime) / path.name
        if destination.exists():
            continue
        try:
            shutil.move(str(path), str(destination))
            moved += 1
        except OSError:
            continue
    # organise files already sitting flat inside a dated folder
    for name in DATED:
        root = data / name
        if not root.exists():
            continue
        for path in sorted(root.iterdir()):
            if not path.is_file() or path.name in ("jobs.sqlite3", "youtube-feed.store"):
                continue
            destination = folder(data, name, path.stat().st_mtime) / path.name
            if destination.exists():
                continue
            try:
                shutil.move(str(path), str(destination))
                moved += 1
            except OSError:
                continue
    for legacy_name in ("editor-exports", "bundles"):
        legacy = data / legacy_name
        if legacy.is_dir():
            for path in sorted(legacy.iterdir()):
                if not path.is_file():
                    continue
                destination = folder(data, "exports", path.stat().st_mtime) / path.name
                if destination.exists():
                    continue
                try:
                    shutil.move(str(path), str(destination)); moved += 1
                except OSError:
                    continue
            try:
                legacy.rmdir()
            except OSError:
                pass
    thumbnails_root = data / "thumbnails"
    if thumbnails_root.exists():
        for path in sorted(thumbnails_root.iterdir()):
            if path.is_dir() and path.name.endswith(("-preview", "_preview")):
                destination = folder(data, "thumbnails", path.stat().st_mtime) / path.name.replace("-preview", "_preview")
                if destination.exists():
                    continue
                try:
                    shutil.move(str(path), str(destination)); moved += 1
                except OSError:
                    continue
    moved += rename_exports(data)
    moved += rename_sources(data)
    moved += underscore_names(data)
    moved += rename_sidecars(data)
    moved += relink_exports(data)
    return moved


def rename_exports(data):
    """Give old hex-named exported clips their title name (slug, -1, -2...).

    The record's export_name is updated so the library keeps finding the file.
    """
    data = Path(data)
    renamed = 0
    records_root = data / "records"
    if not records_root.exists():
        return 0
    for record_path in sorted(records_root.rglob("*.json")):
        if record_path.name.endswith((".state.json", ".request.json", ".resume.json", ".words.json", ".package.json")):
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        result = record.get("result") or {}
        if result.get("status") != "done":
            continue
        file_id = record_path.stem
        current = _find(data, result.get("export_name") or (file_id + ".mp4"), ("exports", "ready_to_post"))
        if not current.exists() or not _HEX.match(current.stem):
            continue
        title = (record.get("settings") or {}).get("title") or "clip"
        destination = export_path(data, title)
        # keep the clip in its own date folder, only the name changes
        destination = current.parent / destination.name
        version = 1
        taken = _clip_names(data)
        while destination.name in taken:
            destination = current.parent / ("%s_%d.mp4" % (slug(title), version))
            version += 1
        try:
            current.rename(destination)
            result["export_name"] = destination.name
            result["export_path"] = str(destination)
            record["result"] = result
            record_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
            renamed += 1
        except OSError:
            continue
    return renamed


def underscore_names(data):
    """Rename hyphen-named exports/sources to underscores, updating records."""
    data = Path(data)
    renamed = 0
    for root_name in ("exports", "ready_to_post", "sources"):
        root = data / root_name
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.mp4")):
            if "-" not in path.stem or _HEX.match(path.stem):
                continue
            destination = path.with_name(path.name.replace("-", "_"))
            version = 1
            while destination.exists():
                destination = path.with_name(path.stem.replace("-", "_") + "_%d.mp4" % version)
                version += 1
            try:
                path.rename(destination)
                renamed += 1
            except OSError:
                continue
            # point any record that named the old file at the new name
            records_root = data / "records"
            if records_root.exists():
                for record_path in records_root.rglob("*.json"):
                    try:
                        text = record_path.read_text(encoding="utf-8")
                    except OSError:
                        continue
                    if path.name in text:
                        record_path.write_text(text.replace(path.name, destination.name), encoding="utf-8")
    return renamed


def rename_sidecars(data):
    """Subtitle/cover files get the clip's underscore title name, like exports."""
    data = Path(data)
    renamed = 0
    records_root = data / "records"
    if not records_root.exists():
        return 0
    for record_path in sorted(records_root.rglob("*.json")):
        if record_path.name.endswith((".state.json", ".request.json", ".resume.json", ".words.json", ".package.json", ".source.json")):
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        result = record.get("result") or {}
        if result.get("status") != "done":
            continue
        file_id = record_path.stem
        stem = Path(result.get("export_name") or "").stem or slug((record.get("settings") or {}).get("title") or "clip")
        for kind in ("srt", "vtt", "ass"):
            current = _find(data, file_id + "." + kind, ("subtitles",))
            if current.exists():
                destination = current.parent / (stem + "." + kind)
                if not destination.exists():
                    try:
                        current.rename(destination); renamed += 1
                    except OSError:
                        pass
        cover = _find(data, file_id + ".cover.jpg", ("thumbnails",))
        if cover.exists():
            destination = cover.parent / (stem + "_cover.jpg")
            if not destination.exists():
                try:
                    cover.rename(destination); renamed += 1
                except OSError:
                    pass
    return renamed



def relink_exports(data):
    """Point done records at their export file when the name drifted
    (renamed to title, moved to a date folder, path stored instead of name)."""
    data = Path(data)
    fixed = 0
    records_root = data / "records"
    if not records_root.exists():
        return 0
    for record_path in sorted(records_root.rglob("*.json")):
        if record_path.name.endswith((".state.json", ".request.json", ".resume.json", ".words.json", ".package.json", ".source.json")):
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        result = record.get("result") or {}
        if result.get("status") != "done":
            continue
        found = media(data, record_path.stem)
        if found.exists() and result.get("export_name") != found.name:
            result["export_name"] = found.name
            result["export_path"] = str(found)
            record["result"] = result
            try:
                record_path.write_text(json.dumps(record), encoding="utf-8")
                fixed += 1
            except OSError:
                continue
    return fixed


def rename_clip(data, file_id, title):
    """Rename a clip everywhere: record title, export file, subtitles, cover.
    Files keep their date folders; only the title part of the name changes."""
    data = Path(data)
    title = str(title or "").strip()[:120]
    if not title:
        raise ValueError("Title cannot be empty.")
    record = record_path(data, file_id)
    if not record.exists():
        raise FileNotFoundError("Clip not found.")
    payload = json.loads(record.read_text(encoding="utf-8"))
    settings = payload.setdefault("settings", {})
    result = payload.setdefault("result", {})
    old_name = result.get("export_name")
    old_stem = Path(old_name).stem if old_name else file_id
    new_stem = slug(title)
    moved = []
    export_file = media(data, file_id)
    if export_file.exists() and export_file.stem != new_stem:
        taken = _clip_names(data)
        candidate = export_file.with_name(new_stem + export_file.suffix)
        version = 1
        while candidate.name in taken and candidate != export_file:
            candidate = export_file.with_name("%s_%d%s" % (new_stem, version, export_file.suffix))
            version += 1
        export_file.rename(candidate)
        moved.append(candidate.name)
        result["export_name"] = candidate.name
        result["export_path"] = str(candidate)
        new_stem = candidate.stem
    for kind in ("srt", "vtt", "ass"):
        sub = subtitle(data, file_id, kind)
        if sub.exists() and sub.stem != new_stem:
            target = sub.with_name(new_stem + "." + kind)
            if not target.exists():
                sub.rename(target)
                moved.append(target.name)
    for cover_name in (old_stem + "_cover.jpg", old_stem + ".cover.jpg", file_id + "_cover.jpg"):
        cover = _find(data, cover_name, ("thumbnails",))
        if cover.exists():
            target = cover.with_name(new_stem + "_cover.jpg")
            if target != cover and not target.exists():
                cover.rename(target)
                moved.append(target.name)
            break
    old_title = str(settings.get("title") or "").strip()
    settings["title"] = title
    # Keep the copy-paste post text in step: it starts with the old title.
    post_caption = settings.get("post_caption")
    if old_title and isinstance(post_caption, str) and post_caption.startswith(old_title):
        settings["post_caption"] = title + post_caption[len(old_title):]
    record.write_text(json.dumps(payload), encoding="utf-8")
    # Keep the ready-to-post package in step too, without touching its
    # description, hook or tags: only the title fields change.
    package_file = _find(data, file_id + ".package.json", ("records",))
    if package_file.exists():
        try:
            package = json.loads(package_file.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            package = None
        if isinstance(package, dict):
            package_old = str(package.get("title") or "").strip()
            package["title"] = title
            options = package.get("title_options")
            if isinstance(options, list):
                for option in options:
                    if isinstance(option, dict) and str(option.get("title") or "").strip() == package_old:
                        option["title"] = title
                        break
            text = package.get("text")
            if isinstance(text, str) and package_old:
                package["text"] = text.replace("TITLE: " + package_old, "TITLE: " + title, 1)
            try:
                package_file.write_text(
                    json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
    return {"title": title, "export_name": result.get("export_name"), "moved": moved}


def set_ready(data, file_id, ready):
    """Mark a clip ready to post: move its export between
    exports/<date>/ and ready_to_post/<date>/, keeping the same date folder."""
    data = Path(data)
    record = record_path(data, file_id)
    if not record.exists():
        raise FileNotFoundError("Clip not found.")
    payload = json.loads(record.read_text(encoding="utf-8"))
    settings = payload.setdefault("settings", {})
    result = payload.setdefault("result", {})
    current = media(data, file_id)
    if not current.exists():
        raise FileNotFoundError("Clip file not found.")
    date_name = current.parent.name
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_name):
        date_name = time.strftime("%Y-%m-%d", time.localtime(current.stat().st_mtime))
    target_root = "ready_to_post" if ready else "exports"
    target_dir = data / target_root / date_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / current.name
    if target != current:
        if target.exists():
            stem, suffix = current.stem, current.suffix
            version = 1
            while target.exists():
                target = target_dir / ("%s_%d%s" % (stem, version, suffix))
                version += 1
        current.rename(target)
    settings["ready"] = bool(ready)
    result["export_name"] = target.name
    result["export_path"] = str(target)
    record.write_text(json.dumps(payload), encoding="utf-8")
    return {"ready": bool(ready), "export_name": target.name, "folder": target_root + "/" + date_name}
