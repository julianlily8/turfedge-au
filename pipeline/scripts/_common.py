from __future__ import annotations

import gzip
import json
import os
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

FIRESTORE_PROJECT = os.environ.get("FIREBASE_PROJECT_ID", "horse-racing-app-jl")
FIRESTORE_REST_BASE = (
    f"https://firestore.googleapis.com/v1/projects/{FIRESTORE_PROJECT}/databases/(default)/documents"
)
FIRESTORE_DOC_LIMIT_BYTES = 1_048_576  # 1 MiB


def _decode_rest_val(v: Dict[str, Any]) -> Any:
    if "stringValue" in v:
        return v["stringValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "booleanValue" in v:
        return bool(v["booleanValue"])
    if "nullValue" in v:
        return None
    if "timestampValue" in v:
        return v["timestampValue"]
    if "arrayValue" in v:
        return [_decode_rest_val(x) for x in v["arrayValue"].get("values", [])]
    if "mapValue" in v:
        return {k: _decode_rest_val(val) for k, val in v["mapValue"].get("fields", {}).items()}
    return None


def fetch_collection_rest(collection: str) -> List[Dict[str, Any]]:
    """Read-only single-pass Firestore REST fetch (requires zero service account credentials)."""
    docs: List[Dict[str, Any]] = []
    token: Optional[str] = None
    while True:
        qs: Dict[str, str] = {"pageSize": "300"}
        if token:
            qs["pageToken"] = token
        url = f"{FIRESTORE_REST_BASE}/{collection}?{urllib.parse.urlencode(qs)}"
        req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            data = json.loads(raw.decode("utf-8"))
        for d in data.get("documents", []):
            doc_id = d["name"].split("/")[-1]
            obj = {k: _decode_rest_val(v) for k, v in d.get("fields", {}).items()}
            obj["_doc_id"] = doc_id
            docs.append(obj)
        token = data.get("nextPageToken")
        if not token:
            break
    return docs


def load_collections(
    snapshot_json: Optional[str] = None,
    apply_mode: bool = False,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    collections: Tuple[str, ...] = ("meetings", "races", "settlements"),
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Any]:
    """
    Load (meetings, races, settlements, store):
    - In `--dry-run` mode with `--snapshot-json`: reads cached local JSON with 0 Firestore reads.
    - In `--dry-run` mode without snapshot: reads once via Firestore Admin (if configured) or read-only REST.
    - In `--apply` mode: requires real FirestoreStore(dry_run=False) with FIREBASE_SERVICE_ACCOUNT.
    When `start_date`/`end_date` and `collections` are supplied on live Firestore, uses date-scoped
    queries instead of streaming entire collections.
    """
    want = set(collections or ("meetings", "races", "settlements"))
    if apply_mode:
        from pipeline.src.firestore_client import FirestoreStore

        store = FirestoreStore(dry_run=False)
        if not store.db:
            raise RuntimeError("FIREBASE_SERVICE_ACCOUNT is required for --apply mode.")
        if snapshot_json and os.path.exists(snapshot_json):
            if str(snapshot_json).endswith(".gz"):
                with gzip.open(snapshot_json, "rt", encoding="utf-8") as f:
                    snap = json.load(f)
            else:
                with open(snapshot_json, "r", encoding="utf-8") as f:
                    snap = json.load(f)
            cols = snap.get("collections") if isinstance(snap.get("collections"), dict) else snap
            return (
                list(cols.get("meetings") or []) if "meetings" in want else [],
                list(cols.get("races") or []) if "races" in want else [],
                list(cols.get("settlements") or []) if "settlements" in want else [],
                store,
            )

        def _stream_scoped(col: str) -> List[Dict[str, Any]]:
            if col not in want:
                return []
            ref = store.db.collection(col)
            if start_date and end_date and start_date == end_date:
                ref = ref.where("date", "==", start_date)
            else:
                if start_date:
                    ref = ref.where("date", ">=", start_date)
                if end_date:
                    ref = ref.where("date", "<=", end_date)
            out: List[Dict[str, Any]] = []
            for snap in ref.stream():
                d = snap.to_dict() or {}
                d["_doc_id"] = snap.id
                out.append(d)
            return out

        return _stream_scoped("meetings"), _stream_scoped("races"), _stream_scoped("settlements"), store

    if snapshot_json and os.path.exists(snapshot_json):
        if str(snapshot_json).endswith(".gz"):
            with gzip.open(snapshot_json, "rt", encoding="utf-8") as f:
                snap = json.load(f)
        else:
            with open(snapshot_json, "r", encoding="utf-8") as f:
                snap = json.load(f)
        cols = snap.get("collections") if isinstance(snap.get("collections"), dict) else snap
        return (
            list(cols.get("meetings") or []) if "meetings" in want else [],
            list(cols.get("races") or []) if "races" in want else [],
            list(cols.get("settlements") or []) if "settlements" in want else [],
            None,
        )

    return (
        fetch_collection_rest("meetings") if "meetings" in want else [],
        fetch_collection_rest("races") if "races" in want else [],
        fetch_collection_rest("settlements") if "settlements" in want else [],
        None,
    )


def in_date_range(date_str: Optional[str], start: Optional[str], end: Optional[str]) -> bool:
    if not date_str:
        return False
    d = str(date_str)[:10]
    if start and d < start:
        return False
    if end and d > end:
        return False
    return True


def doc_size_bytes(doc: Dict[str, Any]) -> int:
    clean = {k: v for k, v in doc.items() if k != "_doc_id"}
    return len(json.dumps(clean, separators=(",", ":"), default=str).encode("utf-8"))


def commit_patches(store: Any, patches: List[Tuple[str, str, Dict[str, Any]]]) -> int:
    """Commit (collection, doc_id, patch_dict) tuples using byte-aware Firestore batches."""
    if not patches:
        return 0
    if store is None or store.db is None:
        raise RuntimeError("Cannot commit patches without an authenticated FirestoreStore.")
    db = store.db
    batch = db.batch()
    ops_in_batch = 0
    bytes_in_batch = 0
    committed = 0
    for col, doc_id, payload in patches:
        est = len(json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")) + 256
        if ops_in_batch > 0 and (ops_in_batch >= 40 or bytes_in_batch + est > 2_500_000):
            batch.commit()
            batch = db.batch()
            ops_in_batch = 0
            bytes_in_batch = 0
        ref = db.collection(col).document(doc_id)
        batch.set(ref, payload, merge=True)
        ops_in_batch += 1
        bytes_in_batch += est
        committed += 1
    if ops_in_batch > 0:
        batch.commit()
    return committed
