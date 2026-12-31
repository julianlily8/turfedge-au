# Automated Firestore → Google Drive Backup Setup (Personal Mode Guide)

Formline backs up all 5 Firestore collections (`meetings`, `races`, `settlements`, `pre_race_intel`, `youtube_config`) to your personal Google Drive via GitHub Actions (`.github/workflows/backup-firestore-gdrive.yml`) using a least-privilege personal OAuth 2.0 refresh token (`drive.file` scope — **cannot** see or modify other Drive files).

- **Daily (`0 15 * * *` UTC / 2:00 AM AEDT):** 3-day rolling incremental → `daily/` (retains `14` sets)
- **Weekly (`30 15 * * 0` UTC / 2:30 AM AEDT):** full snapshot of all 5 collections + automatic `restore_firestore_backup.py --dry-run` check → `weekly/` (retains `8` sets)
- **Monthly (1st Sunday of each month):** full snapshot also copied to `monthly/` (retains `12` sets)
- Every upload writes deterministic `gzip -9` `.json.gz`, `.sha256`, and `.manifest.json`, then verifies remote byte size and `md5Checksum`.

---

## Step 1 — Create Personal Mode OAuth Client (`personal-mode-app`)

Using Google Auth Platform **Personal mode** avoids both the 7-day *Testing* refresh-token expiry and External app verification prompts:

1. Open [Google Auth Platform — Personal Mode](https://console.cloud.google.com/auth/overview/personal) and create/select your personal-mode project (e.g., **`personal-mode-app`**).
2. Enable **Google Drive API** in that project (`APIs & Services → Library → Google Drive API → Enable`).
3. Under **Google Auth Platform → Clients → Create Client**:
   - Application type: **Desktop app**
   - Name: `Formline Backup CLI`
   - Click **Download JSON** (saves `~/Downloads/client_secret_*.json`).
4. Do **NOT** create the `Formline Backups` folder manually in Drive UI! Because `drive.file` only grants access to files and folders created by this OAuth app, Step 2 creates `Formline Backups` using the minted token directly (preventing Drive API `404 File not found`).

---

## Step 2 — Mint Refresh Token, Create `Formline Backups` & Pipe All 4 Secrets to GitHub

Run this one-off local command in macOS Terminal. It automatically loads the newest `~/Downloads/client_secret_*.json` (or prompts via `getpass` if none is found), loops until `code` or `error` arrives (ignoring browser `/favicon.ico` requests), creates `Formline Backups` via the OAuth token, and pipes all 4 values directly into `gh secret set` without echoing credentials to your shell history:

```zsh
cd "/Users/julianlily/Horse Racing"
.venv/bin/python - <<'PY'
import getpass, glob, http.server, json, os, subprocess, urllib.parse, webbrowser
import requests

REPO = "julianlily8/turfedge-au"
REDIRECT_URI = "http://127.0.0.1:8765"
SCOPE = "https://www.googleapis.com/auth/drive.file"

secret_files = sorted(glob.glob(os.path.expanduser("~/Downloads/client_secret_*.json")), key=os.path.getmtime, reverse=True)
if secret_files:
    print(f"Loading OAuth client credentials from: {secret_files[0]}")
    with open(secret_files[0], "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    cfg = raw.get("installed") or raw.get("web") or raw
    cid = str(cfg["client_id"]).strip()
    csec = str(cfg["client_secret"]).strip()
else:
    cid = getpass.getpass("Paste GDRIVE_CLIENT_ID: ").strip()
    csec = getpass.getpass("Paste GDRIVE_CLIENT_SECRET: ").strip()

box = {}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        if "code" in qs:
            box["code"] = qs["code"][0]
            msg = b"Formline OAuth complete. You may close this tab."
        elif "error" in qs:
            box["error"] = qs["error"][0]
            msg = b"OAuth consent returned an error. Check your terminal."
        else:
            msg = b"Waiting for OAuth callback..."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(msg)

    def log_message(self, *args):
        pass

auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": cid,
    "redirect_uri": REDIRECT_URI,
    "response_type": "code",
    "scope": SCOPE,
    "access_type": "offline",
    "prompt": "consent",
})
print("Opening browser for one-time Personal Mode consent...")
webbrowser.open(auth_url)
srv = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
while "code" not in box and "error" not in box:
    srv.handle_request()
srv.server_close()

if "error" in box:
    raise SystemExit(f"OAuth aborted: {box['error']}")

tok_resp = requests.post(
    "https://oauth2.googleapis.com/token",
    data={
        "code": box["code"],
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    },
    timeout=30,
)
tok_resp.raise_for_status()
tok = tok_resp.json()
access_token = tok["access_token"]
refresh_token = tok.get("refresh_token")
if not refresh_token:
    raise SystemExit("No refresh_token returned — revoke prior consent at https://myaccount.google.com/permissions and retry.")

headers = {"Authorization": f"Bearer {access_token}"}
existing = requests.get(
    "https://www.googleapis.com/drive/v3/files",
    headers=headers,
    params={
        "q": "name='Formline Backups' and mimeType='application/vnd.google-apps.folder' and trashed=false",
        "fields": "files(id,name)",
    },
    timeout=30,
)
existing.raise_for_status()
files = existing.json().get("files") or []
if files:
    folder_id = files[0]["id"]
    print(f"Reusing app-owned Drive folder 'Formline Backups' ({folder_id})")
else:
    created = requests.post(
        "https://www.googleapis.com/drive/v3/files",
        headers={**headers, "Content-Type": "application/json"},
        json={"name": "Formline Backups", "mimeType": "application/vnd.google-apps.folder"},
        timeout=30,
    )
    created.raise_for_status()
    folder_id = created.json()["id"]
    print(f"Created app-owned Drive folder 'Formline Backups' ({folder_id})")

for secret_name, secret_val in (
    ("GDRIVE_CLIENT_ID", cid),
    ("GDRIVE_CLIENT_SECRET", csec),
    ("GDRIVE_REFRESH_TOKEN", refresh_token),
    ("GDRIVE_ROOT_FOLDER_ID", folder_id),
):
    subprocess.run(
        ["gh", "secret", "set", secret_name, "--repo", REPO],
        input=secret_val,
        text=True,
        check=True,
    )
    print(f"Set GitHub secret: {secret_name}")
PY
```

---

## Step 3 — Clean Up Local Secret File & Verify Workflow

Remove the downloaded OAuth JSON file interactively once the 4 GitHub secrets are set:

```zsh
rm -i ~/Downloads/client_secret_*.json
```

Then verify with a manual dry-run first, followed by a real incremental upload:

```zsh
gh workflow run backup-firestore-gdrive.yml --repo julianlily8/turfedge-au -f mode=incremental -f dry_run=true
gh workflow run backup-firestore-gdrive.yml --repo julianlily8/turfedge-au -f mode=incremental -f dry_run=false
```

---

## Restoring From a Backup (Safe Dry-Run Default)

Download the `.json.gz` and matching `.json.gz.sha256` from Google Drive, then inspect first (zero writes by default):

```zsh
PYTHONPATH=. .venv/bin/python -m pipeline.scripts.restore_firestore_backup \
  --backup ~/Downloads/formline_firestore_weekly_YYYYMMDD_HHMMSS.json.gz \
  --date 2026-12-30 \
  --collection races,settlements
```

Pass `--apply` (with `FIREBASE_SERVICE_ACCOUNT` exported) only after confirming the dry-run counts.
