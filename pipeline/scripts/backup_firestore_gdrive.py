from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import tempfile
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import requests

from pipeline.scripts._common import fetch_collection_rest
from pipeline.scripts.export_firestore_backup import COLLECTIONS
from pipeline.scripts.restore_firestore_backup import plan_restore_from_backup

SYDNEY_TZ = ZoneInfo("Australia/Sydney")
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024  # 8 MiB (multiple of 256 KiB required by Drive v3 resumable)

RETENTION_LIMITS: Dict[str, int] = {
    "daily": 14,
    "weekly": 8,
    "monthly": 12,
}

# Collections that carry a YYYY-MM-DD `date` field and support incremental windowing
DATE_SCOPED_COLLECTIONS = {"meetings", "races", "settlements", "pre_race_intel"}
BACKUP_STEM_RE = re.compile(r"^(formline_firestore_(?:daily|weekly|monthly)_\d{8}_\d{6})")


def compute_incremental_dates(
    now_utc: Optional[datetime] = None,
    window_days: int = 3,
) -> List[str]:
    """Return the last `window_days` dates in Australia/Sydney (inclusive of today)."""
    ref = (now_utc or datetime.now(timezone.utc)).astimezone(SYDNEY_TZ).date()
    days = max(1, int(window_days))
    return [(ref - timedelta(days=offset)).isoformat() for offset in reversed(range(days))]


def is_first_sunday_sydney(now_utc: Optional[datetime] = None) -> bool:
    """True when the local Australia/Sydney date is the 1st Sunday of the month (day 1..7 & Sunday)."""
    local_date = (now_utc or datetime.now(timezone.utc)).astimezone(SYDNEY_TZ).date()
    return local_date.weekday() == 6 and 1 <= local_date.day <= 7


def _doc_matches_dates(doc: Dict[str, Any], allowed_dates: set[str]) -> bool:
    d_val = str(doc.get("date") or "")[:10]
    if d_val and d_val in allowed_dates:
        return True
    doc_id = str(doc.get("_doc_id") or "")
    for dt in allowed_dates:
        if doc_id.startswith(dt):
            return True
    return False


def _stream_admin_collection(
    db: Any,
    col: str,
    allowed_dates: Optional[set[str]] = None,
) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    if allowed_dates and col in DATE_SCOPED_COLLECTIONS:
        seen_ids: set[str] = set()
        for dt in sorted(allowed_dates):
            for snap in db.collection(col).where("date", "==", dt).stream():
                if snap.id in seen_ids:
                    continue
                seen_ids.add(snap.id)
                d = snap.to_dict() or {}
                d["_doc_id"] = snap.id
                docs.append(d)
    else:
        for snap in db.collection(col).stream():
            d = snap.to_dict() or {}
            d["_doc_id"] = snap.id
            docs.append(d)
    docs.sort(key=lambda x: str(x.get("_doc_id") or ""))
    return docs


def _hash_file(path: Path) -> Tuple[str, str, int]:
    """Return (sha256_hex, md5_hex, size_bytes) in a single streaming read."""
    h_sha = hashlib.sha256()
    h_md5 = hashlib.md5()
    size = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h_sha.update(chunk)
            h_md5.update(chunk)
            size += len(chunk)
    return h_sha.hexdigest(), h_md5.hexdigest(), size


def build_local_backup_bundle(
    output_dir: Path,
    *,
    mode: str,
    tier: str,
    window_days: int = 3,
    require_all_collections: bool = False,
    now_utc: Optional[datetime] = None,
    collections_override: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """
    Create a deterministic gzip -9 Firestore archive + `.sha256` + `manifest.json` in `output_dir`.
    Returns file paths and manifest metadata.
    """
    if mode not in ("incremental", "full"):
        raise ValueError(f"Unsupported mode: {mode}")
    if tier not in RETENTION_LIMITS:
        raise ValueError(f"Unsupported tier: {tier}")

    now = now_utc or datetime.now(timezone.utc)
    sydney_now = now.astimezone(SYDNEY_TZ)
    window_dates = compute_incremental_dates(now, window_days=window_days) if mode == "incremental" else []
    allowed_set = set(window_dates) if window_dates else None

    stem = f"formline_firestore_{tier}_{sydney_now.strftime('%Y%m%d_%H%M%S')}"
    archive_path = output_dir / f"{stem}.json.gz"
    sha_path = output_dir / f"{stem}.json.gz.sha256"
    manifest_path = output_dir / f"{stem}.manifest.json"
    output_dir.mkdir(parents=True, exist_ok=True)

    store = None
    auth_mode = "override" if collections_override is not None else "rest_readonly"
    if collections_override is None and (
        os.environ.get("FIREBASE_SERVICE_ACCOUNT") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    ):
        from pipeline.src.firestore_client import FirestoreStore

        cand = FirestoreStore(dry_run=False)
        if cand.db is not None:
            store = cand
            auth_mode = "admin_sdk"

    payload: Dict[str, Any] = {
        "backup_id": stem,
        "mode": mode,
        "tier": tier,
        "exported_at_utc": now.isoformat(),
        "sydney_date": sydney_now.date().isoformat(),
        "window_dates": window_dates,
        "auth_mode": auth_mode,
        "collections": {},
        "collection_status": {},
    }

    doc_counts: Dict[str, int] = {}
    date_ranges: Dict[str, Dict[str, Optional[str]]] = {}

    for col in COLLECTIONS:
        if collections_override is not None:
            raw_docs = list(collections_override.get(col, []))
            if allowed_set and col in DATE_SCOPED_COLLECTIONS:
                docs = [d for d in raw_docs if _doc_matches_dates(d, allowed_set)]
            else:
                docs = raw_docs
            docs.sort(key=lambda x: str(x.get("_doc_id") or ""))
            payload["collections"][col] = docs
            payload["collection_status"][col] = "ok"
            doc_counts[col] = len(docs)
        elif store is not None and store.db is not None:
            docs = _stream_admin_collection(store.db, col, allowed_dates=allowed_set)
            payload["collections"][col] = docs
            payload["collection_status"][col] = "ok"
            doc_counts[col] = len(docs)
        else:
            try:
                raw_docs = fetch_collection_rest(col)
                if allowed_set and col in DATE_SCOPED_COLLECTIONS:
                    docs = [d for d in raw_docs if _doc_matches_dates(d, allowed_set)]
                else:
                    docs = raw_docs
                docs.sort(key=lambda x: str(x.get("_doc_id") or ""))
                payload["collections"][col] = docs
                payload["collection_status"][col] = "ok"
                doc_counts[col] = len(docs)
            except urllib.error.HTTPError as exc:
                if exc.code == 403 and not require_all_collections:
                    payload["collections"][col] = []
                    payload["collection_status"][col] = "403_requires_service_account"
                    doc_counts[col] = 0
                else:
                    raise

        dates = sorted(
            str(d.get("date"))[:10]
            for d in payload["collections"][col]
            if isinstance(d, dict) and d.get("date")
        )
        if dates:
            date_ranges[col] = {"min_date": dates[0], "max_date": dates[-1]}

    raw_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    # Deterministic gzip -9 (mtime=0) so identical payloads hash identically
    with open(archive_path, "wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0, fileobj=raw_fh) as gz:
            gz.write(raw_bytes)

    sha256_hex, md5_hex, compressed_bytes = _hash_file(archive_path)
    sha_path.write_text(f"{sha256_hex}  {archive_path.name}\n", encoding="utf-8")

    # Round-trip gzip integrity verification before upload
    with gzip.open(archive_path, "rb") as gz_verify:
        verified = json.loads(gz_verify.read().decode("utf-8"))
    for col in COLLECTIONS:
        if len(verified["collections"][col]) != doc_counts[col]:
            raise RuntimeError(f"Round-trip backup verification mismatch on {col}")

    manifest: Dict[str, Any] = {
        "backup_id": stem,
        "mode": mode,
        "tier": tier,
        "exported_at_utc": now.isoformat(),
        "sydney_date": sydney_now.date().isoformat(),
        "window_dates": window_dates,
        "auth_mode": auth_mode,
        "archive_filename": archive_path.name,
        "sha256_filename": sha_path.name,
        "archive_bytes": compressed_bytes,
        "uncompressed_bytes": len(raw_bytes),
        "archive_sha256": sha256_hex,
        "archive_md5": md5_hex,
        "doc_counts": doc_counts,
        "total_docs": sum(doc_counts.values()),
        "collection_status": payload["collection_status"],
        "date_ranges": date_ranges,
        "verified_gzip_roundtrip": True,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "stem": stem,
        "archive_path": archive_path,
        "sha_path": sha_path,
        "manifest_path": manifest_path,
        "manifest": manifest,
    }


def extract_backup_stem(filename: str) -> Optional[str]:
    m = BACKUP_STEM_RE.match(filename or "")
    return m.group(1) if m else None


def plan_retention_deletions(
    files: Sequence[Dict[str, Any]],
    keep_count: int,
) -> Dict[str, Any]:
    """
    Group Drive folder entries by backup stem (`formline_firestore_<tier>_YYYYMMDD_HHMMSS`),
    retain the newest `keep_count` backup sets, and return files belonging to older sets.
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    unmatched: List[str] = []
    for f in files:
        name = str(f.get("name") or "")
        stem = extract_backup_stem(name)
        if not stem:
            unmatched.append(name)
            continue
        grouped.setdefault(stem, []).append(f)

    sorted_stems = sorted(grouped.keys(), reverse=True)
    keep_stems = sorted_stems[: max(1, int(keep_count))]
    delete_stems = sorted_stems[max(1, int(keep_count)) :]

    delete_files: List[Dict[str, Any]] = []
    for stem in delete_stems:
        delete_files.extend(grouped[stem])

    return {
        "total_sets": len(sorted_stems),
        "keep_count": max(1, int(keep_count)),
        "kept_stems": keep_stems,
        "deleted_stems": delete_stems,
        "delete_files": delete_files,
        "unmatched_count": len(unmatched),
    }


def refresh_access_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    *,
    timeout: int = 30,
) -> str:
    """Exchange a personal Google OAuth 2.0 refresh token for a short-lived Drive access token."""
    resp = requests.post(
        OAUTH_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Google OAuth token refresh failed (HTTP {resp.status_code}). "
            "Check that OAuth consent screen is published 'In Production' and GDRIVE_* secrets are valid."
        )
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError("Google OAuth response did not include an access_token")
    return str(token)


def ensure_subfolder(
    access_token: str,
    parent_folder_id: str,
    folder_name: str,
    *,
    timeout: int = 30,
) -> str:
    """Find or create a named subfolder inside `parent_folder_id` using Drive v3."""
    headers = {"Authorization": f"Bearer {access_token}"}
    safe_name = folder_name.replace("'", "\\'")
    q = (
        f"name = '{safe_name}' and '{parent_folder_id}' in parents "
        f"and mimeType = '{DRIVE_FOLDER_MIME}' and trashed = false"
    )
    resp = requests.get(
        DRIVE_FILES_URL,
        headers=headers,
        params={"q": q, "fields": "files(id,name)", "pageSize": 10},
        timeout=timeout,
    )
    resp.raise_for_status()
    files = resp.json().get("files") or []
    if files:
        return str(files[0]["id"])

    create_resp = requests.post(
        DRIVE_FILES_URL,
        headers={**headers, "Content-Type": "application/json"},
        json={
            "name": folder_name,
            "mimeType": DRIVE_FOLDER_MIME,
            "parents": [parent_folder_id],
        },
        params={"fields": "id,name"},
        timeout=timeout,
    )
    create_resp.raise_for_status()
    return str(create_resp.json()["id"])


def upload_file_resumable(
    access_token: str,
    folder_id: str,
    file_path: Path,
    mime_type: str,
    *,
    target_name: Optional[str] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """
    Upload `file_path` to Google Drive via resumable upload, then read back metadata
    and verify exact byte size and MD5 checksum.
    """
    _, local_md5, total_size = _hash_file(file_path)
    upload_name = target_name or file_path.name
    init_headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": mime_type,
        "X-Upload-Content-Length": str(total_size),
    }
    init_resp = requests.post(
        DRIVE_UPLOAD_URL,
        headers=init_headers,
        params={"uploadType": "resumable", "fields": "id,name,size,md5Checksum"},
        json={"name": upload_name, "parents": [folder_id]},
        timeout=timeout,
    )
    init_resp.raise_for_status()
    session_uri = init_resp.headers.get("Location")
    if not session_uri:
        raise RuntimeError("Drive resumable upload init missing Location header")

    uploaded_meta: Optional[Dict[str, Any]] = None
    with open(file_path, "rb") as fh:
        offset = 0
        while offset < total_size or total_size == 0:
            chunk = fh.read(UPLOAD_CHUNK_BYTES)
            end = offset + len(chunk) - 1
            headers = {
                "Content-Type": mime_type,
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end}/{total_size}" if total_size > 0 else "bytes */0",
            }
            put_resp = requests.put(session_uri, headers=headers, data=chunk, timeout=timeout)
            if put_resp.status_code in (200, 201):
                uploaded_meta = put_resp.json()
                break
            if put_resp.status_code == 308:
                offset += len(chunk)
                continue
            put_resp.raise_for_status()

    if not uploaded_meta or not uploaded_meta.get("id"):
        raise RuntimeError(f"Drive resumable upload did not finalize for {upload_name}")

    # Explicit read-back metadata check
    file_id = str(uploaded_meta["id"])
    verify_resp = requests.get(
        f"{DRIVE_FILES_URL}/{file_id}",
        headers={"Authorization": f"Bearer {access_token}"},
        params={"fields": "id,name,size,md5Checksum"},
        timeout=30,
    )
    verify_resp.raise_for_status()
    remote = verify_resp.json()

    remote_size = int(remote.get("size") or -1)
    remote_md5 = str(remote.get("md5Checksum") or "").lower()
    if remote_size != total_size:
        raise RuntimeError(
            f"Drive size verification mismatch for {upload_name}: local={total_size}, remote={remote_size}"
        )
    if remote_md5 != local_md5.lower():
        raise RuntimeError(
            f"Drive MD5 verification mismatch for {upload_name}: local={local_md5}, remote={remote_md5}"
        )

    return {
        "id": file_id,
        "name": remote.get("name"),
        "size": remote_size,
        "md5Checksum": remote_md5,
        "verified": True,
    }


def list_folder_files(
    access_token: str,
    folder_id: str,
    *,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    headers = {"Authorization": f"Bearer {access_token}"}
    out: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        params: Dict[str, Any] = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "fields": "nextPageToken,files(id,name,size,md5Checksum,createdTime)",
            "pageSize": 1000,
        }
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get(DRIVE_FILES_URL, headers=headers, params=params, timeout=timeout)
        resp.raise_for_status()
        body = resp.json()
        out.extend(body.get("files") or [])
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    return out


def prune_folder_retention(
    access_token: str,
    folder_id: str,
    keep_count: int,
    *,
    dry_run: bool = False,
    timeout: int = 30,
) -> Dict[str, Any]:
    files = list_folder_files(access_token, folder_id, timeout=timeout)
    plan = plan_retention_deletions(files, keep_count=keep_count)
    deleted_ids: List[str] = []
    if not dry_run:
        headers = {"Authorization": f"Bearer {access_token}"}
        for f in plan["delete_files"]:
            fid = str(f.get("id") or "")
            if not fid:
                continue
            del_resp = requests.delete(f"{DRIVE_FILES_URL}/{fid}", headers=headers, timeout=timeout)
            if del_resp.status_code not in (200, 204, 404):
                del_resp.raise_for_status()
            deleted_ids.append(fid)
    return {
        "total_sets": plan["total_sets"],
        "keep_count": plan["keep_count"],
        "kept_stems": plan["kept_stems"],
        "deleted_stems": plan["deleted_stems"],
        "deleted_file_count": len(deleted_ids) if not dry_run else 0,
        "planned_delete_file_count": len(plan["delete_files"]),
    }


def _upload_bundle_to_tier(
    access_token: str,
    root_folder_id: str,
    tier: str,
    bundle: Dict[str, Any],
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    folder_id = ensure_subfolder(access_token, root_folder_id, tier)
    archive_path: Path = bundle["archive_path"]
    sha_path: Path = bundle["sha_path"]
    manifest_path: Path = bundle["manifest_path"]

    # If re-uploading a weekly full bundle into `monthly/`, mirror its stem prefix to `monthly`
    rename_prefix = None
    if bundle["manifest"]["tier"] != tier:
        rename_prefix = bundle["stem"].replace(f"_{bundle['manifest']['tier']}_", f"_{tier}_", 1)

    def _target(p: Path) -> str:
        if not rename_prefix:
            return p.name
        return p.name.replace(bundle["stem"], rename_prefix, 1)

    uploaded = [
        upload_file_resumable(
            access_token,
            folder_id,
            archive_path,
            "application/gzip",
            target_name=_target(archive_path),
        ),
        upload_file_resumable(
            access_token,
            folder_id,
            sha_path,
            "text/plain",
            target_name=_target(sha_path),
        ),
        upload_file_resumable(
            access_token,
            folder_id,
            manifest_path,
            "application/json",
            target_name=_target(manifest_path),
        ),
    ]
    retention = prune_folder_retention(
        access_token,
        folder_id,
        keep_count=RETENTION_LIMITS[tier],
        dry_run=dry_run,
    )
    return {
        "tier": tier,
        "folder_id": folder_id,
        "uploaded": uploaded,
        "retention": retention,
    }


def run_gdrive_backup(
    *,
    mode: str = "incremental",
    tier: Optional[str] = None,
    window_days: int = 3,
    also_monthly: bool = False,
    also_monthly_if_first_sunday: bool = False,
    verify_restore_dry_run: bool = False,
    require_all_collections: bool = False,
    dry_run: bool = False,
    keep_local_dir: Optional[str] = None,
) -> Dict[str, Any]:
    resolved_tier = tier or ("daily" if mode == "incremental" else "weekly")
    now_utc = datetime.now(timezone.utc)
    do_monthly = bool(also_monthly or (also_monthly_if_first_sunday and is_first_sunday_sydney(now_utc)))

    tmp_ctx = None
    if keep_local_dir:
        out_dir = Path(os.path.expanduser(keep_local_dir)).resolve()
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="formline_gdrive_backup_")
        out_dir = Path(tmp_ctx.name)

    try:
        bundle = build_local_backup_bundle(
            out_dir,
            mode=mode,
            tier=resolved_tier,
            window_days=window_days,
            require_all_collections=require_all_collections,
            now_utc=now_utc,
        )

        restore_check: Optional[Dict[str, Any]] = None
        if verify_restore_dry_run:
            restore_check = plan_restore_from_backup(
                str(bundle["archive_path"]),
                sha256_path=str(bundle["sha_path"]),
            )

        summary: Dict[str, Any] = {
            "dry_run": dry_run,
            "mode": mode,
            "tier": resolved_tier,
            "do_monthly": do_monthly,
            "manifest": bundle["manifest"],
            "restore_dry_run_check": restore_check,
            "uploads": [],
        }

        if dry_run:
            summary["gdrive_status"] = "skipped_dry_run"
            return summary

        client_id = (os.environ.get("GDRIVE_CLIENT_ID") or "").strip()
        client_secret = (os.environ.get("GDRIVE_CLIENT_SECRET") or "").strip()
        refresh_token = (os.environ.get("GDRIVE_REFRESH_TOKEN") or "").strip()
        root_folder_id = (os.environ.get("GDRIVE_ROOT_FOLDER_ID") or "").strip()
        missing = [
            k
            for k, v in (
                ("GDRIVE_CLIENT_ID", client_id),
                ("GDRIVE_CLIENT_SECRET", client_secret),
                ("GDRIVE_REFRESH_TOKEN", refresh_token),
                ("GDRIVE_ROOT_FOLDER_ID", root_folder_id),
            )
            if not v
        ]
        if missing:
            raise RuntimeError(
                f"Missing required Google Drive OAuth env var(s): {', '.join(missing)}. "
                "See GDRIVE_BACKUP_SETUP.md."
            )

        access_token = refresh_access_token(client_id, client_secret, refresh_token)
        tiers_to_upload = [resolved_tier]
        if do_monthly and "monthly" not in tiers_to_upload:
            tiers_to_upload.append("monthly")

        for t in tiers_to_upload:
            summary["uploads"].append(
                _upload_bundle_to_tier(access_token, root_folder_id, t, bundle, dry_run=False)
            )
        summary["gdrive_status"] = "uploaded_and_verified"
        return summary
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main() -> None:
    p = argparse.ArgumentParser(
        description="Automated Firestore backup to personal Google Drive (OAuth 2.0 drive.file)."
    )
    p.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    p.add_argument("--tier", choices=["daily", "weekly", "monthly"], default=None)
    p.add_argument("--window-days", type=int, default=3, help="Days included in incremental mode.")
    p.add_argument("--also-monthly", action="store_true", help="Also upload a copy into monthly/.")
    p.add_argument(
        "--also-monthly-if-first-sunday",
        action="store_true",
        help="Also upload a copy into monthly/ when local Sydney date is the 1st Sunday of the month.",
    )
    p.add_argument(
        "--verify-restore-dry-run",
        action="store_true",
        help="Verify archive SHA-256 and restore plan via restore_firestore_backup.py before finishing.",
    )
    p.add_argument(
        "--require-all-collections",
        action="store_true",
        help="Fail if any collection (including private pre_race_intel/youtube_config) cannot be read.",
    )
    p.add_argument("--dry-run", action="store_true", help="Build and verify bundle locally; skip Drive upload.")
    p.add_argument("--keep-local-dir", default=None, help="Optional directory to retain local archive files.")
    args = p.parse_args()

    res = run_gdrive_backup(
        mode=args.mode,
        tier=args.tier,
        window_days=args.window_days,
        also_monthly=bool(args.also_monthly),
        also_monthly_if_first_sunday=bool(args.also_monthly_if_first_sunday),
        verify_restore_dry_run=bool(args.verify_restore_dry_run),
        require_all_collections=bool(args.require_all_collections),
        dry_run=bool(args.dry_run),
        keep_local_dir=args.keep_local_dir,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
