#!/usr/bin/env python3
"""Research Rocks — official YouTube Data API batch uploader."""
import argparse
import csv
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
SCOPE = ["https://www.googleapis.com/auth/youtube"]
CHUNK = 8 * 1024 * 1024
UTC = timezone.utc
COPENHAGEN = ZoneInfo("Europe/Copenhagen")
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".mpeg", ".mpg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}
FIELDS = ("video", "thumbnail", "title", "description", "tags", "category_id",
          "made_for_kids", "visibility", "publish_at", "short")
class Problem(Exception):
    pass

class APIProblem(Problem):
    """An explicit API rejection, distinct from an uncertain transport failure."""
    def __init__(self, resp):
        self.status = resp.status_code
        try:
            self.reasons = {x.get("reason", "") for x in resp.json().get("error", {}).get("errors", [])}
        except (ValueError, AttributeError, TypeError):
            self.reasons = set()
        super().__init__(safe_error(resp))

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def yesno(s, field):
    if s.lower() not in ("true", "false"):
        raise Problem(f"{field} must be true or false")
    return s.lower() == "true"

def schedule(s):
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        raise Problem("publish_at must be YYYY-MM-DD HH:MM or ISO timestamp")
    if "T" not in s and " " not in s:
        raise Problem("publish_at must include a time")
    if dt.tzinfo is None:
        candidates = set()
        for fold in (0, 1):
            aware = dt.replace(tzinfo=COPENHAGEN, fold=fold)
            u = aware.astimezone(UTC)
            if u.astimezone(COPENHAGEN).replace(tzinfo=None) == dt:
                candidates.add(u)
        if len(candidates) != 1:
            raise Problem("Ambiguous/nonexistent Copenhagen DST time; choose a different time or include explicit UTC offset")
        dt = candidates.pop()
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

def check_future(at):
    if at and datetime.fromisoformat(at.replace("Z", "+00:00")) <= datetime.now(UTC) + timedelta(minutes=2):
        raise Problem("Schedule is expired or less than 2 minutes away.")

def resolve(base, s):
    return (base / Path(s).expanduser()).resolve()

def match_thumbnail(video, directory):
    matches = [p for p in directory.iterdir() if p.is_file() and p.stem.casefold() == video.stem.casefold()
               and p.suffix.lower() in IMAGE_EXT] if directory.is_dir() else []
    if len(matches) != 1:
        raise Problem(f"Expected exactly one matching thumbnail for {video.name}; found {len(matches)}")
    return matches[0].resolve()

@dataclass
class Job:
    video: Path
    thumb: Path
    digest: str
    thumb_digest: str
    size: int
    snippet: dict
    kids: bool
    visibility: str
    at: str
    short: bool

    @property
    def fingerprint(self):
        return hashlib.sha256(json.dumps([self.thumb_digest, self.snippet, self.kids,
                    self.visibility, self.at, self.short], sort_keys=True).encode()).hexdigest()

def load_jobs(csvpath, thumbdir):
    jobs, seen, errors = [], set(), []
    with csvpath.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or set(FIELDS) - set(reader.fieldnames):
            raise Problem("Missing CSV columns: " + ", ".join(sorted(set(FIELDS)-set(reader.fieldnames or []))))
        for n, row in enumerate(reader, 2):
            try:
                if None in row or any(v is None for v in row.values()):
                    raise Problem("Malformed CSV row (quote fields containing commas)")
                r = {k: v.strip() for k,v in row.items()}
                if not any(r.values()):
                    continue
                if not r["video"]:
                    raise Problem("Missing video path")
                v = resolve(csvpath.parent, r["video"])
                if not v.is_file() or v.suffix.lower() not in VIDEO_EXT:
                    raise Problem(f"Missing/unsupported video: {v}")
                size = v.stat().st_size
                if not 0 < size <= 256 * 1024**3:
                    raise Problem("Video must be nonempty and <= 256 GiB")
                t = resolve(csvpath.parent, r["thumbnail"]) if r["thumbnail"] else match_thumbnail(v, thumbdir)
                if not t.is_file() or t.suffix.lower() not in IMAGE_EXT or not 4 <= t.stat().st_size <= 2*1024**2:
                    raise Problem(f"Thumbnail must be JPG/PNG, 4 bytes–2 MiB: {t}")
                with t.open("rb") as img:
                    sig = img.read(8)
                if not (sig.startswith(b"\xff\xd8\xff") if t.suffix.lower() in (".jpg",".jpeg") else sig == b"\x89PNG\r\n\x1a\n"):
                    raise Problem("Thumbnail file signature does not match extension")
                title, desc = r["title"], r["description"]
                if not 1 <= len(title) <= 100 or any(c in title+desc for c in "<>") or len(desc.encode()) > 5000:
                    raise Problem("Title 1–100 characters, description <=5000 UTF-8 bytes, no angle brackets")
                tags = [s.strip() for s in r["tags"].split("|") if s.strip()]
                if sum(len(s)+(2 if " " in s else 0) for s in tags)+max(0,len(tags)-1)>500:
                    raise Problem("Tags exceed 500 character API limit")
                category = r["category_id"] or "28"
                if not category.isdigit():
                    raise Problem("category_id must be numeric")
                visibility = r["visibility"].lower()
                if visibility not in ("private","unlisted","public","scheduled"):
                    raise Problem("visibility must be private, unlisted, public or scheduled")
                if bool(r["publish_at"]) != (visibility == "scheduled"):
                    raise Problem("publish_at is required only for scheduled visibility")
                at = schedule(r["publish_at"]) if r["publish_at"] else ""
                kids, short = yesno(r["made_for_kids"],"made_for_kids"), yesno(r["short"],"short")
                digest = sha(v)
                if digest in seen:
                    raise Problem("Duplicate video bytes in CSV; remove duplicate row")
                seen.add(digest)
                jobs.append(Job(v,t,digest,sha(t),size,dict(title=title,description=desc,tags=tags,categoryId=category),kids,visibility,at,short))
            except (Problem, OSError, ValueError) as e:
                errors.append(f"Row {n}: {e}")
    if errors:
        raise Problem("\n".join(errors))
    if not jobs:
        raise Problem("No jobs in CSV")
    return jobs

class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            channel TEXT, digest TEXT, fingerprint TEXT, file TEXT,
            stage TEXT, uri TEXT DEFAULT '', video_id TEXT DEFAULT '',
            PRIMARY KEY(channel,digest))""")
        self.db.commit()
    def get(self, channel, digest):
        self.db.row_factory = sqlite3.Row
        return self.db.execute("SELECT * FROM jobs WHERE channel=? AND digest=?", (channel,digest)).fetchone()
    def reserve(self, channel, job):
        self.db.execute("INSERT INTO jobs(channel,digest,fingerprint,file,stage) VALUES(?,?,?,?,?)",
                        (channel,job.digest,job.fingerprint,str(job.video),"starting"))
        self.db.commit()
    def clear_rejected_start(self, channel, digest):
        # Only for a definite quota rejection before a session URL was received.
        self.db.execute("DELETE FROM jobs WHERE channel=? AND digest=? AND stage='starting' AND uri='' AND video_id=''",
                        (channel,digest))
        self.db.commit()
    def set(self, channel, digest, stage, uri=None, video_id=None):
        self.db.execute("UPDATE jobs SET stage=?, uri=COALESCE(?,uri), video_id=COALESCE(?,video_id) WHERE channel=? AND digest=?",
                        (stage,uri,video_id,channel,digest))
        self.db.commit()
    def report(self, path):
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["channel","sha256","file","stage","video_id"])
            w.writerows(self.db.execute("SELECT channel,digest,file,stage,video_id FROM jobs"))
    def close(self):
        self.db.close()

def safe_error(resp):
    try:
        e = resp.json().get("error",{})
        reasons = ",".join(str(x.get("reason","")) for x in e.get("errors",[]))
        return f"HTTP {resp.status_code}: {reasons or e.get('status','API request failed')}"
    except (ValueError, AttributeError, TypeError):
        return f"HTTP {resp.status_code}: API request failed"

def call(session, method, url, allowed=(200,), **kw):
    try:
        resp = session.request(method,url,timeout=(30,180),allow_redirects=False,**kw)
    except Exception as exc:
        # Never print a resumable URL or bearer credential in an error.
        raise Problem(f"Network/auth error ({type(exc).__name__}); rerun to resume safely") from None
    if resp.status_code not in allowed:
        raise APIProblem(resp)
    return resp

def validate_uri(uri):
    p = urlparse(uri)
    if p.scheme != "https" or p.hostname not in ("www.googleapis.com","youtube.googleapis.com") or p.username or p.password or p.port not in (None,443):
        raise Problem("Unexpected upload session URL; stopped")
    return uri

def next_offset(resp, total):
    value = resp.headers.get("Range")
    if not value:
        return 0
    m = re.fullmatch(r"bytes=0-(\d+)",value)
    if not m or int(m.group(1))+1 > total:
        raise Problem("Invalid upload offset received")
    return int(m.group(1))+1

def upload_video(session, journal, channel, job):
    row = journal.get(channel,job.digest)
    if row is None:
        journal.reserve(channel,job)
        body = {"snippet":job.snippet,"status":{"privacyStatus":"private","selfDeclaredMadeForKids":job.kids}}
        try:
            resp = call(session,"POST",UPLOAD+"/videos",allowed=(200,201),
                        params={"uploadType":"resumable","part":"snippet,status","notifySubscribers":"false"},
                        headers={"X-Upload-Content-Length":str(job.size),
                                 "X-Upload-Content-Type":mimetypes.guess_type(job.video.name)[0] or "application/octet-stream"},
                        json=body)
        except APIProblem as exc:
            quota_reasons = {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded",
                             "rateLimitExceeded", "userRateLimitExceeded"}
            if exc.status in (403,429) and exc.reasons.intersection(quota_reasons):
                journal.clear_rejected_start(channel,job.digest)
                raise Problem(f"{exc}; upload initiation explicitly rejected. Wait for quota/limit recovery, then rerun the same queue.") from None
            raise
        uri = validate_uri(resp.headers.get("Location",""))
        journal.set(channel,job.digest,"uploading",uri=uri)
    else:
        if row["stage"] == "starting":
            raise Problem("Upload initiation outcome uncertain. Check Studio before manual reconciliation; no automatic restart.")
        uri = validate_uri(row["uri"])
    resp = call(session,"PUT",uri,allowed=(200,201,308),data=b"",
                headers={"Content-Length":"0","Content-Range":f"bytes */{job.size}"})
    with job.video.open("rb") as f:
        while resp.status_code == 308:
            start = next_offset(resp,job.size)
            if start >= job.size:
                raise Problem("Server reports all bytes but no video ID; rerun to query session")
            f.seek(start)
            data = f.read(min(CHUNK,job.size-start))
            if not data:
                raise Problem("Source file changed while uploading")
            resp = call(session,"PUT",uri,allowed=(200,201,308),data=data,
                        headers={"Content-Length":str(len(data)),
                                 "Content-Type":"application/octet-stream",
                                 "Content-Range":f"bytes {start}-{start+len(data)-1}/{job.size}"})
            if resp.status_code == 308:
                offset = next_offset(resp,job.size)
                if offset <= start:
                    raise Problem("No upload progress; rerun to resume")
                print(f"  Upload {100*offset/job.size:5.1f}%",flush=True)
    vid = resp.json().get("id")
    if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]+",vid):
        raise Problem("Upload response missing video ID; rerun to query session")
    journal.set(channel,job.digest,"uploaded",uri="",video_id=vid)
    print(f"  Upload 100% — {vid}",flush=True)
    return vid

def get_video(session, vid):
    for attempt in range(20):
        items = call(session,"GET",API+"/videos",params={"part":"status,processingDetails,snippet","id":vid}).json().get("items",[])
        if len(items)==1:
            return items[0]
        if attempt<19:
            time.sleep(15)
    if len(items)!=1:
        raise Problem("Uploaded video not visible to authorized account; check Studio and retry")
    return items[0]

def wait_processing(session, vid, channel, wait_seconds):
    deadline = time.monotonic()+wait_seconds
    while True:
        item = get_video(session,vid)
        if item.get("snippet",{}).get("channelId") != channel:
            raise Problem("Video belongs to a different channel")
        state = item.get("processingDetails",{}).get("processingStatus","unknown")
        if state == "succeeded":
            return item
        if state in ("failed","terminated") or item.get("status",{}).get("uploadStatus") in ("failed","rejected","deleted"):
            raise Problem(f"Processing failed: {state}; inspect Studio")
        if time.monotonic() >= deadline:
            raise Problem("Processing still pending. Video stays private; rerun later to finish thumbnail and visibility.")
        print(f"  Waiting for processing ({state})...",flush=True)
        time.sleep(min(20,max(0,deadline-time.monotonic())))

def matches_status(status, job):
    if job.at:
        value = status.get("publishAt","")
        try:
            return status.get("privacyStatus") == "private" and schedule(value)==job.at
        except Problem:
            return False
    return status.get("privacyStatus")==job.visibility and not status.get("publishAt")

def run_job(session,journal,channel,job,wait_seconds):
    row = journal.get(channel,job.digest)
    if row and row["fingerprint"] != job.fingerprint:
        raise Problem("Same video has different metadata/thumbnail. Refusing duplicate or silent edit; manage original in Studio.")
    if row and row["stage"] in ("done", "schedule_pending"):
        print(f"  SKIP already recorded: {row['video_id']}")
        return
    # Do not begin a new upload whose scheduled time is already too close.
    # Previously uploaded rows still use the recovery path below.
    if row is None and job.at:
        check_future(job.at)
    if not row or row["stage"] in ("starting","uploading"):
        vid = upload_video(session,journal,channel,job)
    else:
        vid = row["video_id"]
    row = journal.get(channel,job.digest)
    if row["stage"]=="uploaded":
        wait_processing(session,vid,channel,wait_seconds)
        if sha(job.thumb)!=job.thumb_digest:
            raise Problem("Thumbnail changed after preview")
        call(session,"POST",UPLOAD+"/thumbnails/set",
             params={"videoId":vid,"uploadType":"media"},
             headers={"Content-Type":"image/png" if job.thumb.suffix.lower()==".png" else "image/jpeg"},
             data=job.thumb.read_bytes())
        journal.set(channel,job.digest,"thumbnail")
        print("  Thumbnail accepted by API")
    item = get_video(session,vid)
    if item.get("snippet",{}).get("channelId")!=channel:
        raise Problem("Channel mismatch")
    current = item.get("status",{})
    if not matches_status(current,job):
        # Do not silently repeat an expired scheduling request or overwrite a manual visibility change.
        if current.get("privacyStatus")!="private" or current.get("publishAt"):
            raise Problem("Unexpected existing visibility/schedule; review in Studio")
        if job.at and datetime.fromisoformat(job.at.replace("Z", "+00:00")) <= datetime.now(UTC) + timedelta(minutes=2):
            journal.set(channel,job.digest,"schedule_pending")
            print(f"  SCHEDULE PENDING (expired): {vid}")
            return
        body = {k:current[k] for k in ("license","embeddable","publicStatsViewable","containsSyntheticMedia") if k in current}
        body.update(privacyStatus="private" if job.at else job.visibility,selfDeclaredMadeForKids=job.kids)
        if job.at:
            body["publishAt"]=job.at
        call(session,"PUT",API+"/videos",params={"part":"status"},json={"id":vid,"status":body})
        current = get_video(session,vid).get("status",{})
        if not matches_status(current,job):
            if job.at and current.get("privacyStatus")=="private" and not current.get("publishAt"):
                journal.set(channel,job.digest,"schedule_pending")
                print(f"  SCHEDULE PENDING: {vid}; verify in Studio",flush=True)
                return
            raise Problem("YouTube did not confirm desired visibility; check API project restrictions and Studio")
    journal.set(channel,job.digest,"done")
    print(f"  DONE {job.visibility}: https://youtu.be/{vid}")

def auth(client_file,token_file):
    from google.auth.transport.requests import AuthorizedSession, Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    creds = Credentials.from_authorized_user_file(str(token_file),SCOPE) if token_file.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not client_file.is_file():
            raise Problem("Missing client_secrets.json; see README setup")
        creds = InstalledAppFlow.from_client_secrets_file(str(client_file),SCOPE).run_local_server(port=0)
    tmp = token_file.with_suffix(".tmp")
    tmp.write_text(creds.to_json(),encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(token_file)
    return AuthorizedSession(creds)

def identify(session):
    items = call(session,"GET",API+"/channels",params={"part":"snippet","mine":"true"}).json().get("items",[])
    if len(items)!=1:
        raise Problem("Expected exactly one authorized YouTube channel; select correct channel during OAuth")
    return items[0]["id"], items[0]["snippet"]["title"]

def playlist_members(session, channel, name):
    matches=[]
    token=None
    while True:
        params={"part":"snippet,status","mine":"true","maxResults":50}
        if token: params["pageToken"]=token
        data=call(session,"GET",API+"/playlists",params=params).json()
        matches.extend(x for x in data.get("items",[]) if x["snippet"]["title"]==name and x["snippet"]["channelId"]==channel)
        token=data.get("nextPageToken")
        if not token: break
    if len(matches)>1: raise Problem("Multiple matching playlists; rename duplicates in Studio")
    if matches:
        pid=matches[0]["id"]
    else:
        pid=call(session,"POST",API+"/playlists",allowed=(200,201),params={"part":"snippet,status"},json={"snippet":{"title":name},"status":{"privacyStatus":"public"}}).json()["id"]
    members=set()
    token=None
    while True:
        params={"part":"contentDetails","playlistId":pid,"maxResults":50}
        if token: params["pageToken"]=token
        data=call(session,"GET",API+"/playlistItems",params=params).json()
        members.update(x["contentDetails"]["videoId"] for x in data.get("items",[]))
        token=data.get("nextPageToken")
        if not token: break
    return pid,members

def add_playlist_video(session, playlist, vid):
    pid,members=playlist
    if vid in members: return
    call(session,"POST",API+"/playlistItems",allowed=(200,201),params={"part":"snippet"},json={"snippet":{"playlistId":pid,"resourceId":{"kind":"youtube#video","videoId":vid}}})
    members.add(vid)
    print(f"  PLAYLIST ADDED: {vid}",flush=True)

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--csv",type=Path,default=ROOT/"metadata.csv")
    p.add_argument("--thumbnails",type=Path,default=ROOT/"thumbnails")
    p.add_argument("--state-dir",type=Path,default=ROOT/".state")
    p.add_argument("--client-secrets",type=Path,default=ROOT/"client_secrets.json")
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run",action="store_true",help="Offline validation (default)")
    mode.add_argument("--execute",action="store_true",help="Really upload; requires exact --channel-id")
    mode.add_argument("--whoami",action="store_true",help="OAuth and read channel ID only")
    p.add_argument("--channel-id",help="Exact target UC... channel ID")
    p.add_argument("--allow-publication",action="store_true",help="Required for public/unlisted/scheduled jobs")
    p.add_argument("--max-videos",type=int,default=None,help="Limit to first N pending jobs")
    p.add_argument("--processing-wait",type=int,default=600,help="Seconds to wait for each video to process")
    p.add_argument("--playlist",help="Create or reuse a playlist and add completed uploads")
    p.add_argument("--playlist-existing-video",action="append",default=[],help="Explicit existing video ID to add before batch")
    a=p.parse_args(argv)
    os.umask(0o077)
    try:
        if a.processing_wait<0 or (a.max_videos is not None and a.max_videos<1):
            raise Problem("Invalid wait or max videos")
        jobs=[] if a.whoami else load_jobs(a.csv.resolve(),a.thumbnails.resolve())
        if not a.whoami:
            print(f"{'LIVE' if a.execute else 'DRY RUN — no OAuth or network'}: {len(jobs)} job(s)")
            for j in jobs:
                print(f"  {j.video.name} -> {j.thumb.name} | {j.snippet['title']} | {j.visibility} {j.at}")
                if j.short:
                    print("    Short: custom thumbnail support/placement may vary")
            if not a.execute:
                for j in jobs:
                    if j.at:
                        try:
                            check_future(j.at)
                        except Problem:
                            print(f"  WARNING: {j.video.name}: schedule expired/too close; new upload will stop. Previously recorded rows may be skipped.")
                print("Input validation passed. Review any schedule warnings. No files sent to YouTube.")
                return 0
        if a.execute and not a.channel_id:
            raise Problem("Live upload requires --channel-id; use --whoami first")
        if a.execute and not a.allow_publication and any(j.visibility!="private" for j in jobs):
            raise Problem("Non-private jobs require explicit --allow-publication")
        a.state_dir.mkdir(parents=True,exist_ok=True)
        with (a.state_dir/"run.lock").open("a") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem("Another uploader is using this state directory")
            session=auth(a.client_secrets,a.state_dir/"token.json")
            channel,name=identify(session)
            print(f"Authorized channel: {name} ({channel})")
            if a.whoami:
                return 0
            if channel!=a.channel_id:
                raise Problem("Wrong channel authorized; no upload performed")
            journal=Journal(a.state_dir/"uploads.sqlite3")
            try:
                playlist=playlist_members(session,channel,a.playlist) if a.playlist else None
                if a.playlist_existing_video and not playlist: raise Problem("Existing video IDs require --playlist")
                for vid in a.playlist_existing_video:
                    if get_video(session,vid).get("snippet",{}).get("channelId")!=channel: raise Problem("Existing video channel mismatch")
                    add_playlist_video(session,playlist,vid)
                count=0
                for j in jobs:
                    row=journal.get(channel,j.digest)
                    if row and row["stage"] in ("done","schedule_pending") and row["fingerprint"]==j.fingerprint:
                        if playlist: add_playlist_video(session,playlist,row["video_id"])
                        print(f"SKIP {j.video.name} ({row['video_id']}) — {row['stage']}")
                        if row["stage"] == "schedule_pending":
                            print("  Review this video's schedule in YouTube Studio.")
                        continue
                    if a.max_videos is not None and count>=a.max_videos:
                        break
                    if sha(j.video)!=j.digest or j.video.stat().st_size!=j.size:
                        raise Problem("Video changed after preview")
                    print(f"Working: {j.video.name}",flush=True)
                    run_job(session,journal,channel,j,a.processing_wait)
                    row=journal.get(channel,j.digest)
                    if playlist and row["stage"] in ("done","schedule_pending"):
                        add_playlist_video(session,playlist,row["video_id"])
                    count+=1
                print("Selected batch finished.")
            finally:
                journal.report(a.state_dir/"upload_history.csv")
                journal.close()
            return 0
    except KeyboardInterrupt:
        print("\nStopped safely. Rerun same command to continue from journal.",file=sys.stderr)
        return 130
    except Exception as e:
        # Avoid dumping third-party exceptions containing OAuth/session secrets.
        print("STOP: "+(str(e) if isinstance(e,Problem) else f"{type(e).__name__}; review setup/files and retry"),file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
