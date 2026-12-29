# YouTube Shorts Auto Uploader

A local Python command-line tool for batch uploading videos to your own YouTube channel through the official YouTube Data API v3. Originally built for Research Rocks; usable with any channel you manage.

## Features

- Match each video with its own JPG/PNG thumbnail.
- Read titles, descriptions, tags, category, audience and visibility from CSV.
- Schedule Shorts and other videos in Europe/Copenhagen time; daylight-saving conversion is automatic.
- Create or reuse a named playlist and add uploaded videos.
- Resume interrupted uploads using YouTube's resumable upload protocol and a local SQLite journal.
- Skip identical completed jobs on later runs; stop on ambiguous upload outcomes rather than risk duplicates.
- Preview without OAuth or network access. Live uploads require explicit execution, a matching channel ID and an additional flag for non-private visibility.
- Generate new upload queues from local videos and optional separate title/description CSVs.
- Run automated, offline mock tests in GitHub Actions. **GitHub never uploads to YouTube.** Live execution is local.

## Requirements

- macOS or Linux (the uploader uses POSIX file locking). Windows users may use a Linux environment such as WSL.
- Python 3.11–3.13 recommended, internet for installing dependencies and actual uploads, and a Google Cloud project with YouTube Data API v3 enabled.
- Permission to manage the intended YouTube channel and upload the media.

Install in Terminal:

```bash
cd /path/to/YouTube_Auto_GitHub
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

All test media and API replies are simulated. No live uploads happen in tests.

## 1. Configure OAuth once

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select your project. Enable **YouTube Data API v3**.
2. Configure Google Auth Platform (branding, audience and access). In External / Testing mode add your Google account to the permitted test users.
3. Create an OAuth client of type **Desktop app**. Download its JSON as `client_secrets.json` in this folder. Never commit it, a token, or any upload-state files to GitHub.
4. Run:

```bash
python uploader.py --whoami
```

Sign in and select the intended channel. Copy the exact channel ID (typically starting with `UC`). This command identifies your channel and saves the OAuth token locally; it does not upload. The app requests the YouTube management scope for upload, thumbnail, status and playlist operations. If the wrong channel is authorized, stop, remove only `.state/token.json` locally and reauthorize. **Keep the upload journal.**

Use desktop OAuth, not an API key or service account. If OAuth refresh is unavailable, you may need to authorize again. See [Google desktop OAuth instructions](https://developers.google.com/identity/protocols/oauth2/native-app).

## 2. Prepare your media and queue

Expected local structure (private inputs are ignored by Git):

```text
YouTube_Auto_GitHub/
├── uploader.py
├── generate_metadata.py
├── rename_thumbnails.py
├── requirements.txt
├── client_secrets.json          # your private OAuth file
├── metadata.csv                 # your private upload queue
├── videos/
│   ├── Trip_001.mp4
│   └── Trip_002.mp4
├── thumbnails/
│   ├── Trip_001.jpg
│   └── Trip_002.png
└── .state/                      # private and created locally
```

The example CSVs in `examples/` are safe placeholders. Copy the main template to the repository root before editing (its paths are relative to the root):

```bash
cp examples/metadata.example.csv metadata.csv
```

Replace its sample row with your own files. If `thumbnail` is empty, the uploader searches the thumbnail folder for exactly one image with the same filename stem (case-insensitive). Relative paths resolve from the location of the CSV; absolute paths, including external drives on macOS, also work. A custom thumbnail folder can be set using `--thumbnails /path/to/thumbnails`.

| CSV column | Notes |
| --- | --- |
| video | Video path (MP4, MOV, M4V, AVI, MKV, WebM, MPG/MPEG) |
| thumbnail | Explicit JPG/PNG path, or blank for automatic matching |
| title | 1–100 characters |
| description | Up to 5,000 UTF-8 bytes |
| tags | Pipe-separated keywords, e.g. Travel\|Shorts |
| category_id | 19 Travel & Events; 22 People & Blogs; 26 Howto & Style; 28 Science & Technology (default) |
| made_for_kids | true or false; make the correct declaration per video |
| visibility | private, unlisted, public, scheduled |
| publish_at | Empty unless scheduled; e.g. a future date followed by 10:00 Copenhagen time, or an ISO timestamp with UTC offset |
| short | true or false; informational only, YouTube determines classification |

Keep all CSV headers; quote values containing commas and line breaks. The uploader uses a conservative 2 MiB maximum for thumbnails. A 9:16 thumbnail is a useful starting point for Shorts. Local validation checks file signatures and sizes, not content eligibility or complete media decoding.

### Generate a fresh batch automatically

The generator supports general filenames, natural numeric sorting, optional title and description CSVs, and matching thumbnail stems. Review audience and metadata for every video; the example setting assumes the content is not made for kids.

```bash
# Private queue (safe default):
python generate_metadata.py --made-for-kids false

# Scheduled queue: replace the date with your intended FUTURE start date.
# Supply actual local CSV filenames if you have them.
python generate_metadata.py \
  --made-for-kids false --short true --category 19 \
  --visibility scheduled --start YYYY-MM-DD \
  --times 10:00 13:00 17:00 \
  --titles titles.csv --descriptions descriptions.csv \
  --tags "Travel|Shorts" --prepare-thumbnails
```

Remove the optional `--titles` or `--descriptions` flags if you do not have those CSVs. Example column formats: `video_filename,title` and `video_filename,description`. The generator preserves existing queue files and refuses to overwrite prepared thumbnails. If thumbnail preparation fails midway, inspect any partial images under `thumbnails/prepared/` before rerunning. Use `--output new_queue.csv` for a new campaign. Never regenerate your active queue's metadata for videos already recorded in the journal.

If source thumbnails need zero-padding (e.g. `Ayodhya_Trip_1.png` → `Ayodhya_Trip_001.png`):

```bash
python rename_thumbnails.py --prefix Ayodhya_Trip_ --digits 3
# Only after inspecting the preview:
python rename_thumbnails.py --prefix Ayodhya_Trip_ --digits 3 --apply
```

## 3. Preview (no real uploads)

```bash
python uploader.py --dry-run
```

For a different queue use `--csv /path/to/queue.csv`. The default is offline validation: the uploader hashes and validates every input, prints the intended title, image, visibility and UTC schedule, and flags expired dates. The preview does not validate account permissions or check the remote YouTube channel. It may take time for large batches.

## 4. Execute and schedule videos

Replace every `UC_REPLACE_ME` with the exact ID returned by `--whoami`.

First test with an independent, one-row **private** queue and verify the video in YouTube Studio:

```bash
python uploader.py --execute --channel-id UC_REPLACE_ME --max-videos 1
```

For your actual scheduled/public/unlisted queue with a playlist:

```bash
python uploader.py --execute \
  --channel-id UC_REPLACE_ME \
  --allow-publication \
  --playlist "My Travel Shorts" \
  --max-videos 50
```

On macOS, prepend `caffeinate -i` to keep the computer awake during uploads. The playlist name must match exactly; a new public playlist is created if one does not exist. You may explicitly add an already-uploaded video you own using `--playlist-existing-video VIDEO_ID` together with `--playlist`.

The uploader sends videos privately at first, waits for processing, attempts the thumbnail update, then requests the specified visibility or schedule and checks the resulting status. A schedule is stored as private plus a future publishAt. Copenhagen times convert to UTC with daylight-saving adjustments. YouTube handles confirmed future publication; your Mac does not need to stay on after the schedule is successfully saved.

A new upload with an expired or near-expired schedule (within two minutes) stops before uploading. If an already-uploaded video cannot be scheduled, it remains private with `schedule_pending` recorded. Review pending entries in YouTube Studio; the uploader will not silently re-upload them.

## 5. Resume tomorrow without duplicate uploads

Run exactly the same command with the same queue, original media, same authorized channel and **same state directory**. The batch limit is a maximum number of pending jobs processed in that run, not a daily quota counter or promise of successful uploads. Completed identical entries skip. The uploader stops on API errors, uncertain upload outcomes or rejected thumbnails; rerun after resolving the issues. If a new session is explicitly rejected for an API quota/upload/rate limit, it clears only that unstarted journal reservation, allowing a safe retry after the limit recovers. Ambiguous failures still require manual reconciliation.

| Local private file | Purpose |
| --- | --- |
| `.state/uploads.sqlite3` | Resume and duplicate-prevention journal. Contains sensitive resumable upload URLs. |
| `.state/token.json` | OAuth authorization token. |
| `.state/upload_history.csv` | Human-readable status / video ID report. |

Never delete or change your journal just to restart. Two independent uploader installations with different journals cannot detect each other's uploads. Duplicates are identified by original file hash plus channel; manually uploaded videos and re-encoded copies are not automatically detected.

If an upload is interrupted after initialization, rerunning queries the saved resumable session. If the session is expired, or its creation outcome is uncertain, check Studio and reconcile the individual record before trying again. Do not retry by deleting the journal, changing your media, or switching to a new state directory. Changed metadata or thumbnail for already-recorded bytes is blocked; use Studio to edit the existing video.

## 6. API quotas and limitations

YouTube documents separate default daily limits of 100 video insert calls, 100 search calls, and 10,000 general API quota units. Setting a thumbnail, updating video status and inserting a playlist item cost 50 general units each. A full scheduled video with a playlist therefore may cost approximately 150 general units plus processing/status reads; 100 such videos could exceed the general daily quota. A 50-job starting batch leaves some headroom but is not guaranteed. Inspect your project's actual quotas and channel limits. Daily API quotas reset at midnight Pacific Time, not Copenhagen midnight.

The API documents thumbnail support for Shorts after video processing is complete; exact rendering and availability depend on account and YouTube surfaces. The script does not force a video to be classified as a Short or guarantee how the custom image is shown. If schedule, visibility or thumbnail acceptance fails, check Studio, Google Cloud project settings and applicable API policies. There is no quota bypass, automated engagement or browser-password collection.

Official references:
- [Quota calculator](https://developers.google.com/youtube/data/determine_quota_cost)
- [videos.insert](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert)
- [videos.update](https://developers.google.com/youtube/data/reference/rest/v3/videos/update)
- [thumbnails.set](https://developers.google.com/youtube/data/reference/rest/v3/thumbnails/set)
- [Playlist items](https://developers.google.com/youtube/data/reference/rest/v3/playlistItems/insert)
- [Resumable upload protocol](https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol)
- [Quota and compliance audits](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits)

## 7. Publish the code to your GitHub repository

Extract the ZIP first. Create an empty repository named `youtube-shorts-auto-uploader` (or any name) in your GitHub account. Do not initialize the remote with a README if you intend to run these commands directly.

```bash
cd /path/to/YouTube_Auto_GitHub
git init -b main
git add .
git status --short
git diff --cached --stat
# Inspect the staged filenames: there must be NO private inputs or credentials.
git commit -m "Initial YouTube Shorts auto uploader"
git remote add origin https://github.com/YOUR_USERNAME/youtube-shorts-auto-uploader.git
git push -u origin main
```

Use GitHub's authentication for the push. GitHub Actions runs tests on changes; it has no upload workflow, OAuth credentials or access to media. The default `.gitignore` protects standard local input filenames, but always review staged files. A public repo makes its tracked source visible. No open-source license was selected for you; choose a license yourself if you want to grant reuse rights.

See [MIGRATION.md](MIGRATION.md) for your existing upload progress, and [SECURITY.md](SECURITY.md) for credential and journal handling.

## Troubleshooting

- Missing module: activate the virtual environment and reinstall `requirements.txt`.
- OAuth access denied: check desktop client, test-user settings and authorized channel.
- Wrong channel: do not upload; reauthorize the intended channel.
- API quota error: check the assigned Google Cloud quota, stop until it resets.
- Processing pending: allow more time, e.g. `--processing-wait 1800`, then rerun the same queue and state.
- Program stops on expired schedule: review dates; do not modify already-recorded jobs.
- Show all CLI flags: `python uploader.py --help` or `python generate_metadata.py --help`.
