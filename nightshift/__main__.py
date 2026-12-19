"""CLI:  python -m nightshift <command>

  serve                     start dashboard + built-in scheduler
  run <workflow>            run one workflow now and exit (for cron/systemd timers)
  auth <channel>            OAuth login for a channel (pick the right channel in Google's picker)
  tiktok-login <channel>    log in to TikTok in a visible browser, saves the session for uploads
  playlists <channel>       list playlist IDs of an authorized channel
  check                     validate config, show sources/auth/next slots
  preview <channel> <file>  show the title/description that would be generated
  baseline                  mark all currently existing files as known (won't be uploaded)
"""

import argparse
import logging
import os
import sys
from pathlib import Path

if sys.version_info < (3, 14):
    sys.exit(f"Nightshift needs Python 3.14 or newer (this is {sys.version.split()[0]}). "
             "Arch: sudo pacman -Syu python  |  anywhere: uv python install 3.15")

from .config import Config  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nightshift", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", default=os.environ.get("NIGHTSHIFT_CONFIG", "config.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    p = sub.add_parser("run"); p.add_argument("workflow")
    p = sub.add_parser("auth"); p.add_argument("channel")
    p.add_argument("--no-browser", action="store_true", help="print URL instead (headless / SSH: ssh -L 8090:localhost:8090)")
    p.add_argument("--port", type=int)
    p = sub.add_parser("tiktok-login"); p.add_argument("channel")
    p = sub.add_parser("playlists"); p.add_argument("channel")
    sub.add_parser("check")
    p = sub.add_parser("preview"); p.add_argument("channel"); p.add_argument("file")
    sub.add_parser("baseline")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config(a.config)
    from .engine import Engine

    if a.cmd == "serve":
        from .server import serve
        serve(Engine(cfg))
    elif a.cmd == "run":
        Engine(cfg).run_workflow(a.workflow, "cli")
    elif a.cmd == "auth":
        from . import youtube
        info = youtube.authorize(cfg, cfg.channels[a.channel], open_browser=not a.no_browser, port=a.port)
        print(f"Authorized: {info.get('title')} ({info.get('custom_url')}, {info.get('channel_id')})")
        if cfg.channels[a.channel].handle and info.get("custom_url", "").lower() != cfg.channels[a.channel].handle.lower():
            print(f"WARNING: expected {cfg.channels[a.channel].handle} - did you pick the wrong channel? Re-run auth.")
    elif a.cmd == "tiktok-login":
        from . import tiktok
        ok = tiktok.login(cfg, cfg.channels[a.channel])
        print(f"{'Logged in' if ok else 'NOT logged in'}: profile {tiktok.profile_dir(cfg, cfg.channels[a.channel])}")
    elif a.cmd == "playlists":
        from . import youtube
        for p in youtube.list_playlists(cfg, cfg.channels[a.channel]):
            print(f"{p['id']}  {p['title']}")
    elif a.cmd == "check":
        check(cfg)
    elif a.cmd == "preview":
        e = Engine(cfg)
        ch = cfg.channels[a.channel]
        f = Path(a.file).resolve()
        if not f.is_file():
            sys.exit(f"File not found: {f}")
        src =next((s for s in ch.sources if s["path"] in f.parents), ch.sources[0] if ch.sources else {})
        r = e.enqueue(ch, f, src, preview=True)
        if r.get("skip"):
            print("-> skipped by rule"); return
        print(f"Status:   {r['status']}\nPublish:  {r['publish_at'].astimezone(cfg.tz) if r['publish_at'] else 'immediately'}")
        print(f"Playlist: {r['playlist_id']}\nTags:     {', '.join(r['tags'])}\nMissing:  {r['missing']}")
        print(f"Title:    {r['title']}\n--- description ---\n{r['description']}")
    elif a.cmd == "baseline":
        print(f"{Engine(cfg).baseline()} file(s) marked as known")


def check(cfg: Config):
    from . import planner, youtube
    from .db import utcnow
    ok = True
    print(f"Config:   {cfg.path}\nTimezone: {cfg.timezone}\nDry-run:  {cfg.dry_run}\nData:     {cfg.data_dir}")
    print(f"OAuth client: {cfg.client_secrets} {'OK' if cfg.client_secrets.exists() else 'MISSING'}")
    for ch in cfg.channels.values():
        print(f"\n[{ch.id}] {ch.name} {ch.handle}  enabled={ch.enabled} dry_run={ch.is_dry_run(cfg)}")
        info = youtube.token_info(cfg, ch)
        print(f"  auth: {'OK -> ' + str(info.get('title')) if info else 'not authorized'}")
        for s in ch.sources:
            exists = s["path"].is_dir()
            ok &= exists
            print(f"  source: {s['path']} {'OK' if exists else 'NOT FOUND'}")
        slots = planner.upcoming_slots(ch.schedule, cfg.tz, utcnow(), [], 3)
        print("  next slots: " + (", ".join(s.astimezone(cfg.tz).strftime("%a %d.%m %H:%M") for s in slots) or "immediate"))
    for wf in cfg.workflows.values():
        print(f"\nworkflow {wf['id']}: {[s.get('type') for s in wf['steps']]}")
        for s in wf["steps"]:
            if s.get("watch"):
                w = cfg.expand_path(s["watch"])
                ok &= w.is_dir()
                print(f"  watch: {w} {'OK' if w.is_dir() else 'NOT FOUND'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
