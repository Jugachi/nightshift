"""Configuration loading.

config.yaml      -> machine specific (paths, timezone, server, dry_run, workflows)
channels/*.yaml  -> one file per channel (portable between machines, reference
                    paths via ${name} which resolves from config.yaml `paths:`)
"""

import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

_VAR = re.compile(r"\$\{(\w+)\}")


class ConfigError(Exception):
    pass


class Channel:
    def __init__(self, raw: dict, cfg: "Config", file: Path):
        self.raw = raw
        self.file = file
        self.id = str(raw.get("id") or file.stem)
        self.name = raw.get("name", self.id)
        self.handle = raw.get("handle", "")
        self.platform = raw.get("platform", "youtube")
        self.enabled = bool(raw.get("enabled", True))
        self.dry_run = raw.get("dry_run")  # None -> inherit global
        self.token = raw.get("token", self.id)
        self.require_approval = bool(raw.get("require_approval", False))
        self.sources = []
        for s in raw.get("sources", []) or []:
            s = dict(s)
            s["path"] = cfg.expand_path(s["path"])
            if s.get("move_to"):
                s["move_to"] = cfg.expand_path(s["move_to"])
            self.sources.append(s)
        self.schedule = raw.get("schedule", {}) or {}
        self.upload = raw.get("upload", {}) or {}
        self.metadata = raw.get("metadata", {}) or {}
        self.rules = raw.get("rules", []) or []
        if self.platform == "tiktok":
            # posted as "Only you" right away, you publish in the app: no release slots
            self.schedule = {}
            self.upload["privacy"] = "private"

    def is_dry_run(self, cfg: "Config") -> bool:
        return cfg.dry_run if self.dry_run is None else bool(self.dry_run)


class Config:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not self.path.exists():
            raise ConfigError(f"Config file not found: {self.path}")
        self.base = self.path.parent
        self.reload()

    def expand_path(self, value: str) -> Path:
        def sub(m):
            key = m.group(1)
            if key in self.paths:
                return str(self.paths[key])
            if key in os.environ:
                return os.environ[key]
            raise ConfigError(f"Unknown path variable ${{{key}}} in '{value}'")

        s = _VAR.sub(sub, str(value))
        s = os.path.expandvars(os.path.expanduser(s))
        p = Path(s)
        if not p.is_absolute():
            p = self.base / p
        return p

    def reload(self):
        raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        self.raw = raw
        self.timezone = raw.get("timezone", "Europe/Berlin")
        self.tz = ZoneInfo(self.timezone)
        self.dry_run = bool(raw.get("dry_run", True))
        # paths first, they may be referenced everywhere else
        self.paths = {}
        for k, v in (raw.get("paths") or {}).items():
            self.paths[k] = self.expand_path(v)
        self.data_dir = self.expand_path(raw.get("data_dir", "./data"))
        srv = raw.get("server") or {}
        self.host = srv.get("host", "127.0.0.1")
        self.port = int(srv.get("port", 8765))
        g = raw.get("google") or {}
        self.client_secrets = self.expand_path(g.get("client_secrets", "./secrets/client_secret.json"))
        self.daily_upload_limit = int(g.get("daily_upload_limit", 6))
        self.oauth_port = int(g.get("oauth_port", 8090))

        self.channels: dict[str, Channel] = {}
        cdir = self.expand_path(raw.get("channels_dir", "./channels"))
        allow = raw.get("channels_enabled")  # optional allow-list per machine
        if not cdir.is_dir():
            raise ConfigError(f"channels_dir not found: {cdir}")
        if True:
            for f in sorted(cdir.glob("*.y*ml")):
                if f.name.startswith("_"):
                    continue
                data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                ch = Channel(data, self, f)
                if allow is not None and ch.id not in allow:
                    ch.enabled = False
                if ch.id in self.channels:
                    raise ConfigError(f"Duplicate channel id '{ch.id}' ({f})")
                self.channels[ch.id] = ch

        self.workflows: dict[str, dict] = {}
        for wf in raw.get("workflows", []) or []:
            wf = dict(wf)
            if "id" not in wf:
                raise ConfigError("Every workflow needs an 'id'")
            wf.setdefault("name", wf["id"])
            wf.setdefault("enabled", True)
            wf.setdefault("steps", [])
            self.workflows[wf["id"]] = wf

    @property
    def tokens_dir(self) -> Path:
        return self.data_dir / "tokens"
