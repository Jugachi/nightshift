"""Title/description templating, variables and per-channel rules."""

import json
import re
from datetime import datetime
from pathlib import Path

PLACEHOLDER = re.compile(r"\{(\w+)(?::([^{}]*))?\}")


def find_sidecar(path: Path) -> Path | None:
    """<file>.json or <stem>.json next to the video (written by e.g. the clipper)."""
    for cand in (path.with_name(path.name + ".json"), path.with_suffix(".json")):
        if cand.is_file():
            return cand
    return None


def find_thumbnail(path: Path) -> Path | None:
    for ext in (".jpg", ".jpeg", ".png"):
        for cand in (path.with_name(path.name + ext), path.with_suffix(ext)):
            if cand.is_file():
                return cand
    return None


def _date_from_groups(g: dict, tz) -> datetime | None:
    try:
        if "date" in g:
            d = re.sub(r"[^0-9]", "", g["date"])[:8]
            return datetime(int(d[:4]), int(d[4:6]), int(d[6:8]), tzinfo=tz)
        if {"year", "month", "day"} <= g.keys():
            return datetime(int(g["year"]), int(g["month"]), int(g["day"]),
                            int(g.get("hour", 0) or 0), int(g.get("minute", 0) or 0), tzinfo=tz)
    except (ValueError, IndexError):
        pass
    return None


def build_vars(channel, path: Path, source: dict, tz) -> dict:
    """Collect every variable usable in templates for one file."""
    st = path.stat()
    v: dict = {}
    v.update(channel.metadata.get("defaults", {}) or {})
    v.update(source.get("defaults", {}) or {})
    v.update({
        "filename": path.name,
        "stem": path.stem,
        "ext": path.suffix.lstrip("."),
        "folder": path.parent.name,
        "size_mb": round(st.st_size / 1024 / 1024, 1),
        "channel": channel.name,
    })
    recorded = datetime.fromtimestamp(st.st_mtime, tz)
    rx = source.get("filename_regex")
    if rx:
        m = re.search(rx, path.name)
        if m:
            groups = {k: val for k, val in m.groupdict().items() if val is not None}
            v.update(groups)
            recorded = _date_from_groups(groups, tz) or recorded
    sc = find_sidecar(path)
    if sc:
        try:
            data = json.loads(sc.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                v.update(data)
                for key in ("recorded", "date"):
                    if isinstance(data.get(key), str):
                        try:
                            d = datetime.fromisoformat(data[key])
                            recorded = d if d.tzinfo else d.replace(tzinfo=tz)
                        except ValueError:
                            pass
        except (OSError, json.JSONDecodeError) as e:
            v["_sidecar_error"] = str(e)
    v["recorded"] = recorded
    v["date"] = recorded
    return v


def _match(when: dict, vars: dict) -> bool:
    for key, pattern in (when or {}).items():
        val = vars.get(key)
        if isinstance(pattern, bool):
            if bool(val) != pattern:
                return False
        elif val is None or not re.search(str(pattern), str(val), re.I):
            return False
    return True


def resolve_meta(channel, vars: dict) -> dict:
    """Channel metadata + every matching rule's `set` (in order)."""
    meta = {k: val for k, val in channel.metadata.items() if k != "defaults"}
    meta.setdefault("tags", [])
    for rule in channel.rules:
        if _match(rule.get("when", {}), vars):
            vars.update(rule.get("vars", {}) or {})
            meta.update(rule.get("set", {}) or {})
            if rule.get("stop"):
                break
    return meta


def render(template: str, vars: dict, date_format: str = "%d.%m.%Y") -> tuple[str, list[str]]:
    """Fill {placeholders}; {date:%Y-%m-%d} formats dates. Returns (text, missing)."""
    missing: list[str] = []

    def rep(m):
        key, fmt = m.group(1), m.group(2)
        if key not in vars or vars[key] in (None, ""):
            missing.append(key)
            return m.group(0)
        val = vars[key]
        if isinstance(val, datetime):
            return val.strftime(fmt or date_format)
        if fmt:
            try:
                return format(val, fmt)
            except (ValueError, TypeError):
                return str(val)
        return str(val)

    return PLACEHOLDER.sub(rep, template or ""), missing


def clean_title(t: str) -> str:
    t = re.sub(r"[<>]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:100]


def clean_description(d: str) -> str:
    return re.sub(r"[<>]", "", d).strip()[:5000]


def clean_tags(tags: list[str]) -> list[str]:
    out, total = [], 0
    for t in tags:
        t = re.sub(r"[<>,]", "", str(t)).strip()
        if not t or t in out:
            continue
        cost = len(t) + (2 if " " in t else 0) + 1
        if total + cost > 480:
            break
        out.append(t)
        total += cost
    return out
