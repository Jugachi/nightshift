# Nightshift

**Your channels keep working while you sleep.**

Nightshift is a small, self-hosted automation tool for streamers and creators who run more than one
YouTube channel. It watches your recording folders, runs your own clipping script, fills in titles and
descriptions from templates, uploads everything and schedules each video for the right time on the right
channel. A local web dashboard shows what's coming up and lets you change everything.

* **Rule-based channels.** Every channel has its own folders, release times, title and description
  templates, tags, playlists and rules. Add a channel with a form in the dashboard.
* **Starts on its own.** It reacts as soon as a recording is *completely* written (not while OBS or a
  copy is still writing) and also runs at fixed times or intervals.
* **Scheduled releases.** Videos are uploaded as private with a release time, so YouTube publishes
  them even when your machines are off.
* **Local and lightweight.** Python and SQLite. The dashboard is plain HTML, CSS and JS: no frameworks,
  no CDN, no cloud service, no Docker.
* **Cross-platform.** Windows and Linux (developed for Arch Linux), on one machine or split between a PC and a NAS.

```
 recording finished ──► watch folder ─► your clipper ─► clips + .json ──┐
                                                                        ├─► plan release slot ─► upload ─► playlist
 VOD copied to NAS ──► watch folder ─────────────────────────────────────┘        (per channel rules)
```

## Contents
[Quick start](#quick-start) · [Dashboard](#dashboard) · [Going live](#going-live-with-youtube) ·
[Configuration](#configuration) · [Deployment](#deployment) · [CLI](#cli) · [Security](#security--versions) · [License](#license)

## Quick start

Requires **Python 3.14 or newer**.

```bash
git clone https://github.com/<you>/nightshift.git && cd nightshift
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip ...

cp config.example.test.yaml config.yaml             # test mode, local test folders, fake clipper
.venv/bin/python -m nightshift serve                 # -> http://localhost:8765
```

Then click **Load demo data** in the dashboard to see every state (published, scheduled, failed,
needs review, paused channels, running workflows, …). **Play live activity** simulates a recording
being written, a folder-triggered workflow and an upload for about a minute.
In test mode nothing is ever sent to YouTube.

To try the real pipeline with the fake clipper:
```bash
cp examples/channels/*.yaml channels/
mkdir -p testdata/recordings && touch "testdata/recordings/2026-01-01 20-00-00.mkv"
.venv/bin/python -m nightshift run nightly
```

## Dashboard

| Page | What you can do |
|---|---|
| **Overview** | Coming up (thumbnails), your channels, workflows, next 3 days, up next |
| **Schedule** | Today / Week / Month views of every release |
| **Queue** | Every video: edit title, description, tags, playlist and release time; approve, hold, move, retry, skip |
| **Activity** | Log, workflow runs, clipper results (retry) |
| **Channels** | Add a channel by connecting its account, then edit it with a live preview of the generated title and description; connect YouTube; list playlists |
| **Workflows** | Triggers (fixed times, interval, new finished files), steps, optional after-run command |
| **Settings** | Timezone, test mode, folder shortcuts, Google OAuth client, which channels this machine handles |

Every editor also has a **YAML** tab. All saves are validated first, the previous file is kept in
`data/backups/`, and a change that can't be loaded is reverted automatically.
The sidebar shows **Working** or **Idle, safe to shut down**.

**Thumbnails**: an image next to the video (`clip.jpg` / `clip.png`, also uploaded to YouTube), otherwise
a frame grabbed with **ffmpeg** if installed, otherwise the YouTube thumbnail after upload, otherwise
an empty placeholder.

## Going live with YouTube

1. In the **Google Cloud Console**: create a project, enable **YouTube Data API v3**, configure the
   OAuth consent screen (External, add yourself as a test user) and create an OAuth client of type
   **Desktop app**.
2. Dashboard → **Settings → Google API**: upload the downloaded JSON file.
3. **Add channel → YouTube → Connect**. In Google's account picker, choose the channel or brand account.
   Nightshift creates the channel from it (name, handle, channel ID; uploads private, no folders yet), then
   you add source folders, release times and rules. Existing channels: **YouTube connection → Connect**.
   (CLI alternative: `python -m nightshift auth <channel-id>`.)
4. Copy playlist IDs from the connection tab into the channel's playlist field or rules.
5. Run `python -m nightshift baseline` so existing old files are **not** uploaded (or set *Ignore files before*).
6. Switch off **test mode** in Settings.

> **Important YouTube limitations**
> * Videos uploaded by an API project that hasn't passed Google's **YouTube API Services audit** stay
>   **private**, and scheduled publishing won't make them public. Request the (free) audit before going live.
> * All channels share one API quota (10,000 units/day by default), and uploads are expensive.
>   `google.daily_upload_limit` caps uploads per 24 h; anything over the cap waits for the next run.
> * OAuth apps in *Testing* mode get tokens that expire after 7 days. Set the consent screen to
>   *In production* to avoid reconnecting every week.
> * A video becomes a Short when it's vertical or square and at most 3 minutes long.

Connecting a channel only works when the dashboard is opened as `http://localhost:…` (Google's rule).
On a server, use an SSH tunnel: `ssh -L 8765:localhost:8765 your-server`, then open `http://localhost:8765`.

## Configuration

### `config.yaml`: one per machine (not committed)
Timezone, test mode, folder shortcuts (`paths`), dashboard address, Google settings and **workflows**.
Starting points: `config.example.yaml` (single machine), `config.example.pc.yaml` + `config.example.nas.yaml`
(PC only clips, NAS uploads), `config.example.test.yaml` (try it out).

### `channels/*.yaml`: one file per channel (not committed)
Created by the dashboard, or copied from `examples/channels/`.

| Key | Meaning |
|---|---|
| `sources` | Folders and file patterns. Paths can use `${name}` shortcuts from `config.yaml` |
| `sources[].settle_seconds` | How long a file must be unchanged and closed before it's picked up |
| `sources[].require_sidecar` | Wait until `<video>.json` (metadata from your clipper) exists |
| `sources[].filename_regex` | Named groups become variables; `year`/`month`/`day` set the recording date |
| `schedule` | `slots` (release times), `days`, `per_slot`, `max_per_day`, `lead_minutes`, `min_days_after_recording`. No slots = publish right after upload |
| `metadata` | `title_template`, `description_template`, `tags`, `playlist_id`, `defaults`, `counter`, `date_format` |
| `rules` | `when: {variable: regex}` → `set: {...}`; e.g. a playlist per game, or `skip: true` |
| `upload` | `category_id`, `language`, `made_for_kids`, `notify_subscribers`, `privacy` |
| `require_approval` | Every video waits for *Approve* in the dashboard |
| `handle` / `youtube_channel_id` | Safety check: never uploads to a different channel than configured |

**Template variables**: `{filename} {stem} {folder} {date} {recorded} {publish}`, every regex group,
every key of the sidecar JSON, your `defaults`, and the counter (e.g. `{part}`). Dates take a format:
`{date:%Y-%m-%d}`. If a placeholder can't be filled, the video waits for review instead of being uploaded
with a broken title.

### Workflows
```yaml
- id: clip
  watch: {paths: ["${recordings}"], patterns: ["*.mkv"], settle_seconds: 120}  # when new files are finished
  at: "00:00"                 # and/or fixed times (days: [mon, ...])
  every_minutes: 120          # and/or an interval
  steps:
    - {type: command, watch: "${recordings}", output_dir: "${clips}",
       command: ["python3", "clipper.py", "--input", "{file}", "--out", "{out}"]}   # once per new file
    - {type: scan}            # detect new videos and plan them
    - {type: upload}          # upload and schedule (respects the daily limit)
  on_finish: {command: ["systemctl", "poweroff"], only_if_idle: true}            # optional
```

**When is a file finished?** Only when it isn't a temp or hidden file (`*.part`, rsync temp files, …),
its size and timestamp haven't changed for `settle_seconds`, **and** no process has it open for writing
(Windows: exclusive-open check; Linux: `/proc` scan).

### Your clipper
Nightshift doesn't cut videos itself. It calls your script with `{file}` (the recording) and `{out}`
(the clips folder). For each clip, write `clip.mp4` plus an optional `clip.json` with `title`,
`description`, `tags`, `main` (true = also post as a Short) or any other value you want to use in
templates. An optional `clip.jpg` becomes the thumbnail. `tools/fake_clipper.py` is a minimal example.

## Deployment

### Linux (systemd user service, e.g. Arch)
```bash
sudo pacman -S --needed python git          # optional: ffmpeg for thumbnails
git clone https://github.com/<you>/nightshift.git ~/nightshift && cd ~/nightshift
./deploy/arch/setup.sh nas                  # or: pc
mkdir -p ~/.config/systemd/user && cp deploy/arch/nightshift.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now nightshift
sudo loginctl enable-linger $USER           # keep running without a login session
```

### Windows
Run `deploy\windows\setup.ps1`, then `start.bat`. Optional autostart at logon (Task Scheduler, current
user, no admin rights): `deploy\windows\install-autostart.ps1`.

### PC + NAS
Run the PC config with `channels_enabled: []` so it only clips (and can power off when idle). Write the
clips to a NAS share, and let the NAS instance watch the clip and VOD folders and do all uploads.

### TikTok

TikTok's API can't post publicly for a tool like this, so Nightshift uses tiktok.com in Chromium (Playwright).
Clips are posted as **Only you**; you publish them in the TikTok app. This automates TikTok's website,
which TikTok's terms don't allow: your account can be flagged.

1. `.venv/bin/python -m playwright install chromium`
2. A channel file with `platform: tiktok`, sources and templates like any other channel (no schedule: it
   posts at once). The caption is the title plus the description.
3. On a machine with a screen: `python -m nightshift tiktok-login <channel>`, log in, close the window.
4. Copy `data/tiktok/<channel>` to the server's data folder. Failed uploads leave a screenshot in `data/tiktok-errors/`.

## CLI
```
python -m nightshift serve                  dashboard + scheduler + folder watcher
python -m nightshift run <workflow>         run one workflow and exit
python -m nightshift check                  validate config, folders, connections, next slots
python -m nightshift preview <channel> <f>  show the title/description a file would get
python -m nightshift auth <channel>         connect a channel (--no-browser for headless)
python -m nightshift playlists <channel>    list playlist IDs
python -m nightshift tiktok-login <channel> log in to TikTok in a browser window
python -m nightshift baseline               mark existing files as known (they won't be uploaded)
```

## Security & versions
* Python **3.14+** required, developed on 3.15. Older versions are refused at start-up.
* `requirements.txt` pins exact, audited versions. Update with `pip install -U -r requirements.txt`,
  `pip freeze > requirements.txt`, then run `pip-audit`.
* Your data stays local: `config.yaml`, `channels/`, `data/` (database, OAuth tokens) and `secrets/` are git-ignored.
* The dashboard has no login. Keep it on `127.0.0.1` (default) or in a trusted LAN.
* The dashboard loads nothing from the internet; the font and icons are bundled. The only exception is
  channel avatars from YouTube once a channel is connected.

## Project layout
```
nightshift/            the app (engine, planner, templates, YouTube client, API server)
nightshift/web/        dashboard (index.html, app.js, app.css, bundled font)
nightshift/demo_assets/ demo thumbnails (drawn by tools/make_demo_thumbs.py)
examples/channels/     example channel definitions
deploy/                systemd service, Windows setup and autostart scripts
tools/                 fake clipper, demo thumbnail generator
```

## Roadmap
* TikTok and Instagram uploaders (channels already have a `platform` field)
* Fill VOD titles from the live stream's title
* Archive or delete source files after a successful upload

## License
[MIT](LICENSE) © 2026 Jugachi

## Credits
* Font: [Nunito](https://github.com/googlefonts/nunito), SIL Open Font License (`nightshift/web/fonts/OFL.txt`).
* Dashboard design loosely inspired by *Responsive Dashboard with Sliders and Music Player*
  (freefrontend.com / CodePen), re-implemented from scratch.
