"""Local web dashboard + JSON API (stdlib only)."""

import html
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import demo, planner, store, tiktok, youtube
from . import metadata as md
from .db import iso, parse_iso, utcnow
from .engine import Engine

WEB = (Path(__file__).parent / "web").resolve()
TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".woff2": "font/woff2", ".svg": "image/svg+xml",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".txt": "text/plain; charset=utf-8"}


def static_file(url_path: str) -> tuple[bytes, str] | None:
    """Serve files from web/ only (no path traversal)."""
    rel = "index.html" if url_path in ("/", "") else url_path.lstrip("/")
    f = (WEB / rel).resolve()
    if not f.is_relative_to(WEB) or not f.is_file() or f.suffix.lower() not in TYPES:
        return None
    return f.read_bytes(), TYPES[f.suffix.lower()]


CLIP_TYPES = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".png": "image/png", ".json": "application/json",
              ".md": "text/plain; charset=utf-8", ".log": "text/plain; charset=utf-8"}
PLAYABLE = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/mp4"}  # what a browser <video> plays


def clip_roots(cfg) -> list[Path]:
    """Output folders of command steps (the clipper). Each subfolder = one processed recording."""
    roots = []
    for wf in cfg.workflows.values():
        for s in wf.get("steps", []):
            if s.get("type") == "command" and s.get("output_dir"):
                p = cfg.expand_path(s["output_dir"])
                if p not in roots:
                    roots.append(p)
    return roots


def clips_payload(e: Engine) -> dict:
    """Clipper results per recording: kept clips (+ sidecar), the clipper's own summary, run state."""
    items = {r["source_path"]: r["id"] for r in e.db.q("SELECT id, source_path FROM items")}
    failed = {Path(r["path"]).stem: r["output"] for r in e.db.q("SELECT path, output FROM processed WHERE status='failed'")}

    def read(p: Path, limit: int = 20000):
        try:
            return p.read_text(encoding="utf-8", errors="replace")[:limit] if p.is_file() else None
        except OSError:
            return None

    runs = []
    for ri, root in enumerate(clip_roots(e.cfg)):
        if not root.is_dir():
            continue
        dirs = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")),
                      key=lambda d: d.stat().st_mtime, reverse=True)[:60]
        for d in dirs:
            base = f"/clipfile/{ri}/{quote(d.name)}/"
            clips = []
            for f in sorted(d.glob("*.mp4")):
                meta = read(f.with_suffix(".json"))
                try:
                    meta = json.loads(meta) if meta else None
                except ValueError:
                    meta = None
                clips.append({"name": f.name, "url": base + quote(f.name), "size": f.stat().st_size,
                              "meta": meta, "item_id": items.get(str(f))})
            summary = read(d / "_summary.json")
            try:
                summary = json.loads(summary) if summary else None
            except ValueError:
                summary = None
            md_text = read(d / "_summary.md")
            log = (d / "_claude.log").is_file()
            state = "done" if md_text else "failed" if d.name in failed else "running" if log else "waiting"
            runs.append({"name": d.name, "base": base, "mtime": iso(datetime.fromtimestamp(d.stat().st_mtime).astimezone()),
                         "state": state, "error": failed.get(d.name) if state == "failed" else None,
                         "clips": clips, "summary": summary, "summary_md": md_text, "log": log,
                         "sheets": sorted(p.name for p in (d / "_work").glob("*.jpg")) if (d / "_work").is_dir() else []})
    return {"runs": runs}


def tiktok_payload(e: Engine) -> dict:
    """Clips approved on a YouTube channel, with their TikTok caption, for posting by hand."""
    roots = [r.resolve() for r in clip_roots(e.cfg)]
    auto = {r["source_path"] for r in e.db.q("SELECT source_path FROM items WHERE video_id LIKE 'tiktok-%' AND dry_run=0")}
    done = {k[len("tiktok_done:"):]: v for k, v in
            ((r["key"], json.loads(r["value"])) for r in e.db.q("SELECT key, value FROM settings WHERE key LIKE 'tiktok_done:%'"))}
    clips, seen = [], set()
    for it in e.db.q("SELECT id, channel_id, source_path, moved_to, title, description, publish_at FROM items "
                     "WHERE status IN ('planned','uploading','scheduled') ORDER BY COALESCE(publish_at, created_at) DESC"):
        ch = e.cfg.channels.get(it["channel_id"])
        f = Path(it["moved_to"] or it["source_path"])
        if not ch or ch.platform == "tiktok" or it["source_path"] in seen or \
                not any(f.resolve().is_relative_to(r) for r in roots):
            continue
        seen.add(it["source_path"])
        side = md.find_sidecar(f)
        try:
            meta = json.loads(side.read_text(encoding="utf-8")) if side else {}
        except (OSError, ValueError):
            meta = {}
        caption = meta.get("tiktok_description")
        if not caption:  # clips from before the clipper wrote TikTok captions
            caption = re.sub(r"\s*#shorts\b", "", f"{it['title']}\n\n{it['description'] or ''}", flags=re.I).strip()
        clips.append({"id": it["id"], "title": it["title"], "file": f.name, "exists": f.is_file(),
                      "caption": caption, "generated": not meta.get("tiktok_description"),
                      "publish_at": it["publish_at"], "done_at": done.get(str(it["id"])),
                      "auto": it["source_path"] in auto})
    return {"clips": clips}


_thumb_cache: dict[str, tuple[float, str | None]] = {}


def thumb_for(e: Engine, item_id: int, source_path: str) -> str | None:
    """Real thumbnail for an item: image next to the video, else a frame grabbed by ffmpeg.
    Cached for 60 s so NAS shares aren't hit on every dashboard refresh."""
    import time
    from . import metadata as md
    hit = _thumb_cache.get(source_path)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        t = md.find_thumbnail(Path(source_path))
    except OSError:
        t = None
    if not t and e.frame_path(item_id).exists():
        t = e.frame_path(item_id)
    _thumb_cache[source_path] = (time.time(), str(t) if t else None)
    return _thumb_cache[source_path][1]


def thumb_version(path: str) -> int:
    """Changes whenever the image changes -> lets the browser cache /thumb URLs safely."""
    try:
        st = Path(path).stat()
        return int(st.st_mtime) ^ st.st_size
    except OSError:
        return 0


def _files(folder: Path, src: dict) -> list[dict]:
    from .engine import list_files
    try:
        fs = list_files(folder, src.get("patterns"))[-200:]
        return [{"path": str(f), "name": f.name, "size": (st := f.stat()).st_size, "mtime": iso(datetime.fromtimestamp(st.st_mtime).astimezone())}
                for f in reversed(fs)]
    except OSError:
        return []


def folder_state(s: dict) -> dict:
    """Files currently in a source folder (and its move_to folder) for the channel's Folder tab."""
    mv = s.get("move_to")
    return {"path": str(s["path"]), "ok": s["path"].is_dir(), "move_to": str(mv) if mv else None,
            "settle_seconds": s.get("settle_seconds"), "files": _files(s["path"], s),
            "moved": _files(mv, s) if mv else []}


def build_state(e: Engine) -> dict:
    cfg, now = e.cfg, utcnow()
    counts = {}
    for r in e.db.q("SELECT channel_id, status, COUNT(*) c FROM items GROUP BY channel_id, status"):
        counts.setdefault(r["channel_id"], {})[r["status"]] = r["c"]
    channels = []
    for ch in cfg.channels.values():
        try:
            nxt = [iso(s) for s in planner.upcoming_slots(ch.schedule, cfg.tz, now, e.taken_slots(ch.id), 3)]
        except Exception:
            nxt = []
        channels.append({
            "id": ch.id, "name": ch.name, "handle": ch.handle, "platform": ch.platform,
            "enabled": ch.enabled, "paused": e.paused(ch.id), "dry_run": ch.is_dry_run(cfg),
            **({"authorized": tiktok.profile_dir(cfg, ch).is_dir(), "auth_info": None} if ch.platform == "tiktok" else
               {"authorized": youtube.token_file(cfg, ch).exists(), "auth_info": youtube.token_info(cfg, ch)}),
            "require_approval": ch.require_approval, "privacy": ch.upload.get("privacy") or "public",
            "sources": [folder_state(s) for s in ch.sources],
            "schedule": ch.schedule, "next_slots": nxt, "counts": counts.get(ch.id, {}),
        })
    workflows = []
    for wf in cfg.workflows.values():
        workflows.append({
            "id": wf["id"], "name": wf["name"], "enabled": wf.get("enabled", True),
            "at": wf.get("at"), "days": wf.get("days"), "every_minutes": wf.get("every_minutes"),
            "steps": [{"type": s.get("type"), "name": s.get("name")} for s in wf["steps"]],
            "running": wf["id"] in e.running, "last": e.last_run(wf["id"]), "next": iso(e.due_time(wf)),
            "watch": ({"paths": wf["watch"].get("paths"), **{k: v for k, v in e.watch_status.get(wf["id"], {}).items()
                                                            if k != "seen"}} if wf.get("watch") else None),
            "on_finish": (wf.get("on_finish") or {}).get("command"),
        })
    items = e.db.q("SELECT id,channel_id,source_path,status,title,description,tags,playlist_id,publish_at,video_id,"
                   "error,attempts,progress,dry_run,edited,created_at,uploaded_at,moved_to,vars FROM items "
                   "WHERE status NOT IN ('ignored') ORDER BY COALESCE(publish_at, created_at) DESC LIMIT 500")
    for it in items:
        if not it["publish_at"]:
            # shortcut: uses the channel's current privacy, not the one at upload time; store it per item if that matters
            ch = cfg.channels.get(it["channel_id"])
            it["privacy"] = (ch.upload.get("privacy") if ch else None) or "public"
        if it["status"] == "scheduled" and it["publish_at"] and parse_iso(it["publish_at"]) <= now:
            it["status"] = "published"
        elif it["status"] == "scheduled" and not it["publish_at"]:
            # no release time: public is live now, private/unlisted stays that way until someone acts
            it["status"] = "published" if it["privacy"] == "public" else "private"
        it["tags"] = json.loads(it["tags"] or "[]")
        it["vars"] = json.loads(it["vars"] or "{}")
        it["file"] = Path(it["source_path"]).name
        it["video"] = f"/video/{it['id']}" if Path(it["source_path"]).suffix.lower() in PLAYABLE else None
        local = it["status"] != "skipped" and thumb_for(e, it["id"], it["moved_to"] or it["source_path"])
        it["thumb"] = (f"/thumb/{it['id']}?v={thumb_version(local)}" if local else
                       f"https://i.ytimg.com/vi/{it['video_id']}/mqdefault.jpg" if it["video_id"] and not it["dry_run"]
                       and not it["video_id"].startswith("tiktok-") else None)
    return {
        "now": iso(now), "timezone": cfg.timezone, "dry_run": cfg.dry_run,
        "restart_required": (cfg.host, cfg.port) != getattr(e, "bound", (cfg.host, cfg.port)),
        "quota": {"uploads_24h": e.uploads_last_24h(), "limit": cfg.daily_upload_limit},
        "busy": e.busy(), "on_finish_disabled": e.db.get_setting("on_finish_disabled", False),
        "demo": {"loaded": demo.is_loaded(e), "live": bool(getattr(e, "_demo_live", False))},
        "clipper": bool(clip_roots(cfg)),
        "channels": channels, "workflows": workflows, "items": items,
        "recordings": e.db.q("SELECT step_key,path,status,ts,output FROM processed WHERE output!='baseline' "
                             "ORDER BY ts DESC LIMIT 50"),
        "runs": e.db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 40"),
        "events": e.db.q("SELECT * FROM events ORDER BY id DESC LIMIT 300"),
    }


def _page(title: str, msg: str, ok: bool, goto: str = "") -> bytes:
    """goto: dashboard route (#/...) the opener window switches to before this popup closes."""
    g = json.dumps(goto)
    return f"""<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title>
<link rel="stylesheet" href="/app.css"><body class="plain"><div class="notice {'ok' if ok else 'bad'}">
<h1>{html.escape(title)}</h1><p>{html.escape(msg)}</p><p><a href="/{html.escape(goto)}">Back to the dashboard</a></p></div>
<script>setTimeout(()=>{{ if (window.opener) {{ if ({g}) window.opener.location.hash = {g}; window.close(); }} }}, 2500)</script>""".encode()


def make_handler(engine: Engine):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send_file(self, f: Path, ctype: str, download: bool = False):
            """Stream a file with HTTP Range support (video seeking), 1 MB at a time."""
            size = f.stat().st_size
            start, end, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
            if m and (m[1] or m[2]):
                start, end = (int(m[1]), int(m[2]) if m[2] else size - 1) if m[1] else (max(0, size - int(m[2])), size - 1)
                end, code = min(end, size - 1), 206
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            if download:
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(f.name)}")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with f.open("rb") as fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0 and (chunk := fh.read(min(1 << 20, left))):
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # player seeked away or closed the page

        def _send(self, code: int, body, ctype="application/json", cache: str = "no-store"):
            data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            if not u.path.startswith(("/api/", "/oauth/", "/thumb/", "/clipfile/", "/video/")):
                hit = static_file(u.path)
                if not hit:
                    return self._send(404, {"error": "not found"})
                return self._send(200, *hit, cache="max-age=604800, immutable" if u.path.startswith("/fonts/") else "no-cache")
            if u.path.startswith("/clipfile/"):  # only files inside a clipper output folder
                idx, _, rel = unquote(u.path[len("/clipfile/"):]).partition("/")
                roots = clip_roots(engine.cfg)
                if not idx.isdigit() or int(idx) >= len(roots):
                    return self._send(404, {"error": "not found"})
                root = roots[int(idx)].resolve()
                f = (root / rel).resolve()
                if not f.is_relative_to(root) or not f.is_file() or f.suffix.lower() not in CLIP_TYPES:
                    return self._send(404, {"error": "not found"})
                return self._send_file(f, CLIP_TYPES[f.suffix.lower()])
            if u.path.startswith("/video/"):  # an item's own file, for watching it before approving
                row = engine.db.one("SELECT source_path, moved_to FROM items WHERE id=?", (int(u.path[7:]),)) \
                    if u.path[7:].isdigit() else None
                f = row and Path(row["moved_to"] or row["source_path"])
                if not f or not f.is_file() or f.suffix.lower() not in PLAYABLE:
                    return self._send(404, {"error": "not found"})
                return self._send_file(f, PLAYABLE[f.suffix.lower()], download=u.query == "dl=1")
            if u.path.startswith("/thumb/"):
                row = engine.db.one("SELECT source_path, moved_to FROM items WHERE id=?", (int(u.path[7:] or 0),)) \
                    if u.path[7:].isdigit() else None
                t = thumb_for(engine, int(u.path[7:]), row["moved_to"] or row["source_path"]) if row else None
                if not t:
                    return self._send(404, {"error": "no thumbnail"})
                return self._send(200, Path(t).read_bytes(), TYPES.get(Path(t).suffix.lower(), "image/jpeg"),
                                  cache="private, max-age=86400, immutable")  # URL carries ?v=<version>
            if u.path == "/api/state":
                return self._send(200, build_state(engine))
            if u.path == "/api/tiktok":
                return self._send(200, tiktok_payload(engine))
            if u.path == "/api/clips":
                return self._send(200, clips_payload(engine))
            if u.path == "/api/config":
                return self._send(200, store.config_payload(engine.cfg))
            if u.path == "/oauth/callback":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if q.get("error"):
                    return self._send(400, _page("Login cancelled", q["error"], False), "text/html; charset=utf-8")
                try:
                    ch_id, creds = youtube.finish_web_auth(engine.cfg, q.get("state", ""), q.get("code", ""))
                    if ch_id is None:  # connect-first: create the channel from the account
                        info = youtube.fetch_info(creds)
                        ch_id, created = store.channel_from_youtube(engine.cfg, info)
                        ch = engine.cfg.channels[ch_id]
                        youtube.save_credentials(engine.cfg, ch, creds, info)
                        engine.log("info", ch_id, f"{'Added' if created else 'Reconnected'} YouTube channel {info.get('title')} ({info.get('custom_url')})")
                        msg = (f"“{info.get('title')}” was added. Next: choose its source folders and release times."
                               if created else f"“{info.get('title')}” was already set up as {ch.name}, so it was reconnected.")
                        return self._send(200, _page("Channel added" if created else "Channel reconnected", msg, True,
                                                     f"#/channel/{ch_id}/settings" if created else f"#/channel/{ch_id}"),
                                          "text/html; charset=utf-8")
                    ch = engine.cfg.channels[ch_id]
                    info = youtube.save_credentials(engine.cfg, ch, creds)
                    msg = f"{ch.name} is now connected to the YouTube channel “{info.get('title')}” ({info.get('custom_url')})."
                    if ch.handle and info.get("custom_url", "").lower() != ch.handle.lower():
                        msg += f" Warning: expected {ch.handle} – if this is the wrong channel, connect again and pick the right one."
                    engine.log("info", ch_id, f"Connected to YouTube channel {info.get('title')} ({info.get('custom_url')})")
                    return self._send(200, _page("Channel connected", msg, True), "text/html; charset=utf-8")
                except Exception as ex:
                    return self._send(400, _page("Login failed", str(ex), False), "text/html; charset=utf-8")
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.headers.get("X-Requested-With") != "nightshift":  # CSRF guard
                return self._send(403, {"error": "forbidden"})
            parts = urlparse(self.path).path.strip("/").split("/")
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            try:
                return self._send(200, self.route(parts, body))
            except store.ValidationError as ex:
                return self._send(422, {"error": str(ex), "errors": ex.errors})
            except KeyError as ex:
                return self._send(404, {"error": f"not found: {ex}"})
            except Exception as ex:
                return self._send(400, {"error": str(ex)})

        def route(self, parts, body):
            e, cfg = engine, engine.cfg
            match parts:
                case ["api", "tiktok", item_id, "done"]:
                    key = f"tiktok_done:{int(item_id)}"
                    if body.get("done"):
                        e.db.set_setting(key, iso(utcnow()))
                    else:
                        e.db.x("DELETE FROM settings WHERE key=?", (key,))
                    return {"ok": True}
                # ---- workflows
                case ["api", "workflows", "save"]:
                    store.save_workflow(cfg, body["data"], body.get("original_id"))
                    e.log("info", "config", f"Workflow '{body['data'].get('id')}' saved")
                    return {"ok": True}
                case ["api", "workflows", wf_id, "run"]:
                    cfg.workflows[wf_id]
                    return {"started": e.start_workflow(wf_id, "manual")}
                case ["api", "workflows", wf_id, "delete"]:
                    store.delete_workflow(cfg, wf_id)
                    e.log("info", "config", f"Workflow '{wf_id}' deleted")
                    return {"ok": True}
                # ---- channels
                case ["api", "channels", "preview"]:
                    return store.preview_channel(e, body.get("data") or {})
                case ["api", "channels", "create"]:
                    cid = store.save_channel(cfg, body.get("data"), body.get("yaml"))
                    e.log("info", "config", f"Channel '{cid}' created")
                    return {"ok": True, "id": cid}
                case ["api", "channels", ch_id, "save"]:
                    cfg.channels[ch_id]
                    store.save_channel(cfg, body.get("data"), body.get("yaml"), original_id=ch_id)
                    e.log("info", "config", f"Channel '{ch_id}' saved")
                    return {"ok": True}
                case ["api", "channels", ch_id, "delete"]:
                    store.delete_channel(cfg, ch_id)
                    e.log("info", "config", f"Channel '{ch_id}' deleted (history kept, file backed up)")
                    return {"ok": True}
                case ["api", "channels", ch_id, "pause"]:
                    cfg.channels[ch_id]
                    e.db.set_setting(f"paused:{ch_id}", bool(body.get("paused", True)))
                    e.log("info", ch_id, "Paused" if body.get("paused", True) else "Resumed")
                    return {"ok": True}
                case ["api", "channels", ch_id, "scan"]:
                    return {"new": e.scan_channel(cfg.channels[ch_id])}
                case ["api", "channels", ch_id, "auth"]:
                    host = (self.headers.get("Host") or "").split(":")[0]
                    if host not in ("localhost", "127.0.0.1"):
                        raise ValueError("Google only allows the login from http://localhost. Open the dashboard via "
                                         f"http://localhost:{cfg.port} (from another PC: ssh -L {cfg.port}:localhost:{cfg.port} <server>).")
                    # "_new": connect first, the channel is created from the account afterwards
                    ch = None if ch_id == "_new" else cfg.channels[ch_id]
                    url = youtube.start_web_auth(cfg, ch, f"http://{self.headers['Host']}/oauth/callback")
                    return {"url": url}
                case ["api", "channels", ch_id, "playlists"]:
                    return youtube.list_playlists(cfg, cfg.channels[ch_id])
                case ["api", "channels", ch_id, "disconnect"]:
                    ch = cfg.channels[ch_id]
                    for f in (youtube.token_file(cfg, ch), youtube.token_file(cfg, ch).with_suffix(".info.json")):
                        f.unlink(missing_ok=True)
                    e.log("info", ch_id, "YouTube connection removed")
                    return {"ok": True}
                # ---- items
                case ["api", "items", item_id, action]:
                    item = e.db.one("SELECT * FROM items WHERE id=?", (int(item_id),))
                    if not item:
                        raise KeyError(item_id)
                    return self.item_action(item, action, body)
                case ["api", "recordings", "retry"]:
                    e.db.x("DELETE FROM processed WHERE step_key=? AND path=?", (body["step_key"], body["path"]))
                    wf_id = body["step_key"].split(":")[0]
                    e.log("info", f"wf:{wf_id}", f"Retry requested for {Path(body['path']).name}")
                    return {"started": wf_id in cfg.workflows and e.start_workflow(wf_id, "manual: retry")}
                # ---- settings
                case ["api", "settings", "save"]:
                    store.save_settings(cfg, body["data"])
                    e.log("info", "config", "Settings saved")
                    return {"ok": True}
                case ["api", "config", "raw"]:
                    store.save_config_text(cfg, body["yaml"])
                    e.log("info", "config", "config.yaml saved (raw editor)")
                    return {"ok": True}
                case ["api", "google", "client_secret"]:
                    store.save_client_secret(cfg, body["json"])
                    e.log("info", "config", "OAuth client file saved")
                    return {"ok": True}
                case ["api", "demo", action]:
                    if action == "seed":
                        return demo.seed(e)
                    if action == "live":
                        return {"started": demo.live(e)}
                    if action == "clear":
                        demo.clear(e)
                        return {"ok": True}
                    raise KeyError(action)
                case ["api", "on_finish"]:
                    e.db.set_setting("on_finish_disabled", not bool(body.get("enabled", True)))
                    e.log("info", "engine", f"After-run actions {'enabled' if body.get('enabled', True) else 'disabled'}")
                    return {"ok": True}
                case ["api", "reload"]:
                    cfg.reload()
                    e.log("info", "engine", "Config reloaded")
                    return {"ok": True}
            raise KeyError("/".join(parts))

        def item_action(self, item, action, body):
            e, iid = engine, item["id"]
            if action == "approve" and item["status"] in ("review", "failed"):
                e.db.update_item(iid, status="planned", error=None, attempts=0)
            elif action == "retry" and item["status"] in ("failed", "skipped", "ignored"):
                e.db.update_item(iid, status="planned", error=None, attempts=0)
                e.replan(e.db.one("SELECT * FROM items WHERE id=?", (iid,)))
            elif action == "hold" and item["status"] in ("planned", "failed"):
                e.db.update_item(iid, status="review")
            elif action == "skip" and item["status"] in ("review", "planned", "failed"):
                e.db.update_item(iid, status="skipped")
            elif action == "replan" and item["status"] in ("review", "planned"):
                e.replan(item)
            elif action == "edit" and item["status"] in ("review", "planned", "failed"):
                fields = {"edited": 1}
                for k in ("title", "description", "playlist_id"):
                    if k in body:
                        fields[k] = body[k]
                if "tags" in body:
                    fields["tags"] = [t.strip() for t in body["tags"].split(",") if t.strip()]
                if body.get("publish_at"):
                    local = datetime.fromisoformat(body["publish_at"])
                    fields["publish_at"] = iso(local if local.tzinfo else local.replace(tzinfo=e.cfg.tz))
                e.db.update_item(iid, **fields)
            elif action == "reschedule" and item["status"] == "scheduled" and item["video_id"] and body.get("publish_at"):
                local = datetime.fromisoformat(body["publish_at"])
                e.reschedule(item, local if local.tzinfo else local.replace(tzinfo=e.cfg.tz))
            else:
                raise ValueError(f"'{action}' is not possible while the item is {item['status']}")
            e.log("info", item["channel_id"], f"Item #{iid}: {action}")
            return {"ok": True}

    return H


def serve(engine: Engine):
    threading.Thread(target=engine.loop, daemon=True).start()
    engine.bound = (engine.cfg.host, engine.cfg.port)
    httpd = ThreadingHTTPServer(engine.bound, make_handler(engine))
    print(f"Nightshift dashboard: http://{'localhost' if engine.cfg.host in ('127.0.0.1', '0.0.0.0') else engine.cfg.host}:{engine.cfg.port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        httpd.server_close()
