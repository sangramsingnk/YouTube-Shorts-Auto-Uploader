# Security and privacy

- Never commit client_secrets.json, OAuth token JSON, credentials, environment files, private metadata, logs, media, or the .state directory. They are intentionally excluded by .gitignore.
- Keep secure backups of the original journal and token; the journal can contain sensitive resumable upload URLs.
- Check staged files before every commit. Git ignores only untracked files, not private files already committed.
- If credentials were ever pushed or shared publicly, revoke/rotate the affected credentials or tokens in Google Cloud/Google Account, remove them from Git history, and reauthorize locally where needed. Simply deleting a tracked file is insufficient.
- Live uploads always use the authenticated channel identity and require its exact ID. Dry-run is offline. The public GitHub workflow runs offline mock API tests only; it never receives OAuth secrets.
- Use only accounts, media and playlists you are authorized to manage. Respect API quota and YouTube policies.
