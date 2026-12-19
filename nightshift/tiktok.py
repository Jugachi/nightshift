"""TikTok upload through tiktok.com in Chromium (Playwright). No API: posts as "Only me", you publish in the app.

shortcut: page selectors follow TikTok Studio's upload page as of 2026-12; fix them here when TikTok changes it.
"""

import random
import time
import uuid
from pathlib import Path

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
LOGIN_URL = "https://www.tiktok.com/login"
CAPTION_MAX = 4000


def _pause(page):
    """Random 1-10 s gap before each action, so uploads don't fire actions in quick bursts."""
    page.wait_for_timeout(random.uniform(1000, 10000))


class NotLoggedIn(Exception):
    pass


def profile_dir(cfg, channel) -> Path:
    return cfg.data_dir / "tiktok" / channel.token


def _logged_in(ctx) -> bool:
    return any(c["name"] == "sessionid" and c["value"] for c in ctx.cookies("https://www.tiktok.com"))


def _open(p, cfg, channel, headless: bool = True):
    return p.chromium.launch_persistent_context(
        str(profile_dir(cfg, channel)), headless=headless, locale="en-US", viewport={"width": 1400, "height": 1000})


def login(cfg, channel) -> bool:
    """Opens Playwright's Chromium as a plain browser (not automated): TikTok refuses logins from automated ones.
    Log in, close the window; uploads then reuse this profile."""
    import subprocess
    from playwright.sync_api import sync_playwright

    prof = profile_dir(cfg, channel)
    prof.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        exe = p.chromium.executable_path
    print(f"Log in to the TikTok account for '{channel.name}', then close the browser window.")
    # basic password store: cookies stay readable on another machine (the VM) and by Playwright
    subprocess.run([exe, f"--user-data-dir={prof}", "--password-store=basic", "--no-first-run",
                    "--no-default-browser-check", LOGIN_URL])
    return is_logged_in(cfg, channel)


def is_logged_in(cfg, channel) -> bool:
    from playwright.sync_api import sync_playwright

    if not profile_dir(cfg, channel).is_dir():
        return False
    with sync_playwright() as p:
        ctx = _open(p, cfg, channel)
        try:
            return _logged_in(ctx)
        finally:
            ctx.close()


def caption(title: str, description: str) -> str:
    return "\n\n".join(x for x in (title, description) if x)[:CAPTION_MAX]


def upload(cfg, channel, path: Path, text: str, progress=None) -> str:
    from playwright.sync_api import sync_playwright

    if not profile_dir(cfg, channel).is_dir():
        raise NotLoggedIn(f"TikTok channel '{channel.id}' not logged in. Run: python -m nightshift tiktok-login {channel.id}")
    with sync_playwright() as p:
        ctx = _open(p, cfg, channel, bool(channel.upload.get("headless", True)))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(60_000)
        try:
            page.goto(UPLOAD_URL, wait_until="domcontentloaded")
            if "/login" in page.url or not _logged_in(ctx):
                raise NotLoggedIn(f"TikTok session for '{channel.id}' expired. Run: python -m nightshift tiktok-login {channel.id}")
            _pause(page)
            page.locator("input[type=file]").first.set_input_files(str(path))
            if progress:
                progress(0.3)
            page.locator("[data-e2e=caption_container]").wait_for(timeout=10 * 60_000)  # form appears after the file
            _dismiss_tours(page)
            _set_caption(page, text)
            _set_only_me(page)
            page.locator("[data-e2e=upload_status_container]").get_by_text("Uploaded").wait_for(timeout=30 * 60_000)
            if progress:
                progress(0.8)
            _dismiss_tours(page)
            _pause(page)
            page.locator("[data-e2e=post_video_button]").click()
            _confirm_post(page)
        except Exception:
            shot = cfg.data_dir / "tiktok-errors" / f"{channel.id}-{int(time.time())}.png"
            shot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shot), full_page=True)
            raise
        finally:
            ctx.close()
    if progress:
        progress(1.0)
    return "tiktok-" + uuid.uuid4().hex[:11]  # the web upload does not reveal the post id


def _dismiss_tours(page):
    """Feature tours ("New editing features added") put an overlay over the whole form."""
    page.wait_for_timeout(2000)
    for btn in page.get_by_role("button", name="Got it").all():
        if btn.is_visible():
            _pause(page)
            btn.click()


def _set_caption(page, text: str):
    editor = page.locator("[data-e2e=caption_container] [contenteditable=true]")
    _pause(page)
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    _pause(page)
    page.keyboard.insert_text(text)  # insert_text, not typing: typed "#" opens TikTok's hashtag picker


def _set_only_me(page):
    box = page.locator("[data-e2e=video_visibility_container] [role=combobox]")
    _pause(page)
    box.click()
    _pause(page)
    page.get_by_role("option", name="Only you").click()
    if box.inner_text().strip() != "Only you":
        raise RuntimeError(f"Could not set visibility to 'Only you' (shows '{box.inner_text().strip()}')")


def _confirm_post(page, timeout_s: int = 300):
    """Done once TikTok leaves the upload page; confirms the "post anyway" dialog shown while checks still run."""
    end = time.time() + timeout_s
    while time.time() < end:
        if "/tiktokstudio/upload" not in page.url:
            return
        for name in ("Post now", "Post anyway", "Post"):
            btn = page.get_by_role("dialog").get_by_role("button", name=name, exact=True)
            if btn.count() and btn.first.is_visible():
                _pause(page)
                btn.first.click()
                break
        page.wait_for_timeout(2000)
    raise RuntimeError("TikTok did not confirm the post (still on the upload page)")


def fake_upload(path: Path, progress=None) -> str:
    from .youtube import fake_upload as yt_fake
    return "tiktok-DRYRUN-" + yt_fake(path, progress)[7:]
