"""Edit config.yaml and channels/*.yaml from the dashboard.

Every write: validate -> backup old file (data/backups) -> write -> reload config.
If the reload fails, the old file is restored, so a bad save cannot break the running service.
"""

import json
import re
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import metadata as md
from . import planner
from .config import Channel, ConfigError
from .db import iso, utcnow

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")
HM_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_lock = threading.Lock()


class ValidationError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


# --------------------------------------------------------------- yaml i/o
class _Dumper(yaml.SafeDumper):
    pass


def _str_repr(dumper, data):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _str_repr)


def dump(data) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=1000)


def parse_yaml(text: str) -> dict:
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise ValidationError([f"YAML syntax error: {e}"])
    if not isinstance(data, dict):
        raise ValidationError(["The YAML must be a mapping (key: value) at the top level."])
    return data


def _write_validated(cfg, path: Path, text: str, delete: bool = False):
    """Backup, write, reload; restore the old state on any error."""
    with _lock:
        backup_dir = cfg.data_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old is not None:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            (backup_dir / f"{path.stem}.{stamp}{path.suffix}").write_text(old, encoding="utf-8", newline="\n")
        try:
            if delete:
                path.unlink()
            else:
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_text(text, encoding="utf-8", newline="\n")
                tmp.replace(path)
            cfg.reload()
        except Exception as e:
            if old is not None:
                path.write_text(old, encoding="utf-8", newline="\n")
            elif path.exists():
                path.unlink()
            cfg.reload()
            raise ValidationError([f"Config could not be loaded, change reverted: {e}"])


# ------------------------------------------------------------- validation
def _num(v, name, errors, lo=0, allow_none=True):
    if v in (None, ""):
        if not allow_none:
            errors.append(f"{name} is required")
        return
    try:
        if float(v) < lo:
            errors.append(f"{name} must be ≥ {lo}")
    except (TypeError, ValueError):
        errors.append(f"{name} must be a number")


def _regex(p, name, errors):
    try:
        re.compile(str(p))
    except re.error as e:
        errors.append(f"{name}: invalid regex ({e})")


def validate_channel(data: dict) -> list[str]:
    e: list[str] = []
    if not ID_RE.match(str(data.get("id", ""))):
        e.append("ID: lowercase letters, digits, - and _ only (e.g. my-clips)")
    if not str(data.get("name", "")).strip():
        e.append("Name is required")
    for i, s in enumerate(data.get("sources") or [], 1):
        if not isinstance(s, dict) or not str(s.get("path", "")).strip():
            e.append(f"Source {i}: folder is required")
            continue
        if s.get("filename_regex"):
            _regex(s["filename_regex"], f"Source {i} filename pattern", e)
        _num(s.get("settle_seconds"), f"Source {i} settle time", e)
        if s.get("move_to") and str(s["move_to"]).strip().rstrip("/\\") == str(s["path"]).strip().rstrip("/\\"):
            e.append(f"Source {i}: 'move after upload' must be a different folder")
        if s.get("since"):
            try:
                datetime.fromisoformat(str(s["since"]))
            except ValueError:
                e.append(f"Source {i}: 'ignore files before' must be a date (YYYY-MM-DD)")
    sch = data.get("schedule") or {}
    for t in sch.get("slots") or []:
        if not HM_RE.match(str(t)):
            e.append(f"Publish time '{t}' must look like 18:00")
    bad = [d for d in sch.get("days") or [] if str(d).lower()[:3] not in planner.DAYS]
    if bad:
        e.append(f"Unknown weekday(s): {', '.join(map(str, bad))}")
    for k in ("per_slot", "max_per_day", "lead_minutes", "min_days_after_recording"):
        _num(sch.get(k), f"Schedule {k.replace('_', ' ')}", e)
    meta = data.get("metadata") or {}
    if not str(meta.get("title_template", "")).strip():
        e.append("Title template is required")
    for i, r in enumerate(data.get("rules") or [], 1):
        if not isinstance(r, dict):
            e.append(f"Rule {i} is malformed")
            continue
        for k, v in (r.get("when") or {}).items():
            if not isinstance(v, bool):
                _regex(v, f"Rule {i} condition '{k}'", e)
    return e


def validate_workflow(wf: dict, channel_ids: set[str]) -> list[str]:
    e: list[str] = []
    if not ID_RE.match(str(wf.get("id", ""))):
        e.append("Workflow ID: lowercase letters, digits, - and _ only")
    at = wf.get("at")
    for t in ([at] if isinstance(at, str) else at or []):
        if not HM_RE.match(str(t)):
            e.append(f"Time '{t}' must look like 00:00")
    _num(wf.get("every_minutes"), "Interval", e, lo=1)
    w = wf.get("watch")
    if w is not None:
        if not w.get("paths"):
            e.append("Folder trigger: at least one folder is required")
        _num(w.get("settle_seconds"), "Folder trigger settle time", e)
    for i, s in enumerate(wf.get("steps") or [], 1):
        t = s.get("type")
        if t not in ("command", "scan", "upload"):
            e.append(f"Step {i}: unknown type '{t}'")
        if t == "command":
            if not s.get("watch"):
                e.append(f"Step {i}: input folder is required")
            if not s.get("command"):
                e.append(f"Step {i}: command is required")
        unknown = set(s.get("channels") or []) - channel_ids
        if unknown:
            e.append(f"Step {i}: unknown channel(s) {', '.join(sorted(unknown))}")
    if wf.get("on_finish") and not wf["on_finish"].get("command"):
        e.append("After-run action needs a command")
    return e


def validate_settings(raw: dict) -> list[str]:
    e: list[str] = []
    try:
        ZoneInfo(str(raw.get("timezone", "Europe/Berlin")))
    except Exception:
        e.append(f"Unknown timezone '{raw.get('timezone')}' (e.g. Europe/Berlin)")
    for k in (raw.get("paths") or {}):
        if not re.match(r"^\w+$", str(k)):
            e.append(f"Folder alias '{k}': letters, digits and _ only")
    srv = raw.get("server") or {}
    _num(srv.get("port"), "Dashboard port", e, lo=1)
    g = raw.get("google") or {}
    _num(g.get("daily_upload_limit"), "Daily upload limit", e)
    return e


# ----------------------------------------------------------------- reads
def config_payload(cfg) -> dict:
    raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8")) or {}
    channels = {}
    for ch in cfg.channels.values():
        channels[ch.id] = {"file": ch.file.name, "data": ch.raw,
                           "yaml": ch.file.read_text(encoding="utf-8")}
    secret = None
    if cfg.client_secrets.exists():
        try:
            j = json.loads(cfg.client_secrets.read_text(encoding="utf-8"))
            kind = "installed" if "installed" in j else "web" if "web" in j else "?"
            secret = {"type": {"installed": "Desktop app", "web": "Web application"}.get(kind, kind),
                      "client_id": (j.get(kind) or {}).get("client_id", "")[:24] + "…"}
        except Exception:
            secret = {"type": "unreadable", "client_id": ""}
    return {"config": raw, "config_yaml": cfg.path.read_text(encoding="utf-8"), "config_file": str(cfg.path),
            "channels": channels, "client_secret": secret, "client_secret_path": str(cfg.client_secrets),
            "resolved_paths": {k: str(v) for k, v in cfg.paths.items()}}


# ---------------------------------------------------------------- writes
def _channels_dir(cfg) -> Path:
    return cfg.expand_path(cfg.raw.get("channels_dir", "./channels"))


def save_channel(cfg, data: dict | None = None, text: str | None = None, original_id: str | None = None) -> str:
    if text is not None:
        data = parse_yaml(text)
    errors = validate_channel(data)
    cid = data.get("id")
    if original_id and cid != original_id:
        errors.append("The channel ID cannot be changed (history is linked to it). Create a new channel instead.")
    if not original_id and cid in cfg.channels:
        errors.append(f"A channel with ID '{cid}' already exists")
    if errors:
        raise ValidationError(errors)
    path = cfg.channels[cid].file if original_id else _channels_dir(cfg) / f"{cid}.yaml"
    if not original_id and path.exists():
        raise ValidationError([f"File {path.name} already exists"])
    _write_validated(cfg, path, text if text is not None else dump(data))
    return cid


def channel_from_youtube(cfg, info: dict) -> tuple[str, bool]:
    """Connect-first: find the channel for this YouTube account or create it. Returns (id, created)."""
    from . import youtube
    if not info.get("channel_id"):
        raise ValidationError(["This Google account has no YouTube channel. Pick the channel (or brand account) in Google's account picker."])
    for ch in cfg.channels.values():
        known = ch.raw.get("youtube_channel_id") or (youtube.token_info(cfg, ch) or {}).get("channel_id")
        if known == info["channel_id"]:
            return ch.id, False  # already set up -> just reconnect it
    base = re.sub(r"[^a-z0-9_-]+", "-", (info.get("custom_url") or info.get("title") or "youtube").lower().lstrip("@")).strip("-_")[:40] or "youtube"
    cid, n = base, 2
    while cid in cfg.channels or (_channels_dir(cfg) / f"{cid}.yaml").exists():
        cid, n = f"{base}-{n}", n + 1
    # safe defaults: no folders and private uploads, so nothing goes public before it's configured
    save_channel(cfg, {"id": cid, "name": info.get("title") or cid, "handle": info.get("custom_url", ""),
                       "youtube_channel_id": info["channel_id"], "platform": "youtube", "enabled": True,
                       "require_approval": False, "sources": [], "schedule": {},
                       "upload": {"privacy": "private", "category_id": "20", "made_for_kids": False},
                       "metadata": {"title_template": "{stem}", "description_template": ""}})
    raw = _raw(cfg)
    if isinstance(raw.get("channels_enabled"), list) and cid not in raw["channels_enabled"]:
        raw["channels_enabled"].append(cid)  # this machine's allow-list would otherwise disable it
        _save_config_raw(cfg, raw)
    return cid, True


def delete_channel(cfg, cid: str):
    ch = cfg.channels[cid]
    _write_validated(cfg, ch.file, "", delete=True)


def _save_config_raw(cfg, raw: dict):
    errors = validate_settings(raw)
    ids = {c.stem for c in _channels_dir(cfg).glob("*.y*ml")} | set(cfg.channels)
    seen = set()
    for wf in raw.get("workflows") or []:
        errors += validate_workflow(wf, ids)
        if wf.get("id") in seen:
            errors.append(f"Duplicate workflow ID '{wf.get('id')}'")
        seen.add(wf.get("id"))
    if errors:
        raise ValidationError(errors)
    _write_validated(cfg, cfg.path, dump(raw))


def _raw(cfg) -> dict:
    return yaml.safe_load(cfg.path.read_text(encoding="utf-8")) or {}


def save_config_text(cfg, text: str):
    _save_config_raw(cfg, parse_yaml(text))


SETTINGS_KEYS = ("timezone", "dry_run", "paths", "server", "google", "channels_enabled")


def save_settings(cfg, data: dict):
    raw = _raw(cfg)
    for k in SETTINGS_KEYS:
        if k in data:
            if data[k] is None:
                raw.pop(k, None)
            else:
                raw[k] = data[k]
    _save_config_raw(cfg, raw)


def save_workflow(cfg, wf: dict, original_id: str | None):
    raw = _raw(cfg)
    wfs = raw.setdefault("workflows", []) or []
    raw["workflows"] = wfs
    if original_id:
        idx = next((i for i, w in enumerate(wfs) if w.get("id") == original_id), None)
        if idx is None:
            raise ValidationError([f"Workflow '{original_id}' not found"])
        wfs[idx] = wf
    else:
        if any(w.get("id") == wf.get("id") for w in wfs):
            raise ValidationError([f"A workflow with ID '{wf.get('id')}' already exists"])
        wfs.append(wf)
    _save_config_raw(cfg, raw)


def delete_workflow(cfg, wf_id: str):
    raw = _raw(cfg)
    raw["workflows"] = [w for w in raw.get("workflows") or [] if w.get("id") != wf_id]
    _save_config_raw(cfg, raw)


def save_client_secret(cfg, text: str):
    try:
        j = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValidationError([f"Not valid JSON: {e}"])
    if "installed" not in j and "web" not in j:
        raise ValidationError(["This does not look like an OAuth client file (expected an 'installed' section – "
                               "create the client as type 'Desktop app')."])
    cfg.client_secrets.parent.mkdir(parents=True, exist_ok=True)
    cfg.client_secrets.write_text(json.dumps(j, indent=2), encoding="utf-8")


# --------------------------------------------------------------- preview
SAMPLE_VARS = {"title": "Example clip title", "description": "Example clip description.",
               "tags": ["example"], "main": True}


def preview_channel(engine, data: dict) -> dict:
    """Render templates + next slots for an unsaved channel definition."""
    cfg = engine.cfg
    errors = validate_channel(data)
    try:
        ch = Channel(data, cfg, Path(f"{data.get('id') or 'new'}.yaml"))
    except (ConfigError, KeyError, TypeError) as e:
        return {"errors": errors + [str(e)]}
    sources, sample, src_used = [], None, {}
    for s in ch.sources:
        try:
            from .engine import list_files
            files = list_files(s["path"], s.get("patterns"), s.get("recursive", False))
        except OSError:
            files = []
        sources.append({"path": str(s["path"]), "exists": s["path"].is_dir(), "files": len(files)})
        if files and sample is None:
            sample, src_used = files[-1], s
    tz = cfg.tz
    try:
        if sample:
            vars = md.build_vars(ch, sample, src_used, tz)
        else:
            fname = "2026-11-26 20-01-33.mkv"
            vars = dict(ch.metadata.get("defaults") or {})
            vars.update(SAMPLE_VARS, filename=fname, stem=fname[:-4], ext="mkv", folder="recordings",
                        channel=ch.name, size_mb=1234.5)
            rec = datetime.now(tz)
            src0 = ch.sources[0] if ch.sources else {}
            if src0.get("filename_regex"):
                m = re.search(src0["filename_regex"], fname)
                if m:
                    g = {k: v for k, v in m.groupdict().items() if v is not None}
                    vars.update(g)
                    rec = md._date_from_groups(g, tz) or rec
            vars["recorded"] = vars["date"] = rec
        meta = md.resolve_meta(ch, dict(vars))
        counter = meta.get("counter")
        if counter:
            c = counter if isinstance(counter, dict) else {"name": counter}
            r = engine.db.one("SELECT value FROM counters WHERE channel_id=? AND name=?", (ch.id, c["name"]))
            vars[c.get("var", c["name"])] = (r["value"] + 1) if r else int(c.get("start", 1))
        taken = engine.taken_slots(ch.id) if ch.id in cfg.channels else []
        slots = planner.upcoming_slots(ch.schedule, tz, utcnow(), taken, 4)
        r = engine.render_item(ch, vars, slots[0] if slots else None)
    except Exception as e:
        return {"errors": errors + [f"Preview failed: {e}"], "sources": sources}
    return {"errors": errors, "sources": sources, "sample": sample.name if sample else None,
            "title": r["title"], "description": r["description"], "tags": r["tags"],
            "playlist_id": r["playlist_id"], "missing": r["missing"], "skip": r["skip"],
            "next_slots": [iso(s) for s in slots],
            "variables": sorted(k for k in vars if not k.startswith("_"))}
