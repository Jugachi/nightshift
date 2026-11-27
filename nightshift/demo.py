"""Demo data for test mode: every status / channel state / workflow state, plus a short live simulation.

Everything created here is recorded in the setting "demo" so `clear()` removes exactly that again.
Only available while dry_run (test mode) is on.
"""

import json
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import store
from .db import iso, utcnow

DEMO_CHANNELS = {
    "demo-clips": {"name": "Demo Clips", "handle": "@DemoClips"},
    "demo-vods": {"name": "Demo VODs", "handle": "@DemoVods"},
    "demo-shorts": {"name": "Demo Shorts", "handle": "@DemoShorts"},
    "demo-paused": {"name": "Demo · Paused channel", "handle": "@DemoPaused"},
    "demo-disabled": {"name": "Demo · Disabled channel", "handle": "@DemoDisabled", "enabled": False},
    "demo-unconnected": {"name": "Demo · Not connected", "handle": "@DemoLive", "dry_run": False},
}


ASSETS = Path(__file__).parent / "demo_assets"   # 5 picture thumbnails, drawn by tools/make_demo_thumbs.py
_thumb_n = 0


def _thumb(video: Path):
    """Copy the next demo picture next to the video (round-robin), like a clipper would."""
    global _thumb_n
    pics = sorted(ASSETS.glob("thumb-*.png"))
    if pics:
        shutil.copyfile(pics[_thumb_n % len(pics)], video.with_suffix(".png"))
        _thumb_n += 1


def _state(e) -> dict:
    return e.db.get_setting("demo", None) or {}


def is_loaded(e) -> bool:
    return bool(_state(e))


def seed(e) -> dict:
    if not e.cfg.dry_run:
        raise ValueError("Demo data is only available in test mode.")
    if is_loaded(e):
        clear(e)
    cfg, db, tz = e.cfg, e.db, e.cfg.tz
    root = cfg.data_dir / "demo"
    root.mkdir(parents=True, exist_ok=True)
    global _thumb_n
    _thumb_n = 0
    st = {"items": [], "runs": [], "events": [], "channels": [], "workflows": [], "tokens": [], "settings": [], "processed": []}

    # ---- channels in every state -------------------------------------------------------------
    for cid, extra in DEMO_CHANNELS.items():
        (root / cid).mkdir(exist_ok=True)
        data = {"id": cid, **extra, "sources": [{"path": str(root / cid), "patterns": ["*.mp4"]}],
                "schedule": {"slots": ["16:00"]}, "metadata": {"title_template": "{stem}"}}
        if cid not in cfg.channels:
            store.save_channel(cfg, data)
            st["channels"].append(cid)
    db.set_setting("paused:demo-paused", True)
    st["settings"].append("paused:demo-paused")
    # a "connected" channel (fake token, refused by youtube.client)
    if "demo-vods" in cfg.channels:
        ch = cfg.channels["demo-vods"]
        tf = cfg.tokens_dir / f"{ch.token}.json"
        if not tf.exists():
            cfg.tokens_dir.mkdir(parents=True, exist_ok=True)
            tf.write_text(json.dumps({"demo": True}), encoding="utf-8")
            tf.with_suffix(".info.json").write_text(json.dumps({"demo": True, "title": ch.name, "custom_url": ch.handle,
                                                                "channel_id": "UC-demo"}), encoding="utf-8")
            st["tokens"].append(ch.token)

    # ---- workflows: folder trigger (used by the live demo), disabled one with an after-run command
    watch = root / "watch"
    watch.mkdir(exist_ok=True)
    demo_wfs = [
        {"id": "demo-watch", "name": "Demo · Clip new recordings", "watch": {"paths": [str(watch)], "patterns": ["*.mkv"],
                                                                            "settle_seconds": 8, "poll_seconds": 3},
         "steps": [{"type": "command", "name": "Demo clipper", "watch": str(watch), "patterns": ["*.mkv"], "settle_seconds": 8,
                    "command": [sys.executable, "-c", "import time; time.sleep(10); print('demo clipper: 3 clips created')"]}]},
        {"id": "demo-disabled", "name": "Demo · Disabled workflow", "enabled": False, "at": ["03:00"],
         "steps": [{"type": "scan"}], "on_finish": {"command": "echo shutdown would happen here", "delay_seconds": 60}},
    ]
    st["config_text"] = cfg.path.read_text(encoding="utf-8")
    for wf in demo_wfs:
        if wf["id"] not in cfg.workflows:
            store.save_workflow(cfg, wf, None)
            st["workflows"].append(wf["id"])

    # ---- videos in every status ------------------------------------------------------------
    clips, vods, main = "demo-clips", "demo-vods", "demo-shorts"
    today = datetime.now(tz).date()

    def at(day: int, hm: str):
        h, m = map(int, hm.split(":"))
        return datetime.combine(today + timedelta(days=day), datetime.min.time(), tzinfo=tz).replace(hour=h, minute=m)

    n = 0

    def add(ch, title, status, when=None, thumb=False, **kw):
        nonlocal n
        n += 1
        f = root / f"demo-{n:02d}.mp4"
        f.write_bytes(b"\0" * 1024)
        if thumb:
            _thumb(f)
        uploaded = status == "scheduled"
        row = {"channel_id": ch, "source_path": str(f), "file_size": 1024, "status": status, "title": title,
               "description": kw.get("description", f"Demo description for “{title}”."),
               "tags": json.dumps(kw.get("tags", ["demo", "gaming"])), "playlist_id": kw.get("playlist"),
               "vars": json.dumps({"title": title, "filename": f.name, "game": "Demo Game", "demo": True}),
               "publish_at": iso(when) if when else None,
               "video_id": f"DRYRUN-demo{n:04d}" if uploaded else None, "error": kw.get("error"),
               "edited": int(kw.get("edited", False)), "attempts": kw.get("attempts", 0), "progress": 1 if uploaded else 0,
               "dry_run": 1, "created_at": iso(utcnow() - timedelta(days=2)), "updated_at": iso(utcnow()),
               "uploaded_at": iso(utcnow() - timedelta(hours=30)) if uploaded else None}
        cols = ",".join(row)
        st["items"].append(db.x(f"INSERT INTO items({cols}) VALUES({','.join('?' * len(row))})", tuple(row.values())))

    # published (scheduled + time in the past)
    add(clips, "Tank pulled the whole dungeon", "scheduled", at(-6, "17:00"), thumb=True)
    add(vods, "Demo Game - Part 12 | Stream VOD", "scheduled", at(-4, "18:00"))
    add(main, "Clutch heal at 1% #shorts", "scheduled", at(-3, "19:30"), thumb=True)
    add(clips, "Healer diff? No, tank diff.", "scheduled", at(-2, "17:00"))
    add(vods, "Demo Game - Part 13 | Stream VOD", "scheduled", at(-1, "18:00"), thumb=True)
    # failures
    add(clips, "When the boss enrages early", "failed", at(-1, "19:00"), attempts=3,
        error="Upload failed (3/3): <HttpError 503 \"Backend Error\">")
    add(main, "Wipe compilation #shorts", "planned", at(1, "19:30"), thumb=True,
        error="Quota exceeded: The request cannot be completed because you have exceeded your quota.")
    add("demo-unconnected", "Live channel test upload", "failed", at(2, "16:00"), attempts=3,
        error="Channel 'demo-unconnected' not authorized. Connect it on the YouTube connection tab.")
    # today / next days
    add(clips, "Savage clear on the first try", "scheduled", at(0, "17:00"), thumb=True)
    add(vods, "Demo Game - Part 14 | Stream VOD", "scheduled", at(0, "18:00"))
    add(main, "Best moment of {topic} #shorts", "review", at(0, "19:30"), error="Unfilled placeholders: topic")
    add(clips, "Glamour reveal gone wrong", "planned", at(1, "17:00"), thumb=True)
    add(vods, "Demo Game - Part 15 | Stream VOD (edited by hand)", "planned", at(1, "18:00"), edited=True)
    add(clips, "Waiting for your approval", "review", at(2, "17:00"))
    add(vods, "Demo Game - Part 16 | Stream VOD", "planned", at(2, "18:00"), thumb=True)
    add(clips, "Mount farm luck", "scheduled", at(4, "19:00"))
    add(vods, "Demo Game - Part 17 | Stream VOD", "planned", at(5, "18:00"))
    # no date yet / skipped
    add(clips, "Clip without a release date", "review", None, error="Unfilled placeholders: title")
    add(main, "Not short-worthy clip", "skipped", None)

    # ---- workflow runs, clipper results, log ------------------------------------------------
    now = utcnow()
    wf_ids = [w for w in cfg.workflows if not w.startswith("demo-")] or ["demo-watch"]
    runs = [(wf_ids[0], "schedule", now - timedelta(hours=10), "ok", "Create clips: 1 file(s) processed | Detect new videos: 4 new item(s) | Upload & schedule: 4 uploaded"),
            (wf_ids[-1] if len(wf_ids) > 1 else wf_ids[0], "schedule", now - timedelta(hours=3), "error", "scan: 0 new item(s) | upload: ERROR Quota exceeded"),
            ("demo-watch", "watch: 2026-11-26 20-01-12.mkv", now - timedelta(hours=26), "ok", "Demo clipper: 1 file(s) processed")]
    for wf, trig, t, s, summ in runs:
        st["runs"].append(db.x("INSERT INTO runs(workflow_id,trigger,started_at,finished_at,status,summary) VALUES(?,?,?,?,?,?)",
                               (wf, trig, iso(t), iso(t + timedelta(minutes=4)), s, summ)))
    for name, status, out in [("2026-11-26 20-01-12.mkv", "ok", "created 3 clips\nwrote sidecar json files"),
                              ("2026-11-25 19-58-40.mkv", "failed", "Traceback (most recent call last):\n  File \"clipper.py\", line 88, in cut\nRuntimeError: ffmpeg exited with code 1 (Invalid data found when processing input)")]:
        key = "demo-watch:0"
        db.x("INSERT OR REPLACE INTO processed(step_key,path,size,ts,status,output) VALUES(?,?,?,?,?,?)",
             (key, str(watch / name), 1024, iso(now - timedelta(hours=20)), status, out))
        st["processed"].append([key, str(watch / name)])
    for lvl, scope, msg in [("info", clips, "Planned 'Glamour reveal gone wrong' for Sat 28.11 17:00"),
                            ("warn", "upload", f"Daily upload limit ({cfg.daily_upload_limit}) reached, rest waits"),
                            ("error", main, "YouTube quota exceeded - stopping uploads until next run"),
                            ("warn", vods, "Source folder not reachable: //nas/streams/vods"),
                            ("info", "engine", "Demo data loaded")]:
        st["events"].append(db.x("INSERT INTO events(ts,level,scope,message) VALUES(?,?,?,?)", (iso(utcnow()), lvl, scope, msg)))

    db.set_setting("demo", st)
    return {"items": len(st["items"]), "channels": len(st["channels"]), "workflows": len(st["workflows"])}


def live(e) -> bool:
    """~1 minute of real activity: a file being written (folder trigger waits), then the workflow runs,
    and in parallel an upload progresses from 0 to 100 %."""
    if not e.cfg.dry_run:
        raise ValueError("Demo data is only available in test mode.")
    if not is_loaded(e):
        seed(e)
    if getattr(e, "_demo_live", False):
        return False
    e._demo_live = True
    watch = e.cfg.data_dir / "demo" / "watch"

    def writer():
        f = watch / f"{datetime.now(e.cfg.tz):%Y-%m-%d %H-%M-%S}.mkv"
        with open(f, "wb") as fh:  # held open like OBS while recording
            for _ in range(12):
                fh.write(b"\0" * 50_000)
                fh.flush()
                time.sleep(2)

    def uploader():
        st = _state(e)
        ch = "demo-clips"
        src = e.cfg.data_dir / "demo" / "demo-live.mp4"
        src.write_bytes(b"\0" * 1024)
        _thumb(src)
        pub = iso(utcnow() + timedelta(days=3))
        iid = e.db.x("INSERT INTO items(channel_id,source_path,file_size,status,title,description,tags,vars,publish_at,dry_run,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     (ch, str(src), 1024, "uploading", "Live demo: this upload is in progress", "Demo upload", "[]",
                      json.dumps({"demo": True}), pub, 1, iso(utcnow()), iso(utcnow())))
        st.setdefault("items", []).append(iid)
        e.db.set_setting("demo", st)
        e.log("info", ch, "[DRY-RUN] Uploading 'Live demo: this upload is in progress'")
        for p in range(0, 101, 4):
            if e._stop.is_set():
                break
            e.db.update_item(iid, progress=p / 100)
            time.sleep(1.6)
        e.db.update_item(iid, status="scheduled", video_id="DRYRUN-demolive", uploaded_at=iso(utcnow()), progress=1)
        e.log("info", ch, "Uploaded 'Live demo: this upload is in progress' -> DRYRUN-demolive")

    def run():
        try:
            t1, t2 = threading.Thread(target=writer), threading.Thread(target=uploader)
            t1.start(); t2.start(); t1.join(); t2.join()
            time.sleep(25)  # let the folder trigger fire and the demo workflow finish
        finally:
            e._demo_live = False

    threading.Thread(target=run, daemon=True).start()
    e.log("info", "engine", "Live demo started (about 1 minute)")
    return True


def clear(e):
    st = _state(e)
    if not st:
        return
    db, cfg = e.db, e.cfg
    for iid in st.get("items", []):
        db.x("DELETE FROM items WHERE id=?", (iid,))
    for rid in st.get("runs", []):
        db.x("DELETE FROM runs WHERE id=?", (rid,))
    for eid in st.get("events", []):
        db.x("DELETE FROM events WHERE id=?", (eid,))
    db.x("DELETE FROM runs WHERE workflow_id LIKE 'demo-%'")
    db.x("DELETE FROM processed WHERE step_key LIKE 'demo-%'")
    db.x("DELETE FROM events WHERE scope LIKE 'demo-%' OR scope LIKE 'wf:demo-%'")
    db.x("DELETE FROM items WHERE channel_id LIKE 'demo-%'")
    for key in st.get("settings", []):
        db.x("DELETE FROM settings WHERE key=?", (key,))
    for wf in st.get("workflows", []):
        if wf in cfg.workflows:
            store.delete_workflow(cfg, wf)
    original = st.get("config_text")
    if original:  # restore the file byte-for-byte (keeps comments) if nothing else was changed meanwhile
        import yaml
        if yaml.safe_load(original) == yaml.safe_load(cfg.path.read_text(encoding="utf-8")):
            store._write_validated(cfg, cfg.path, original)
    for cid in st.get("channels", []):
        if cid in cfg.channels:
            store.delete_channel(cfg, cid)
    for tok in st.get("tokens", []):
        for f in (cfg.tokens_dir / f"{tok}.json", cfg.tokens_dir / f"{tok}.info.json"):
            if f.exists() and '"demo": true' in f.read_text(encoding="utf-8"):
                f.unlink()
    shutil.rmtree(cfg.data_dir / "demo", ignore_errors=True)
    db.x("DELETE FROM settings WHERE key='demo'")
    e.log("info", "engine", "Demo data removed")
