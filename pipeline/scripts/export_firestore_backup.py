from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import fetch_collection_rest

COLLECTIONS: Tuple[str, ...] = (
    "meetings",
    "races",
    "settlements",
    "pre_race_intel",
    "youtube_config",
)


def _stream_admin_collection(db: Any, col: str) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    for snap in db.collection(col).stream():
        d = snap.to_dict() or {}
        d["_doc_id"] = snap.id
        docs.append(d)
    docs.sort(key=lambda x: str(x.get("_doc_id") or ""))
    return docs


def export_firestore_backup(
    output_path: str,
    require_all_collections: bool = False,
) -> Dict[str, Any]:
    """
    Export Firestore collections into a deterministic gzip-compressed JSON backup
    with a companion `.sha256` checksum file and doc-count manifest.

    Uses Firebase Admin SDK (`FIREBASE_SERVICE_ACCOUNT`) whenever configured so all 5
    collections (including private `pre_race_intel` & `youtube_config`) are captured.
    Falls back to read-only Firestore REST API for public collections when run locally
    without service account credentials (clearly recording 403-protected collections in
    the manifest rather than silently pretending they were empty).
    """
    out_file = Path(os.path.expanduser(output_path)).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)
    sha_file = Path(f"{out_file}.sha256")

    store = None
    auth_mode = "rest_readonly"
    if os.environ.get("FIREBASE_SERVICE_ACCOUNT") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        from pipeline.src.firestore_client import FirestoreStore

        cand = FirestoreStore(dry_run=False)
        if cand.db is not None:
            store = cand
            auth_mode = "admin_sdk"

    payload: Dict[str, Any] = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "auth_mode": auth_mode,
        "collections": {},
        "collection_status": {},
    }

    doc_counts: Dict[str, int] = {}
    date_ranges: Dict[str, Dict[str, Optional[str]]] = {}

    for col in COLLECTIONS:
        if store is not None and store.db is not None:
            docs = _stream_admin_collection(store.db, col)
            payload["collections"][col] = docs
            payload["collection_status"][col] = "ok"
            doc_counts[col] = len(docs)
        else:
            try:
                docs = fetch_collection_rest(col)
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
    with gzip.open(out_file, "wb", compresslevel=6) as gz:
        gz.write(raw_bytes)

    # Verify gzip integrity by reading back & hashing compressed archive
    h = hashlib.sha256()
    with open(out_file, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    sha_file.write_text(f"{digest}  {out_file.name}\n", encoding="utf-8")

    # Round-trip parse verification
    with gzip.open(out_file, "rb") as gz_verify:
        verified = json.loads(gz_verify.read().decode("utf-8"))
    for col in COLLECTIONS:
        assert len(verified["collections"][col]) == doc_counts[col], f"Backup verify mismatch on {col}"

    compressed_bytes = out_file.stat().st_size
    return {
        "backup_path": str(out_file),
        "sha256_path": str(sha_file),
        "sha256": digest,
        "auth_mode": auth_mode,
        "uncompressed_mb": round(len(raw_bytes) / (1024 * 1024), 2),
        "compressed_mb": round(compressed_bytes / (1024 * 1024), 2),
        "doc_counts": doc_counts,
        "collection_status": payload["collection_status"],
        "date_ranges": date_ranges,
        "verified_gzip_roundtrip": True,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Export immutable gzipped Firestore backup with SHA-256 verification.")
    p.add_argument(
        "--output",
        default="~/formline_backup_pre_audit_fix_20261230.json.gz",
        help="Output .json.gz backup path (outside git).",
    )
    p.add_argument(
        "--require-all",
        action="store_true",
        help="Fail if private collections (pre_race_intel, youtube_config) cannot be read.",
    )
    args = p.parse_args()
    res = export_firestore_backup(args.output, require_all_collections=bool(args.require_all))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
