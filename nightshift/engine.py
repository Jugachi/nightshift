"""Workflow engine: built-in scheduler + steps (command, scan, upload)."""

import fnmatch
import re
import json
import logging
import shutil
import subprocess
import threading
import time
import traceback
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

from . import metadata as md
from . import planner, tiktok, youtube
from .config import Config
from .db import DB, iso, parse_iso, utcnow
from .readiness import ReadyTracker

log = logging.getLogger("nightshift")

ACTIVE = ("review", "planned", "uploading", "scheduled")
# Claude's usage limit ("You've hit your 5-hour limit · resets ..."): the window resets within 5 h
USAGE_LIMIT = re.compile(r"hit your .{0,40}limit|usage limit reached", re.I)
LIMIT_RETRY = timedelta(hours=5)


def limit_retry_due(prev: dict) -> bool:
    return bool(USAGE_LIMIT.search(prev["output"] or "")) and parse_iso(prev["ts"]) + LIMIT_RETRY <= utcnow()


def list_files(folder: Path, patterns: list[str], recursive: bool = False) -> list[Path]:
    if not folder.is_dir():
        return []
    it = folder.rglob("*") if recursive else folder.iterdir()
    pats = [p.lower() for p in (patterns or ["*.mp4", "*.mkv", "*.mov"])]
    return sorted((p for p in it if p.is_file() and any(fnmatch.fnmatch(p.name.lower(), x) for x in pats)),
                  key=lambda p: p.stat().st_mtime)


def settle_seconds(conf: dict, default_minutes: float = 2) -> float:
    if "settle_seconds" in conf:
        return float(conf["settle_seconds"])
    return float(conf.get("settle_minutes", default_minutes)) * 60


def since_ok(p: Path, since, tz) -> bool:
    if not since:
        return True
    d = datetime.fromisoformat(str(since))
    d = d if d.tzinfo else d.replace(tzinfo=tz)
    return datetime.fromtimestamp(p.stat().st_mtime, tz) >= d


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(cfg.data_dir / "nightshift.db")
        self.started_at = utcnow()
        self.running: dict[str, str] = {}
        self.upload_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self._stop = threading.Event()
        self.ready = ReadyTracker()
        self.pending: set[str] = set()          # workflows to re-run after the current run
        self.watch_status: dict[str, dict] = {}  # wf_id -> {"waiting": [...], "seen": {path: sig}}
        self._last_poll: dict[str, float] = {}
        self._last_thumb_pass = 0.0
        self._thumb_busy = threading.Lock()
        self._thumb_tried: set[int] = set()
        # items stuck in "uploading" from a crash -> back to planned
        self.db.x("UPDATE items SET status='planned', progress=0 WHERE status='uploading'")

    # ------------------------------------------------------------------ log
    def log(self, level: str, scope: str, msg: str):
        getattr(log, level if level != "warn" else "warning", log.info)(f"[{scope}] {msg}")
        self.db.x("INSERT INTO events(ts,level,scope,message) VALUES(?,?,?,?)", (iso(utcnow()), level, scope, msg))

    def paused(self, ch_id: str) -> bool:
        return bool(self.db.get_setting(f"paused:{ch_id}", False))

    def channel_active(self, ch) -> bool:
        return ch.enabled and not self.paused(ch.id)

    # ------------------------------------------------------------ scheduler
    def next_run(self, wf: dict, after: datetime) -> datetime | None:
        if not wf.get("enabled", True):
            return None
        if wf.get("every_minutes"):
            return after + timedelta(minutes=float(wf["every_minutes"]))
        ats = wf.get("at")
        if not ats:
            return None
        ats = sorted(planner._parse_hm(a) for a in ([ats] if isinstance(ats, str) else ats))
        days = [d.lower()[:3] for d in (wf.get("days") or planner.DAYS)]
        local = after.astimezone(self.cfg.tz)
        for i in range(8):
            d = local.date() + timedelta(days=i)
            if planner.DAYS[d.weekday()] not in days:
                continue
            for a in ats:
                t = datetime.combine(d, a, tzinfo=self.cfg.tz)
                if t > local:
                    return t.astimezone(timezone.utc)
        return None

    def last_run(self, wf_id: str) -> dict | None:
        return self.db.one("SELECT * FROM runs WHERE workflow_id=? ORDER BY id DESC LIMIT 1", (wf_id,))

    def due_time(self, wf: dict) -> datetime | None:
        last = self.last_run(wf["id"])
        base = parse_iso(last["started_at"]) if last else self.started_at
        if not wf.get("catch_up", True):
            base = max(base, self.started_at)
        return self.next_run(wf, base)

    def loop(self):
        self.log("info", "engine", f"Scheduler started (tz {self.cfg.timezone}, dry_run={self.cfg.dry_run})")
        while not self._stop.wait(5):
            for wf in list(self.cfg.workflows.values()):
                try:
                    due = self.due_time(wf)
                    if due and due <= utcnow() and wf["id"] not in self.running:
                        self.start_workflow(wf["id"], "schedule")
                    if wf.get("watch") and wf.get("enabled", True):
                        self.poll_watch(wf)
                except Exception:
                    self.log("error", "engine", traceback.format_exc())
            if time.time() - self._last_thumb_pass > 60 and not self._thumb_busy.locked():
                self._last_thumb_pass = time.time()
                threading.Thread(target=self.thumb_pass, daemon=True).start()

    # ------------------------------------------------------------ thumbnails
    def frame_path(self, item_id: int) -> Path:
        return self.cfg.data_dir / "thumbs" / f"{item_id}.jpg"

    def thumb_pass(self):
        """Grab a preview frame (ffmpeg, if installed) for videos without their own thumbnail image."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        with self._thumb_busy:
            rows = self.db.q("SELECT id, source_path, moved_to FROM items WHERE status IN "
                             "('review','planned','uploading','scheduled') ORDER BY id DESC LIMIT 200")
            for r in rows:
                if self._stop.is_set():
                    return
                out, src = self.frame_path(r["id"]), Path(r["moved_to"] or r["source_path"])
                if r["id"] in self._thumb_tried or out.exists() or md.find_thumbnail(src) or not src.exists():
                    continue
                self._thumb_tried.add(r["id"])
                out.parent.mkdir(parents=True, exist_ok=True)
                for sec in (30, 3, 0):  # long VODs: skip the intro; short clips: early frame
                    try:
                        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", str(sec), "-i", str(src),
                                        "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", "-y", str(out)],
                                       capture_output=True, timeout=90)
                    except (subprocess.TimeoutExpired, OSError):
                        break
                    if out.exists() and out.stat().st_size > 0:
                        break

    def poll_watch(self, wf: dict):
        """Trigger a workflow as soon as a new file in its watch folders is completely written."""
        w = wf["watch"]
        now = time.time()
        if now - self._last_poll.get(wf["id"], 0) < float(w.get("poll_seconds", 15)):
            return
        self._last_poll[wf["id"]] = now
        files = []
        for p in ([w["paths"]] if isinstance(w.get("paths"), str) else w.get("paths", [])):
            files += list_files(self.cfg.expand_path(p), w.get("patterns"), w.get("recursive", False))
        ready, waiting = self.ready.filter(files, settle_seconds(w))
        st = self.watch_status.setdefault(wf["id"], {"seen": {}, "waiting": [], "last_trigger": None})
        st["waiting"] = [p.name for p in waiting]
        st["last_poll"] = iso(utcnow())
        new = []
        for p in ready:
            sig = self.ready.obs[str(p)][0]
            if st["seen"].get(str(p)) != sig:
                st["seen"][str(p)] = sig
                if not self.already_handled(wf, p):
                    new.append(p)
        if not new:
            return
        names = ", ".join(p.name for p in new[:3]) + (f" (+{len(new) - 3})" if len(new) > 3 else "")
        st["last_trigger"] = iso(utcnow())
        if wf["id"] in self.running:
            self.pending.add(wf["id"])
            self.log("info", f"wf:{wf['id']}", f"New file(s) ready while running, re-run queued: {names}")
        else:
            self.log("info", f"wf:{wf['id']}", f"File(s) completely written: {names}")
            self.start_workflow(wf["id"], f"watch: {names}"[:200])

    def already_handled(self, wf: dict, p: Path) -> bool:
        """True if every command step already processed this file, or (no command steps) it is a known item."""
        keys = [f"{wf['id']}:{s.get('id', i)}" for i, s in enumerate(wf["steps"]) if s.get("type") == "command"]
        if keys:
            return all(self.db.one("SELECT 1 FROM processed WHERE step_key=? AND path=? AND status='ok'", (k, str(p)))
                       for k in keys)
        return bool(self.db.one("SELECT 1 FROM items WHERE source_path=?", (str(p),)))

    def busy(self) -> dict:
        waiting = sorted({n for s in self.watch_status.values() for n in s.get("waiting", [])})
        uploading = self.db.one("SELECT COUNT(*) c FROM items WHERE status='uploading'")["c"]
        return {"busy": bool(self.running or self.pending or waiting or uploading),
                "running": sorted(self.running), "waiting_files": waiting, "uploading": uploading}

    def stop(self):
        self._stop.set()

    def start_workflow(self, wf_id: str, trigger: str = "manual") -> bool:
        with self.state_lock:
            if wf_id in self.running:
                return False
            self.running[wf_id] = iso(utcnow())
        threading.Thread(target=self.run_workflow, args=(wf_id, trigger), daemon=True).start()
        return True

    def run_workflow(self, wf_id: str, trigger: str = "manual"):
        wf = self.cfg.workflows[wf_id]
        with self.state_lock:
            self.running.setdefault(wf_id, iso(utcnow()))
        run_id = self.db.x("INSERT INTO runs(workflow_id,trigger,started_at,status) VALUES(?,?,?,?)",
                           (wf_id, trigger, iso(utcnow()), "running"))
        self.log("info", f"wf:{wf_id}", f"Run started ({trigger})")
        status, summary = "ok", []
        try:
            for i, step in enumerate(wf["steps"]):
                kind = step.get("type")
                fn = {"command": self.step_command, "scan": self.step_scan, "upload": self.step_upload}.get(kind)
                if not fn:
                    raise ValueError(f"Unknown step type '{kind}'")
                try:
                    res = fn(step, wf_id, i)
                    summary.append(f"{step.get('name', kind)}: {res}")
                except Exception as e:
                    status = "error"
                    summary.append(f"{step.get('name', kind)}: ERROR {e}")
                    self.log("error", f"wf:{wf_id}", f"Step {kind} failed: {e}\n{traceback.format_exc()}")
                    if step.get("stop_on_error"):
                        break
        finally:
            self.db.x("UPDATE runs SET finished_at=?, status=?, summary=? WHERE id=?",
                      (iso(utcnow()), status, " | ".join(summary), run_id))
            with self.state_lock:
                self.running.pop(wf_id, None)
                rerun = wf_id in self.pending
                self.pending.discard(wf_id)
            self.log("info" if status == "ok" else "warn", f"wf:{wf_id}", f"Run finished: {status} - {' | '.join(summary)}")
        if rerun:
            self.start_workflow(wf_id, "watch: re-run")
        elif wf.get("on_finish"):
            self.on_finish(wf, status)

    def on_finish(self, wf: dict, status: str):
        """Optional command after a run, e.g. power off the PC once everything is done."""
        of = wf["on_finish"]
        if of.get("only_on_success", True) and status != "ok":
            return
        time.sleep(float(of.get("delay_seconds", 60)))  # give watchers a chance to see new files
        if of.get("only_if_idle", True) and self.busy()["busy"]:
            self.log("info", f"wf:{wf['id']}", "on_finish skipped - still busy")
            return
        if self.db.get_setting("on_finish_disabled", False):
            self.log("info", f"wf:{wf['id']}", "on_finish skipped - disabled in dashboard")
            return
        cmd = of["command"]
        self.log("info", f"wf:{wf['id']}", f"on_finish: {cmd}")
        try:
            subprocess.run(cmd, shell=isinstance(cmd, str), timeout=300)
        except Exception as e:
            self.log("error", f"wf:{wf['id']}", f"on_finish failed: {e}")

    # ---------------------------------------------------------- step: command
    def step_command(self, step: dict, wf_id: str, idx: int) -> str:
        """Run an external program (e.g. the clipper) once per new file in `watch`."""
        key = f"{wf_id}:{step.get('id', idx)}"
        watch = self.cfg.expand_path(step["watch"])
        if not watch.is_dir():
            raise FileNotFoundError(f"watch folder not found: {watch}")
        out_dir = self.cfg.expand_path(step["output_dir"]) if step.get("output_dir") else None
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
        files = [f for f in list_files(watch, step.get("patterns"), step.get("recursive", False))
                 if since_ok(f, step.get("since"), self.cfg.tz)]
        ready, waiting = self.ready.filter(files, settle_seconds(step), probe=5)
        if waiting:
            self.log("info", f"wf:{wf_id}", f"Still being written, skipped for now: {', '.join(p.name for p in waiting)}")
        done = failed = 0
        for f in ready:
            prev =self.db.one("SELECT * FROM processed WHERE step_key=? AND path=?", (key, str(f)))
            if prev and (prev["status"] == "ok" or not (step.get("retry_failed", False) or limit_retry_due(prev))):
                continue
            ph = {"file": str(f), "stem": f.stem, "name": f.name, "dir": str(f.parent),
                  "out": str(out_dir or ""), "date": datetime.fromtimestamp(f.stat().st_mtime, self.cfg.tz).strftime("%Y-%m-%d")}
            cmd = step["command"]
            shell = isinstance(cmd, str)
            cmd = cmd.format(**ph) if shell else [str(c).format(**ph) for c in cmd]
            self.log("info", f"wf:{wf_id}", f"Running command for {f.name}")
            try:
                r = subprocess.run(cmd, shell=shell, capture_output=True, text=True, errors="replace",
                                   timeout=float(step.get("timeout_minutes", 180)) * 60,
                                   cwd=step.get("cwd") and str(self.cfg.expand_path(step["cwd"])))
                ok = r.returncode == 0
                output = (r.stdout + "\n" + r.stderr).strip()[-3000:]
            except Exception as e:  # timeout, missing executable...
                ok, output = False, str(e)
            self.db.x("INSERT OR REPLACE INTO processed(step_key,path,size,ts,status,output) VALUES(?,?,?,?,?,?)",
                      (key, str(f), f.stat().st_size, iso(utcnow()), "ok" if ok else "failed", output))
            self.log("info" if ok else "error", f"wf:{wf_id}",
                     f"Command {'finished' if ok else 'FAILED'} for {f.name}" + ("" if ok else f": {output[-500:]}"))
            done += 1
            failed += 0 if ok else 1
            if ok and out_dir:  # process exited -> its output files are complete
                self.ready.trust([p for p in out_dir.rglob("*") if p.is_file()])
            if not ok and USAGE_LIMIT.search(output):
                self.log("warn", f"wf:{wf_id}", f"Usage limit hit, the rest waits; {f.name} is retried after {LIMIT_RETRY}")
                break
        if failed:
            raise RuntimeError(f"{failed} of {done} file(s) failed (retry from dashboard)")
        return f"{done} file(s) processed" + (f", {len(waiting)} still being written" if waiting else "")

    # ------------------------------------------------------------- step: scan
    def _channels(self, step: dict):
        ids = step.get("channels")
        for ch in self.cfg.channels.values():
            if (ids is None or ch.id in ids) and self.channel_active(ch):
                yield ch

    def step_scan(self, step: dict, wf_id: str = "", idx: int = 0) -> str:
        n = 0
        for ch in self._channels(step):
            n += self.scan_channel(ch)
        return f"{n} new item(s)"

    def scan_channel(self, ch) -> int:
        n = 0
        for src in ch.sources:
            folder = src["path"]
            if not folder.is_dir():
                self.log("warn", ch.id, f"Source folder not reachable: {folder}")
                continue
            mv = src.get("move_to")
            files = [f for f in list_files(folder, src.get("patterns"), src.get("recursive", False))
                     if not (mv and mv in f.parents)  # recursive source: never re-upload moved files
                     and not self.db.one("SELECT id FROM items WHERE channel_id=? AND source_path=?", (ch.id, str(f)))
                     and since_ok(f, src.get("since"), self.cfg.tz)]
            ready, _ = self.ready.filter(files, settle_seconds(src), probe=5)
            for f in ready:
                if src.get("require_sidecar"):
                    sc = md.find_sidecar(f)
                    if not sc or not self.ready.filter([sc], settle_seconds(src), probe=2)[0]:
                        continue  # metadata not there yet -> next scan
                self.enqueue(ch, f, src)
                n += 1
        return n

    def taken_slots(self, ch_id: str, exclude_id: int | None = None) -> list[datetime]:
        rows = self.db.q(f"SELECT id, publish_at FROM items WHERE channel_id=? AND publish_at IS NOT NULL "
                         f"AND status IN ({','.join('?' * len(ACTIVE))})", (ch_id, *ACTIVE))
        return [parse_iso(r["publish_at"]) for r in rows if r["id"] != exclude_id]

    def render_item(self, ch, vars: dict, publish_at: datetime | None) -> dict:
        v = dict(vars)
        meta = md.resolve_meta(ch, v)
        if publish_at:
            v["publish"] = publish_at.astimezone(self.cfg.tz)
        fmt = meta.get("date_format", "%d.%m.%Y")
        title, m1 = md.render(meta.get("title_template", "{stem}"), v, fmt)
        desc, m2 = md.render(meta.get("description_template", ""), v, fmt)
        tags, m3 = [], []
        for t in meta.get("tags", []):
            tv, mm = md.render(str(t), v, fmt)
            tags.append(tv)
            m3 += mm
        if isinstance(v.get("tags"), list):  # tags from sidecar
            tags += v["tags"]
        playlist, _ = md.render(str(meta.get("playlist_id") or ""), v)
        return {"title": md.clean_title(title), "description": md.clean_description(desc),
                "tags": md.clean_tags(tags), "playlist_id": playlist or None,
                "missing": sorted(set(m1 + m2 + m3)), "skip": bool(meta.get("skip")), "meta": meta}

    def enqueue(self, ch, f: Path, src: dict, preview: bool = False) -> dict:
        tz = self.cfg.tz
        vars = md.build_vars(ch, f, src, tz)
        meta = md.resolve_meta(ch, dict(vars))
        now = iso(utcnow())
        if meta.get("skip"):
            if not preview:
                self.db.x("INSERT INTO items(channel_id,source_path,file_size,status,title,vars,created_at,updated_at) "
                          "VALUES(?,?,?,?,?,?,?,?)", (ch.id, str(f), f.stat().st_size, "skipped", f.name,
                                                       json.dumps(vars, default=str), now, now))
                self.log("info", ch.id, f"Skipped by rule: {f.name}")
            return {"skip": True}
        counter = meta.get("counter")
        if counter:
            c = counter if isinstance(counter, dict) else {"name": counter}
            var = c.get("var", c["name"])
            if preview:
                r = self.db.one("SELECT value FROM counters WHERE channel_id=? AND name=?", (ch.id, c["name"]))
                vars[var] = (r["value"] + 1) if r else int(c.get("start", 1))
            else:
                vars[var] = self.db.next_counter(ch.id, c["name"], int(c.get("start", 1)))
        publish = planner.next_slot(ch.schedule, tz, utcnow(), self.taken_slots(ch.id), vars.get("recorded"))
        r = self.render_item(ch, vars, publish)
        status = "review" if (ch.require_approval or r["missing"]) else "planned"
        r.update(status=status, publish_at=publish)
        if preview:
            return r
        err = f"Unfilled placeholders: {', '.join(r['missing'])}" if r["missing"] else None
        self.db.x("INSERT INTO items(channel_id,source_path,file_size,status,title,description,tags,playlist_id,vars,"
                  "publish_at,error,dry_run,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (ch.id, str(f), f.stat().st_size, status, r["title"], r["description"],
                   json.dumps(r["tags"], ensure_ascii=False), r["playlist_id"],
                   json.dumps(vars, default=str, ensure_ascii=False), iso(publish), err,
                   int(ch.is_dry_run(self.cfg)), now, now))
        when = publish.astimezone(tz).strftime("%a %d.%m %H:%M") if publish else "immediately"
        self.log("info", ch.id, f"Planned '{r['title']}' for {when}" + (f" (needs review: {err})" if err else ""))
        return r

    def replan(self, item: dict):
        ch = self.cfg.channels[item["channel_id"]]
        vars = json.loads(item["vars"] or "{}")
        for k in ("recorded", "date"):
            if isinstance(vars.get(k), str):
                try:
                    vars[k] = datetime.fromisoformat(vars[k])
                except ValueError:
                    pass
        publish = planner.next_slot(ch.schedule, self.cfg.tz, utcnow(), self.taken_slots(ch.id, item["id"]))
        fields = {"publish_at": iso(publish)}
        if not item["edited"]:
            r = self.render_item(ch, vars, publish)
            fields.update(title=r["title"], description=r["description"], tags=r["tags"])
        self.db.update_item(item["id"], **fields)
        self.log("info", ch.id, f"Re-planned item #{item['id']} to "
                 f"{publish.astimezone(self.cfg.tz).strftime('%a %d.%m %H:%M') if publish else 'immediately'}")

    # ----------------------------------------------------------- step: upload
    def uploads_last_24h(self) -> int:
        since = iso(utcnow() - timedelta(hours=24))
        return self.db.one("SELECT COUNT(*) c FROM items WHERE uploaded_at>=? AND dry_run=0 AND video_id IS NOT NULL "
                           "AND video_id NOT LIKE 'tiktok-%'", (since,))["c"]  # YouTube quota only

    def step_upload(self, step: dict, wf_id: str = "", idx: int = 0) -> str:
        if not self.upload_lock.acquire(blocking=False):
            return "another upload run is active"
        try:
            ids = step.get("channels")
            ahead = timedelta(days=float(step.get("upload_ahead_days", 30)))
            rows = self.db.q("SELECT * FROM items WHERE status='planned' ORDER BY COALESCE(publish_at,'0'), id")
            done = 0
            for item in rows:
                ch = self.cfg.channels.get(item["channel_id"])
                if not ch or (ids and ch.id not in ids) or not self.channel_active(ch):
                    continue
                if '"demo": true' in (item["vars"] or ""):
                    continue  # demo data is never uploaded, not even when test mode is switched off
                pub = parse_iso(item["publish_at"])
                if pub and pub < utcnow() + timedelta(minutes=15):
                    self.replan(item)
                    item = self.db.one("SELECT * FROM items WHERE id=?", (item["id"],))
                    pub = parse_iso(item["publish_at"])
                if pub and pub > utcnow() + ahead:
                    continue
                dry = ch.is_dry_run(self.cfg)
                if not dry and ch.platform != "tiktok" and self.uploads_last_24h() >= self.cfg.daily_upload_limit:
                    self.log("warn", "upload", f"Daily upload limit ({self.cfg.daily_upload_limit}) reached, rest waits")
                    break
                try:
                    self.upload_item(item, ch, dry)
                    done += 1
                except youtube.QuotaExceeded as e:
                    self.db.update_item(item["id"], status="planned", progress=0, error=f"Quota exceeded: {e}")
                    self.log("error", ch.id, "YouTube quota exceeded - stopping uploads until next run")
                    break
            return f"{done} uploaded"
        finally:
            self.upload_lock.release()

    @staticmethod
    def status_body(ch, pub: datetime | None) -> dict:
        up = ch.upload
        status = {"selfDeclaredMadeForKids": bool(up.get("made_for_kids", False)),
                  "embeddable": bool(up.get("embeddable", True))}
        if pub:
            status.update(privacyStatus="private", publishAt=pub.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        else:
            status["privacyStatus"] = up.get("privacy", "public")
        if up.get("license"):
            status["license"] = up["license"]
        return status

    def reschedule(self, item: dict, pub: datetime):
        """Change the release time of an already uploaded video on YouTube."""
        if pub <= utcnow() + timedelta(minutes=5):
            raise ValueError("The new release time must be at least 5 minutes in the future")
        old = parse_iso(item["publish_at"])
        if old and old <= utcnow():  # already public: a publishAt would make it private again
            raise ValueError("This video is already published")
        ch = self.cfg.channels[item["channel_id"]]
        if ch.platform == "tiktok":
            raise ValueError("TikTok posts have no release time: publish them in the TikTok app")
        if not item["dry_run"]:
            youtube.update_status(self.cfg, ch, item["video_id"], self.status_body(ch, pub))
        self.db.update_item(item["id"], publish_at=iso(pub), edited=1)
        self.log("info", ch.id, f"Release of '{item['title']}' changed to {pub.astimezone(self.cfg.tz):%a %d.%m %H:%M}")

    def upload_item(self, item: dict, ch, dry: bool):
        path = Path(item["source_path"])
        if not path.exists():
            self.db.update_item(item["id"], status="failed", error="Source file missing")
            self.log("error", ch.id, f"File missing: {path}")
            return
        self.db.update_item(item["id"], status="uploading", progress=0, dry_run=int(dry), error=None)
        self.log("info", ch.id, f"{'[DRY-RUN] ' if dry else ''}Uploading '{item['title']}'")
        up = ch.upload
        status = self.status_body(ch, parse_iso(item["publish_at"]))
        snippet = {"title": item["title"], "description": item["description"] or "",
                   "tags": json.loads(item["tags"] or "[]"), "categoryId": str(up.get("category_id", "20"))}
        if up.get("language"):
            snippet["defaultLanguage"] = snippet["defaultAudioLanguage"] = up["language"]
        body = {"snippet": snippet, "status": status}

        last = [0.0]

        def progress(p):
            if p - last[0] >= 0.05 or p >= 1:
                last[0] = p
                self.db.update_item(item["id"], progress=round(p, 3))

        try:
            if ch.platform == "tiktok":
                text = tiktok.caption(item["title"], item["description"] or "")
                vid = tiktok.fake_upload(path, progress) if dry else tiktok.upload(self.cfg, ch, path, text, progress)
            else:
                vid = youtube.fake_upload(path, progress) if dry else youtube.upload(self.cfg, ch, path, body, progress)
        except youtube.QuotaExceeded:
            raise
        except Exception as e:
            attempts = item["attempts"] + 1
            self.db.update_item(item["id"], status="failed" if attempts >= 3 else "planned",
                                attempts=attempts, progress=0, error=str(e)[:1000])
            self.log("error", ch.id, f"Upload failed ({attempts}/3) for '{item['title']}': {e}")
            return
        self.db.update_item(item["id"], status="scheduled", video_id=vid, uploaded_at=iso(utcnow()), progress=1)
        self.log("info", ch.id, f"Uploaded '{item['title']}' -> {vid}")
        warn = []
        if item["playlist_id"] and not dry and ch.platform != "tiktok":
            try:
                youtube.add_to_playlist(self.cfg, ch, vid, item["playlist_id"])
            except Exception as e:
                warn.append(f"playlist: {e}")
        thumb = md.find_thumbnail(path)
        if thumb and not dry and ch.platform != "tiktok" and up.get("thumbnails", True):
            try:
                youtube.set_thumbnail(self.cfg, ch, vid, thumb)
            except Exception as e:
                warn.append(f"thumbnail: {e}")
        if not dry:
            try:
                self.move_uploaded(item, ch, path)
            except OSError as e:
                warn.append(f"move: {e}")
        if warn:
            self.db.update_item(item["id"], error="; ".join(warn)[:1000])
            self.log("warn", ch.id, f"Post-upload issues for {vid}: {'; '.join(warn)}")

    def move_uploaded(self, item: dict, ch, path: Path):
        """Move an uploaded file (plus its .json/.jpg companions) to its source's move_to folder."""
        src = next((s for s in ch.sources if s["path"] in path.parents), None)
        dest_dir = src and src.get("move_to")
        if not dest_dir:
            return
        dest_dir.mkdir(parents=True, exist_ok=True)
        stem = path.stem
        if (dest_dir / path.name).exists():  # never overwrite an earlier upload
            stem = f"{path.stem}.{int(time.time())}"
        companions = [c for c in (md.find_sidecar(path), md.find_thumbnail(path)) if c]
        target = dest_dir / (stem + path.suffix)
        shutil.move(path, target)
        for c in companions:
            shutil.move(c, dest_dir / c.name.replace(path.stem, stem, 1))
        self.db.update_item(item["id"], moved_to=str(target))
        self.log("info", ch.id, f"Moved {path.name} -> {target}")

    # -------------------------------------------------------------- baseline
    def baseline(self) -> int:
        """Mark everything currently in watch/source folders as known so it is NOT processed."""
        n, now = 0, iso(utcnow())
        for wf in self.cfg.workflows.values():
            for i, step in enumerate(wf["steps"]):
                if step.get("type") == "command":
                    key = f"{wf['id']}:{step.get('id', i)}"
                    for f in list_files(self.cfg.expand_path(step["watch"]), step.get("patterns"), step.get("recursive", False)):
                        self.db.x("INSERT OR IGNORE INTO processed(step_key,path,size,ts,status,output) VALUES(?,?,?,?,?,?)",
                                  (key, str(f), f.stat().st_size, now, "ok", "baseline"))
                        n += 1
        for ch in self.cfg.channels.values():
            for src in ch.sources:
                for f in list_files(src["path"], src.get("patterns"), src.get("recursive", False)):
                    self.db.x("INSERT OR IGNORE INTO items(channel_id,source_path,file_size,status,title,created_at,updated_at) "
                              "VALUES(?,?,?,?,?,?,?)", (ch.id, str(f), f.stat().st_size, "ignored", f.name, now, now))
                    n += 1
        self.log("info", "engine", f"Baseline: {n} existing file(s) marked as known")
        return n
