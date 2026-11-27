"""YouTube Data API v3: per-channel OAuth, resumable upload, playlist, thumbnail."""

import json
import os
import random
import time
import uuid
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
CHUNK = 32 * 1024 * 1024
RETRY_STATUS = {500, 502, 503, 504}


class QuotaExceeded(Exception):
    pass


class NotAuthorized(Exception):
    pass


def token_file(cfg, channel) -> Path:
    return cfg.tokens_dir / f"{channel.token}.json"


def token_info(cfg, channel) -> dict | None:
    f = token_file(cfg, channel).with_suffix(".info.json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return None


def authorize(cfg, channel, open_browser: bool = True, port: int | None = None) -> dict:
    """Interactive OAuth. In the Google consent screen pick the matching channel (brand account)."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not cfg.client_secrets.exists():
        raise NotAuthorized(f"OAuth client file missing: {cfg.client_secrets}")
    flow = InstalledAppFlow.from_client_secrets_file(str(cfg.client_secrets), SCOPES)
    creds = flow.run_local_server(
        host="localhost", port=port or cfg.oauth_port, open_browser=open_browser,
        prompt="consent", access_type="offline",
        authorization_prompt_message=f"\nAuthorize channel '{channel.name}' ({channel.handle}).\n"
                                     "Open this URL and SELECT THAT CHANNEL in the account picker:\n{url}\n",
    )
    return save_credentials(cfg, channel, creds)


# ---- browser flow (dashboard "Connect YouTube" button) -------------------
_pending_flows: dict[str, tuple] = {}  # state -> (flow, channel_id, created)


def start_web_auth(cfg, channel, redirect_uri: str) -> str:
    """channel=None: connect first, the channel is created from the account in the callback."""
    from google_auth_oauthlib.flow import Flow

    if not cfg.client_secrets.exists():
        raise NotAuthorized("No OAuth client configured yet (Settings → Google API).")
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow = Flow.from_client_secrets_file(str(cfg.client_secrets), SCOPES, redirect_uri=redirect_uri)
    url, state = flow.authorization_url(access_type="offline", prompt="consent select_account",
                                        include_granted_scopes="true")
    now = time.time()
    for s, (_, _, t) in list(_pending_flows.items()):
        if now - t > 900:
            _pending_flows.pop(s, None)
    _pending_flows[state] = (flow, channel.id if channel else None, now)
    return url


def finish_web_auth(cfg, state: str, code: str) -> tuple[str | None, object]:
    """Returns (channel id or None for connect-first, credentials). Caller saves them."""
    if state not in _pending_flows:
        raise NotAuthorized("Login expired or unknown – start again from the dashboard.")
    flow, ch_id, _ = _pending_flows.pop(state)
    flow.fetch_token(code=code)
    return ch_id, flow.credentials


def fetch_info(creds) -> dict:
    resp = _build(creds).channels().list(part="snippet", mine=True).execute()
    items = resp.get("items", [])
    return {"channel_id": items[0]["id"], "title": items[0]["snippet"]["title"],
            "custom_url": items[0]["snippet"].get("customUrl", ""),
            "avatar": ((items[0]["snippet"].get("thumbnails") or {}).get("medium") or {}).get("url", "")} if items else {}


def save_credentials(cfg, channel, creds, info: dict | None = None) -> dict:
    cfg.tokens_dir.mkdir(parents=True, exist_ok=True)
    token_file(cfg, channel).write_text(creds.to_json(), encoding="utf-8")
    info = info if info is not None else fetch_info(creds)
    token_file(cfg, channel).with_suffix(".info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def _build(creds):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def client(cfg, channel):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    f = token_file(cfg, channel)
    if not f.exists():
        raise NotAuthorized(f"Channel '{channel.id}' not authorized. Run: python -m nightshift auth {channel.id}")
    if '"demo": true' in f.read_text(encoding="utf-8"):
        raise NotAuthorized(f"Channel '{channel.id}' only has a demo connection. Connect the real channel first.")
    creds = Credentials.from_authorized_user_file(str(f), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            f.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise NotAuthorized(f"Token for '{channel.id}' invalid. Re-run auth.")
    return _build(creds)


def check_identity(cfg, channel):
    """Refuse to upload if the token belongs to a different channel than configured."""
    info = token_info(cfg, channel) or {}
    want_id = channel.raw.get("youtube_channel_id")
    if want_id and info.get("channel_id") and info["channel_id"] != want_id:
        raise NotAuthorized(f"Token for '{channel.id}' belongs to '{info.get('title')}', not {want_id}")
    if channel.handle and info.get("custom_url") and \
            info["custom_url"].lower().lstrip("@") != channel.handle.lower().lstrip("@"):
        raise NotAuthorized(f"Token for '{channel.id}' belongs to {info['custom_url']}, expected {channel.handle}")


def _quota_error(e) -> bool:
    try:
        reason = json.loads(e.content.decode())["error"]["errors"][0]["reason"]
    except Exception:
        return False
    return reason in ("quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded", "rateLimitExceeded")


def upload(cfg, channel, path: Path, body: dict, progress=None) -> str:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    check_identity(cfg, channel)
    yt = client(cfg, channel)
    media = MediaFileUpload(str(path), chunksize=CHUNK, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body,
                             notifySubscribers=bool(channel.upload.get("notify_subscribers", True)),
                             media_body=media)
    response, retries = None, 0
    while response is None:
        try:
            status, response = req.next_chunk()
            if status and progress:
                progress(status.progress())
            retries = 0
        except HttpError as e:
            if _quota_error(e):
                raise QuotaExceeded(str(e)) from e
            if e.resp.status not in RETRY_STATUS or retries >= 8:
                raise
            retries += 1
            time.sleep(min(2 ** retries + random.random(), 120))
        except (ConnectionError, TimeoutError, OSError):
            if retries >= 8:
                raise
            retries += 1
            time.sleep(min(2 ** retries + random.random(), 120))
    if progress:
        progress(1.0)
    return response["id"]


def update_status(cfg, channel, video_id: str, status: dict):
    """Replace a video's status (privacy, publishAt, ...). Costs 50 quota units."""
    check_identity(cfg, channel)
    yt = client(cfg, channel)
    yt.videos().update(part="status", body={"id": video_id, "status": status}).execute()


def add_to_playlist(cfg, channel, video_id: str, playlist_id: str):
    yt = client(cfg, channel)
    yt.playlistItems().insert(part="snippet", body={"snippet": {
        "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()


def set_thumbnail(cfg, channel, video_id: str, image: Path):
    from googleapiclient.http import MediaFileUpload
    yt = client(cfg, channel)
    yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute()


def list_playlists(cfg, channel) -> list[dict]:
    yt = client(cfg, channel)
    out, token = [], None
    while True:
        r = yt.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=token).execute()
        out += [{"id": p["id"], "title": p["snippet"]["title"]} for p in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            return out


def fake_upload(path: Path, progress=None) -> str:
    for p in (0.25, 0.5, 0.75, 1.0):
        time.sleep(0.15)
        if progress:
            progress(p)
    return "DRYRUN-" + uuid.uuid4().hex[:11]
