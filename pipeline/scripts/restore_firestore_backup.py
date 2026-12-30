from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_OPS_PER_BATCH = 40
MAX_BYTES_PER_BATCH = int(2.5 * 1024 * 1024)  # 2.5 MiB safety ceiling (well under Firestore 10 MiB limit)


def verify_archive_sha256(archive_path: Path, sha256_path: Optional[Path] = None) -> Dict[str, Any]:
    """Verify archive SHA-256 against companion `.sha256` file when available."""
    h = hashlib.sha256()
    with open(archive_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    actual = h.hexdigest().lower()

    resolved_sha = sha256_path
    if resolved_sha is None:
        candidate = Path(f"{archive_path}.sha256")
        if candidate.exists():
            resolved_sha = candidate

    if resolved_sha is None:
        return {
            "sha256_actual": actual,
            "sha256_expected": None,
            "sha256_verified": False,
            "sha256_file": None,
        }

    raw_line = resolved_sha.read_text(encoding="utf-8").strip()
    expected = raw_line.split()[0].lower() if raw_line else ""
    if not expected or actual != expected:
        raise ValueError(
            f"SHA-256 verification FAILED for {archive_path.name}: expected={expected or '<empty>'}, actual={actual}"
        )

    return {
        "sha256_actual": actual,
        "sha256_expected": expected,
        "sha256_verified": True,
        "sha256_file": str(resolved_sha),
    }


def chunk_restore_ops(
    ops: Sequence[Tuple[str, str, Dict[str, Any]]],
    *,
    max_ops: int = MAX_OPS_PER_BATCH,
    max_bytes: int = MAX_BYTES_PER_BATCH,
) -> List[List[Tuple[str, str, Dict[str, Any]]]]:
    """Split `(collection, doc_id, body)` tuples into safe Firestore batch chunks."""
    batches: List[List[Tuple[str, str, Dict[str, Any]]]] = []
    cur: List[Tuple[str, str, Dict[str, Any]]] = []
    cur_bytes = 0

    for item in ops:
        _, _, body = item
        est_bytes = len(json.dumps(body, separators=(",", ":"), default=str).encode("utf-8"))
        if cur and (len(cur) >= max_ops or cur_bytes + est_bytes > max_bytes):
            batches.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(item)
        cur_bytes += est_bytes

    if cur:
        batches.append(cur)
    return batches


def _doc_matches_date_filter(
    doc: Dict[str, Any],
    doc_id: str,
    *,
    exact_date: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
) -> bool:
    if not exact_date and not start_date and not end_date:
        return True
    d_val = str(doc.get("date") or "")[:10]
    if not d_val and len(doc_id) >= 10 and doc_id[4:5] == "-" and doc_id[7:8] == "-":
        d_val = doc_id[:10]
    if not d_val:
        return False
    if exact_date and d_val != exact_date:
        return False
    if start_date and d_val < start_date:
        return False
    if end_date and d_val > end_date:
        return False
    return True


def _load_and_select_ops(
    backup_path: str,
    *,
    sha256_path: Optional[str] = None,
    collections: Optional[Sequence[str]] = None,
    exact_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Tuple[str, str, Dict[str, Any]]], Dict[str, int], Dict[str, int]]:
    archive = Path(os.path.expanduser(backup_path)).resolve()
    if not archive.exists():
        raise FileNotFoundError(f"Backup archive not found: {archive}")

    sha_file = Path(os.path.expanduser(sha256_path)).resolve() if sha256_path else None
    sha_info = verify_archive_sha256(archive, sha256_path=sha_file)

    with gzip.open(archive, "rb") as gz:
        data = json.loads(gz.read().decode("utf-8"))

    col_map = data.get("collections")
    if not isinstance(col_map, dict):
        raise ValueError("Backup JSON missing top-level 'collections' object")

    allowed_cols = set(c.strip() for c in collections if c.strip()) if collections else None
    ops: List[Tuple[str, str, Dict[str, Any]]] = []
    archive_counts: Dict[str, int] = {}
    selected_counts: Dict[str, int] = {}

    for col_name, raw_docs in col_map.items():
        if not isinstance(raw_docs, list):
            continue
        archive_counts[col_name] = len(raw_docs)
        if allowed_cols is not None and col_name not in allowed_cols:
            continue

        count = 0
        for raw in raw_docs:
            if not isinstance(raw, dict):
                continue
            doc_id = str(raw.get("_doc_id") or "").strip()
            if not doc_id:
                continue
            if not _doc_matches_date_filter(
                raw,
                doc_id,
                exact_date=exact_date,
                start_date=start_date,
                end_date=end_date,
            ):
                continue
            body = {k: v for k, v in raw.items() if k != "_doc_id"}
            ops.append((col_name, doc_id, body))
            count += 1
        selected_counts[col_name] = count

    meta = {
        "backup_path": str(archive),
        "exported_at_utc": data.get("exported_at_utc"),
        "archive_auth_mode": data.get("auth_mode"),
        **sha_info,
    }
    return meta, ops, archive_counts, selected_counts


def plan_restore_from_backup(
    backup_path: str,
    *,
    sha256_path: Optional[str] = None,
    collections: Optional[Sequence[str]] = None,
    exact_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Read-only SHA-256 verification and restore batch plan (ZERO Firestore writes)."""
    meta, ops, archive_counts, selected_counts = _load_and_select_ops(
        backup_path,
        sha256_path=sha256_path,
        collections=collections,
        exact_date=exact_date,
        start_date=start_date,
        end_date=end_date,
    )
    batches = chunk_restore_ops(ops)
    return {
        "mode": "dry_run",
        **meta,
        "total_docs_in_archive": sum(archive_counts.values()),
        "archive_counts": archive_counts,
        "selected_docs": len(ops),
        "selected_counts": selected_counts,
        "date_filter": {
            "exact_date": exact_date,
            "start_date": start_date,
            "end_date": end_date,
        },
        "batches_planned": len(batches),
        "batches_committed": 0,
    }


def apply_restore_from_backup(
    backup_path: str,
    *,
    sha256_path: Optional[str] = None,
    collections: Optional[Sequence[str]] = None,
    exact_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    merge: bool = False,
) -> Dict[str, Any]:
    """Apply a verified restore archive to Firestore in <=40-op / <=2.5 MiB batches."""
    meta, ops, archive_counts, selected_counts = _load_and_select_ops(
        backup_path,
        sha256_path=sha256_path,
        collections=collections,
        exact_date=exact_date,
        start_date=start_date,
        end_date=end_date,
    )
    batches = chunk_restore_ops(ops)

    from pipeline.src.firestore_client import FirestoreStore

    store = FirestoreStore(dry_run=False)
    if store.db is None:
        raise RuntimeError(
            "Firestore Admin SDK unavailable. Export FIREBASE_SERVICE_ACCOUNT before running --apply."
        )

    committed = 0
    for chunk in batches:
        batch = store.db.batch()
        for col_name, doc_id, body in chunk:
            ref = store.db.collection(col_name).document(doc_id)
            batch.set(ref, body, merge=merge)
        batch.commit()
        committed += 1

    return {
        "mode": "apply",
        "merge": merge,
        **meta,
        "total_docs_in_archive": sum(archive_counts.values()),
        "archive_counts": archive_counts,
        "selected_docs": len(ops),
        "selected_counts": selected_counts,
        "date_filter": {
            "exact_date": exact_date,
            "start_date": start_date,
            "end_date": end_date,
        },
        "batches_planned": len(batches),
        "batches_committed": committed,
    }


def main() -> None:
    p = argparse.ArgumentParser(
        description="Verify and selectively restore a Formline Firestore .json.gz backup (defaults to --dry-run)."
    )
    p.add_argument("--backup", required=True, help="Path to .json.gz Firestore backup file.")
    p.add_argument("--sha256", default=None, help="Optional explicit path to .sha256 checksum file.")
    p.add_argument(
        "--collection",
        action="append",
        default=None,
        help="Collection(s) to restore (comma-separated or repeatable; defaults to all in archive).",
    )
    p.add_argument("--date", default=None, help="Exact YYYY-MM-DD date filter.")
    p.add_argument("--start-date", default=None, help="Inclusive YYYY-MM-DD start date filter.")
    p.add_argument("--end-date", default=None, help="Inclusive YYYY-MM-DD end date filter.")
    p.add_argument("--merge", action="store_true", help="Use Firestore merge=True instead of full document replace.")
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Verify checksum and print restore plan without writing (default).",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="Actually commit the restore batches to Firestore (overrides --dry-run).",
    )
    args = p.parse_args()

    cols: Optional[List[str]] = None
    if args.collection:
        cols = []
        for entry in args.collection:
            cols.extend(part.strip() for part in str(entry).split(",") if part.strip())

    if args.apply:
        res = apply_restore_from_backup(
            args.backup,
            sha256_path=args.sha256,
            collections=cols,
            exact_date=args.date,
            start_date=args.start_date,
            end_date=args.end_date,
            merge=bool(args.merge),
        )
    else:
        res = plan_restore_from_backup(
            args.backup,
            sha256_path=args.sha256,
            collections=cols,
            exact_date=args.date,
            start_date=args.start_date,
            end_date=args.end_date,
        )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
