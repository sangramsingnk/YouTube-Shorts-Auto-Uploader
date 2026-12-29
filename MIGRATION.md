# Move from the original YouTube_Auto project safely

The original archive contained the code and upload metadata, but its videos/ and thumbnails/ folders were empty. It did not contain the hidden .state directory. This new repository deliberately contains neither that campaign data nor any OAuth credentials, media or upload history.

**Do not begin a fresh upload run for an existing campaign without the original upload journal.** Otherwise the uploader cannot know which videos already exist. Your actual Mac may already have the journal even though it was absent in the supplied ZIP.

## What to retain and what was cleaned up

| Original file | Decision |
| --- | --- |
| uploader.py | Kept as the main entry point; small safety and schedule-reporting improvements |
| uploader_fixed.py | Removed: byte-for-byte identical to uploader.py |
| uploader_original.py, uploader_backup.py | Removed: obsolete versions |
| fix_continuous_upload.py, fix_visibility_v2.py, failed_patch.py, update_uploader.py | Removed: one-off patches; their intended current behavior is already present in the retained uploader |
| requirements.txt | Kept; Pillow added for thumbnail preparation |
| generate_metadata.py | Kept as a reusable queue generator with CLI flags rather than hardcoded Ayodhya filenames |
| update_metadata.py | Removed from public repo: campaign-specific merging functionality is handled for new queues by generate_metadata.py, and existing CSVs remain intact |
| rename_thumbnails.py | Kept as reusable, preview-first helper (no hardcoded home path) |
| README.md | Rewritten with complete usage, GitHub setup and quota guidance |
| tests/test_uploader.py | Kept; updated an outdated expected result and added offline coverage |
| TEST_RESULTS.txt, __pycache__, .DS_Store, __MACOSX | Removed: generated or OS-only files |
| client_secrets.json | **Keep locally and privately; never upload to GitHub** |
| metadata.csv, metadata_remaining.csv, metadata_part1_updated.csv, Ayodhya_Trip_Titles(1).csv, Ayodhya_Trip_Descriptions(1).csv, metadata_backup_*.csv | Keep locally for the active campaign; no real queue published to GitHub |
| videos/, thumbnails/ | Keep locally; repo contains empty placeholders only |
| .state/ (if present on your Mac) | **Preserve securely; required for resume / duplicate prevention** |

Original campaign data: metadata.csv contained 450 rows; metadata_remaining.csv contained parts 2–450 (449 rows) with updated titles and descriptions; metadata_part1_updated.csv held part 1 for manual review. The previous helper intended part 1 to be managed in Studio rather than re-uploaded. Check actual Studio and journal before any additional upload; the queue itself does not prove which files were successfully uploaded.

## Option A: Continue using the old project on your Mac

1. Stop any running uploader and back up the original project securely.
2. Extract this new GitHub-ready folder separately; copy only its uploader.py, requirements.txt and optional helper scripts into the old project (keep your backup). Archive/remove obsolete code later, not the journal.
3. Keep the existing .state, OAuth credentials, CSVs, media and prepared thumbnails unchanged.
4. Activate the existing virtual environment, install dependencies, and run offline tests if you copied the new tests.
5. Before any live upload, verify the existing journal and your latest CSV are correct.

Example, from the OLD folder:

```bash
python uploader.py --csv metadata_remaining.csv --dry-run
# After reviewing and confirming your journal:
caffeinate -i python uploader.py --csv metadata_remaining.csv \
  --execute --channel-id UC_REPLACE_ME --allow-publication \
  --playlist "YOUR EXISTING PLAYLIST NAME" --max-videos 50
```

Replace the placeholders with your real channel ID and existing playlist's exact name. Continue using the exact CSV and state location from your successful run, even if they differ from the example. Do not overwrite or regenerate the active queue.

## Option B: Run the clean code against your original private files

On your Mac set OLD to the real original project folder, and run these commands from the NEW repository root. This leaves the original queue, credentials, media and state outside the repository:

```bash
OLD="$HOME/Code/YouTube_Auto"
# Verify this is the real old folder before proceeding.
ls -la "$OLD"
test -f "$OLD/.state/uploads.sqlite3" || echo "STOP: original journal not found; reconcile in Studio before uploading."

python uploader.py --csv "$OLD/metadata_remaining.csv" \
  --thumbnails "$OLD/thumbnails" --dry-run

# Run only if that original journal exists, belongs to the correct channel
# and the queue/media are identical to the last run.
caffeinate -i python uploader.py \
  --csv "$OLD/metadata_remaining.csv" \
  --thumbnails "$OLD/thumbnails" \
  --client-secrets "$OLD/client_secrets.json" \
  --state-dir "$OLD/.state" \
  --execute --channel-id UC_REPLACE_ME \
  --allow-publication --playlist "YOUR EXISTING PLAYLIST NAME" --max-videos 50
```

If you previously passed a non-default --state-dir, use that exact location instead. If state is missing entirely, don't upload the active queue until you have reconciled which videos are in YouTube Studio; new SQLite files do not reconstruct prior uploads. The GitHub CI does not contain your state or run any live uploads.

## Schedule change in this version

Offline preview now warns on old dates rather than blocking the entire preview (old dates can belong to completed jobs). For a new, unrecorded scheduled job, an expired or near-expired time stops before the video upload. For an already-uploaded job, the existing schedule_pending behavior is retained; check its upload history and Studio. Completed and pending records are skipped on future runs if their fingerprints are unchanged.

For new uploads, explicit quota/limit rejection before resumable-session creation clears only that unstarted reservation. Ambiguous network failures and any existing starting records left by older versions are not automatically cleared; verify them against YouTube Studio before reconciling.
