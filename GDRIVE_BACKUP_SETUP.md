# Automated Firestore → Google Drive Backup Setup (1-Page Guide)

Formline backs up all 5 Firestore collections (`meetings`, `races`, `settlements`, `pre_race_intel`, `youtube_config`) to your personal Google Drive via GitHub Actions (`.github/workflows/backup-firestore-gdrive.yml`) using a least-privilege personal OAuth 2.0 refresh token (`drive.file` scope — **cannot** see or modify other Drive files).

- **Daily (`0 15 * * *` UTC / 2:00 AM AEDT):** 3-day rolling incremental → `daily/` (retains `14` sets)
- **Weekly (`30 15 * * 0` UTC / 2:30 AM AEDT):** full snapshot of all 5 collections + automatic `restore_firestore_backup.py --dry-run` check → `weekly/` (retains `8` sets)
- **Monthly (1st Sunday of each month):** full snapshot also copied to `monthly/` (retains `12` sets)
- Every upload writes deterministic `gzip -9` `.json.gz`, `.sha256`, and `.manifest.json`, then verifies remote byte size and `md5Checksum`.

---

## Step 1 — Enable Drive API & Publish OAuth App ("In Production")

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select project **`horse-racing-app-jl`** (or any personal project).
2. Enable **Google Drive API** (`APIs & Services → Library → Google Drive API → Enable`).
3. Configure **Google Auth Platform → Audience / OAuth Consent Screen**:
   - User Type: **External**
   - App name: `Formline Firestore Backup`, add your email as support/developer contact.
   - Scopes: add ONLY `https://www.googleapis.com/auth/drive.file`.
   - **CRITICAL:** Click **Publish App** so status is **"In Production"** (unverified personal app is fine — you will click *Advanced → Continue* once during Step 3). Leaving the app in *Testing* causes refresh tokens to expire every 7 days!
4. Create credentials (`APIs & Services → Credentials → Create Credentials → OAuth client ID`):
   - Application type: **Desktop app**
   - Name: `Formline Backup CLI`
   - Copy **Client ID** and **Client Secret**.

---

## Step 2 — Create Your Backup Folder in Google Drive

1. In [Google Drive](https://drive.google.com/), create a folder named **`Formline Backups`**.
2. Open the folder and copy the folder ID from the URL (`https://drive.google.com/drive/folders/<GDRIVE_ROOT_FOLDER_ID>`).
   *(The script automatically creates `daily/`, `weekly/`, and `monthly/` subfolders inside it.)*

---

## Step 3 — Generate Your One-Time Refresh Token Locally

Run this one-off local command in macOS Terminal (uses only Python stdlib + `requests` from `.venv`; nothing is saved to git):

```zsh
cd "/Users/julianlily/Horse Racing"
GDRIVE_CLIENT_ID="PASTE_CLIENT_ID" \
GDRIVE_CLIENT_SECRET="PASTE_CLIENT_SECRET" \
.venv/bin/python - <<'PY'
import http.server, os, urllib.parse, webbrowser, requests

cid = os.environ["GDRIVE_CLIENT_ID"]
csec = os.environ["GDRIVE_CLIENT_SECRET"]
redirect_uri = "http://127.0.0.1:8765"
code_box = {}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        code_box["code"] = (qs.get("code") or [""])[0]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Formline OAuth complete. You may close this tab.")
    def log_message(self, *args):
        pass

auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": cid,
    "redirect_uri": redirect_uri,
    "response_type": "code",
    "scope": "https://www.googleapis.com/auth/drive.file",
    "access_type": "offline",
    "prompt": "consent",
})
print("Opening browser for one-time consent...")
webbrowser.open(auth_url)
srv = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
srv.handle_request()
resp = requests.post("https://oauth2.googleapis.com/token", data={
    "code": code_box["code"],
    "client_id": cid,
    "client_secret": csec,
    "redirect_uri": redirect_uri,
    "grant_type": "authorization_code",
}, timeout=30)
resp.raise_for_status()
print("GDRIVE_REFRESH_TOKEN=" + resp.json()["refresh_token"])
PY
```

---

## Step 4 — Add the 4 GitHub Secrets & Test

```zsh
gh secret set GDRIVE_CLIENT_ID --repo julianlily8/turfedge-au
gh secret set GDRIVE_CLIENT_SECRET --repo julianlily8/turfedge-au
gh secret set GDRIVE_REFRESH_TOKEN --repo julianlily8/turfedge-au
gh secret set GDRIVE_ROOT_FOLDER_ID --repo julianlily8/turfedge-au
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
