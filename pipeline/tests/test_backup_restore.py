from __future__ import annotations

import gzip
import json
import sys
import urllib.error
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from pipeline.scripts import backup_firestore_gdrive as bfg
from pipeline.scripts import export_firestore_backup as efb
from pipeline.scripts import restore_firestore_backup as rfb


class _FakeDocRef:
    def __init__(self, col: str, doc_id: str) -> None:
        self.col = col
        self.doc_id = doc_id


class _FakeCollectionRef:
    def __init__(self, name: str) -> None:
        self.name = name

    def document(self, doc_id: str) -> _FakeDocRef:
        return _FakeDocRef(self.name, doc_id)


class _FakeBatch:
    def __init__(self, db: "_InMemoryFirestoreDB") -> None:
        self._db = db
        self._ops: List[Tuple[str, _FakeDocRef, Dict[str, Any], bool]] = []

    def set(self, ref: _FakeDocRef, body: Dict[str, Any], merge: bool = False) -> None:
        self._db.set_calls.append((ref.col, ref.doc_id, merge))
        self._ops.append(("set", ref, json.loads(json.dumps(body)), merge))

    def update(self, ref: _FakeDocRef, body: Dict[str, Any]) -> None:
        self._db.update_calls.append((ref.col, ref.doc_id))
        self._ops.append(("update", ref, json.loads(json.dumps(body)), True))

    def delete(self, ref: _FakeDocRef) -> None:
        self._db.delete_calls.append((ref.col, ref.doc_id))
        self._ops.append(("delete", ref, {}, False))

    def commit(self) -> None:
        self._db.commit_calls += 1
        for op, ref, body, merge in self._ops:
            col_map = self._db.data.setdefault(ref.col, {})
            if op == "set":
                if merge and isinstance(col_map.get(ref.doc_id), dict):
                    merged = dict(col_map[ref.doc_id])
                    merged.update(body)
                    col_map[ref.doc_id] = merged
                else:
                    col_map[ref.doc_id] = body
            elif op == "delete":
                col_map.pop(ref.doc_id, None)


class _InMemoryFirestoreDB:
    def __init__(self, initial: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None) -> None:
        self.data: Dict[str, Dict[str, Dict[str, Any]]] = json.loads(json.dumps(initial or {}))
        self.set_calls: List[Tuple[str, str, bool]] = []
        self.update_calls: List[Tuple[str, str]] = []
        self.delete_calls: List[Tuple[str, str]] = []
        self.commit_calls: int = 0

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(name)

    def batch(self) -> _FakeBatch:
        return _FakeBatch(self)


def _synthetic_collections() -> Dict[str, List[Dict[str, Any]]]:
    ts_utc = datetime(2026, 12, 31, 2, 15, 30, tzinfo=timezone.utc)
    return {
        "meetings": [
            {
                "_doc_id": "2026-12-31_flemington",
                "date": "2026-12-31",
                "meeting_slug": "flemington",
                "display_name": "Flemington",
                "race_count": 1,
                "active": True,
                "abandoned": False,
                "notes": None,
                "exported_ts": ts_utc,
            }
        ],
        "races": [
            {
                "_doc_id": "flem-r1",
                "race_id": "flem-r1",
                "date": "2026-12-31",
                "race_number": 1,
                "distance": 1400,
                "settled": True,
                "race_preview": None,
                "scored_runners": [
                    {
                        "runner_number": 1,
                        "name": "They'reallsisters",
                        "jockey": "Shaun O'Donnell",
                        "composite_score": 68.42,
                        "rated_price": 3.55,
                        "is_scratched": False,
                        "audit_23pt": [{"key": "wind_impact", "score": 5.0, "populated": True}],
                    },
                    {
                        "runner_number": 2,
                        "name": "D'Argento — Café Éclair",
                        "jockey": "J. McDonald",
                        "composite_score": 61.10,
                        "rated_price": 6.25,
                        "is_scratched": False,
                        "audit_23pt": [{"key": "wind_impact", "score": 5.5, "populated": True}],
                    },
                ],
                "updated_at": ts_utc,
            }
        ],
        "settlements": [
            {
                "_doc_id": "flem-r1",
                "settlement_id": "flem-r1",
                "kind": "race",
                "date": "2026-12-31",
                "bsp_reconciled": True,
                "win_all": {
                    "runner_number": 1,
                    "runner_name": "They'reallsisters",
                    "won": True,
                    "stake": 10.0,
                    "betfair_bsp": 4.65,
                    "profit": 34.0,
                    "void": False,
                    "actual_odds_override": None,
                },
            }
        ],
        "pre_race_intel": [
            {
                "_doc_id": "2026-12-31_flemington",
                "date": "2026-12-31",
                "rss_count": 3,
                "yt_video_ids": ["abc123"],
            }
        ],
        "youtube_config": [
            {
                "_doc_id": "channels",
                "enabled": True,
                "feeds": ["Racing.com", "SENTrack"],
            }
        ],
    }


def _patch_fake_firestore_store(monkeypatch, fake_db: _InMemoryFirestoreDB, init_counter: Optional[List[int]] = None):
    import pipeline.src.firestore_client as fc

    class _FakeStore:
        def __init__(self, dry_run: bool = False, local_dir: Optional[str] = None) -> None:
            if init_counter is not None:
                init_counter.append(1)
            self.dry_run = dry_run
            self.db = fake_db

    monkeypatch.setattr(fc, "FirestoreStore", _FakeStore)


def test_backup_restore_full_roundtrip_fidelity(tmp_path: Path, monkeypatch):
    """Full 5-collection round-trip preserves counts, types, UTF-8/apostrophes, nulls, and timestamps."""
    dataset = _synthetic_collections()
    fixed_now = datetime(2026, 12, 31, 14, 0, 0, tzinfo=timezone.utc)

    bundle = bfg.build_local_backup_bundle(
        tmp_path,
        mode="full",
        tier="weekly",
        require_all_collections=True,
        now_utc=fixed_now,
        collections_override=dataset,
    )
    archive_path: Path = bundle["archive_path"]
    sha_path: Path = bundle["sha_path"]
    manifest_path: Path = bundle["manifest_path"]

    assert archive_path.exists() and sha_path.exists() and manifest_path.exists()
    sha_line = sha_path.read_text(encoding="utf-8").strip()
    assert sha_line.endswith(f"  {archive_path.name}")
    assert len(sha_line.split()[0]) == 64

    sha_info = rfb.verify_archive_sha256(archive_path, sha256_path=sha_path)
    assert sha_info["sha256_verified"] is True

    # Dry-run plan check
    plan = rfb.plan_restore_from_backup(str(archive_path), sha256_path=str(sha_path))
    assert plan["mode"] == "dry_run"
    assert plan["sha256_verified"] is True
    assert plan["total_docs_in_archive"] == 5
    assert plan["selected_docs"] == 5
    assert plan["archive_counts"] == {c: 1 for c in efb.COLLECTIONS}
    assert plan["selected_counts"] == {c: 1 for c in efb.COLLECTIONS}
    assert plan["batches_planned"] == 1
    assert plan["batches_committed"] == 0

    # Apply into in-memory Firestore DB and verify key-level fidelity
    fake_db = _InMemoryFirestoreDB()
    _patch_fake_firestore_store(monkeypatch, fake_db)
    applied = rfb.apply_restore_from_backup(str(archive_path), sha256_path=str(sha_path), merge=False)

    assert applied["mode"] == "apply"
    assert applied["batches_committed"] == 1
    assert set(fake_db.data.keys()) == set(efb.COLLECTIONS)

    restored_race = fake_db.data["races"]["flem-r1"]
    assert "_doc_id" not in restored_race
    assert restored_race["distance"] == 1400
    assert restored_race["settled"] is True
    assert restored_race["race_preview"] is None
    assert restored_race["scored_runners"][0]["name"] == "They'reallsisters"
    assert restored_race["scored_runners"][0]["jockey"] == "Shaun O'Donnell"
    assert restored_race["scored_runners"][0]["composite_score"] == 68.42
    assert restored_race["scored_runners"][1]["name"] == "D'Argento — Café Éclair"
    assert restored_race["scored_runners"][0]["audit_23pt"] == [{"key": "wind_impact", "score": 5.0, "populated": True}]
    # Timezone-aware datetime serializes cleanly via default=str
    assert restored_race["updated_at"] == "2026-12-31 02:15:30+00:00"

    restored_settle = fake_db.data["settlements"]["flem-r1"]
    assert restored_settle["win_all"]["betfair_bsp"] == 4.65
    assert restored_settle["win_all"]["void"] is False
    assert restored_settle["win_all"]["actual_odds_override"] is None


def test_restore_rejects_1byte_tamper_and_mismatched_sha256_before_any_write(tmp_path: Path, monkeypatch):
    """1-byte archive corruption or mismatched .sha256 aborts cleanly BEFORE touching Firestore."""
    bundle = bfg.build_local_backup_bundle(
        tmp_path,
        mode="full",
        tier="daily",
        collections_override=_synthetic_collections(),
    )
    archive_path: Path = bundle["archive_path"]
    sha_path: Path = bundle["sha_path"]
    clean_bytes = archive_path.read_bytes()
    clean_sha = sha_path.read_text(encoding="utf-8")

    fake_db = _InMemoryFirestoreDB()
    init_calls: List[int] = []
    _patch_fake_firestore_store(monkeypatch, fake_db, init_counter=init_calls)

    # (A) Mutate 1 byte in .json.gz with companion .sha256 present -> ValueError before any Firestore call
    corrupted = bytearray(clean_bytes)
    corrupted[len(corrupted) // 2] ^= 0xFF
    archive_path.write_bytes(bytes(corrupted))

    with pytest.raises(ValueError, match="SHA-256 verification FAILED"):
        rfb.plan_restore_from_backup(str(archive_path))
    with pytest.raises(ValueError, match="SHA-256 verification FAILED"):
        rfb.apply_restore_from_backup(str(archive_path))

    # (B) Mutated .json.gz even WITHOUT companion .sha256 -> fails decompression/parse before any write
    sha_path.unlink()
    with pytest.raises((gzip.BadGzipFile, zlib.error, EOFError, OSError, json.JSONDecodeError)):
        rfb.apply_restore_from_backup(str(archive_path))

    # (C) Valid .json.gz paired with mismatched .sha256 -> ValueError before any write
    archive_path.write_bytes(clean_bytes)
    sha_path.write_text(("0" * 64) + f"  {archive_path.name}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 verification FAILED"):
        rfb.apply_restore_from_backup(str(archive_path))

    # CLI entry point also aborts with non-zero error on checksum mismatch
    monkeypatch.setattr(sys, "argv", ["restore_firestore_backup.py", "--backup", str(archive_path), "--apply"])
    with pytest.raises(ValueError, match="SHA-256 verification FAILED"):
        rfb.main()

    assert init_calls == []
    assert fake_db.set_calls == []
    assert fake_db.commit_calls == 0
    assert clean_sha  # keep lint clean


def test_require_all_collections_fails_loudly_on_403_without_writing_incomplete_backup(tmp_path: Path, monkeypatch):
    """--require-all-collections must abort on inaccessible private collections with 0 archive files written."""
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)

    dataset = _synthetic_collections()

    def _mock_rest(col: str) -> List[Dict[str, Any]]:
        if col == "pre_race_intel":
            raise urllib.error.HTTPError(
                f"https://firestore.googleapis.com/v1/projects/test/databases/(default)/documents/{col}",
                403,
                "Forbidden",
                {},
                None,
            )
        return list(dataset[col])

    monkeypatch.setattr(bfg, "fetch_collection_rest", _mock_rest)
    monkeypatch.setattr(efb, "fetch_collection_rest", _mock_rest)

    # 1. backup_firestore_gdrive with require_all_collections=True -> fails loudly, 0 files written
    strict_dir = tmp_path / "strict"
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        bfg.build_local_backup_bundle(strict_dir, mode="full", tier="weekly", require_all_collections=True)
    assert exc_info.value.code == 403
    assert list(strict_dir.glob("*.json.gz")) == []
    assert list(strict_dir.glob("*.sha256")) == []

    # 2. export_firestore_backup with require_all_collections=True -> fails loudly, 0 files written
    strict_export = tmp_path / "strict_export.json.gz"
    with pytest.raises(urllib.error.HTTPError) as exc_info2:
        efb.export_firestore_backup(str(strict_export), require_all_collections=True)
    assert exc_info2.value.code == 403
    assert not strict_export.exists()
    assert not Path(f"{strict_export}.sha256").exists()

    # 3. With require_all_collections=False -> succeeds and explicitly records 403 status (never silently ok)
    relaxed_dir = tmp_path / "relaxed"
    bundle = bfg.build_local_backup_bundle(relaxed_dir, mode="full", tier="weekly", require_all_collections=False)
    assert bundle["manifest"]["collection_status"]["pre_race_intel"] == "403_requires_service_account"
    assert bundle["manifest"]["doc_counts"]["pre_race_intel"] == 0
    assert bundle["manifest"]["doc_counts"]["races"] == 1


def test_restore_dry_run_guarantees_zero_firestore_writes(tmp_path: Path, monkeypatch, capsys):
    """Under --dry-run (and default CLI args), FirestoreStore is never initialized and write counts are 0."""
    bundle = bfg.build_local_backup_bundle(
        tmp_path,
        mode="full",
        tier="weekly",
        collections_override=_synthetic_collections(),
    )
    fake_db = _InMemoryFirestoreDB()
    init_calls: List[int] = []
    _patch_fake_firestore_store(monkeypatch, fake_db, init_counter=init_calls)

    # Explicit --dry-run CLI invocation
    monkeypatch.setattr(
        sys,
        "argv",
        ["restore_firestore_backup.py", "--backup", str(bundle["archive_path"]), "--dry-run"],
    )
    rfb.main()
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry_run"
    assert out["sha256_verified"] is True
    assert out["batches_committed"] == 0
    assert out["selected_docs"] == 5

    # Default CLI invocation (omitting --apply and --dry-run) must ALSO stay strictly read-only
    monkeypatch.setattr(sys, "argv", ["restore_firestore_backup.py", "--backup", str(bundle["archive_path"])])
    rfb.main()
    out2 = json.loads(capsys.readouterr().out)
    assert out2["mode"] == "dry_run"
    assert out2["batches_committed"] == 0

    assert init_calls == []
    assert fake_db.set_calls == []
    assert fake_db.update_calls == []
    assert fake_db.delete_calls == []
    assert fake_db.commit_calls == 0


def test_restore_apply_overwrite_vs_merge_idempotency_and_batch_chunking(tmp_path: Path, monkeypatch):
    """Verify default overwrite (merge=False), idempotency, --merge preservation, selective filtering, and >40-op batching."""
    dataset = _synthetic_collections()
    # Add 44 extra race docs (total 45 in `races`, 49 overall) to verify MAX_OPS_PER_BATCH=40 chunking
    for idx in range(2, 46):
        dataset["races"].append(
            {
                "_doc_id": f"flem-r{idx}",
                "race_id": f"flem-r{idx}",
                "date": "2026-12-30" if idx % 2 == 0 else "2026-12-31",
                "race_number": idx,
            }
        )
    bundle = bfg.build_local_backup_bundle(tmp_path, mode="full", tier="weekly", collections_override=dataset)
    archive = str(bundle["archive_path"])

    # Pre-seed existing doc with drifted status + post-backup extra field
    fake_db = _InMemoryFirestoreDB(
        initial={
            "races": {
                "flem-r1": {
                    "race_id": "flem-r1",
                    "date": "2026-12-31",
                    "settled": False,
                    "extra_post_backup_key": "should-disappear-on-overwrite",
                }
            }
        }
    )
    _patch_fake_firestore_store(monkeypatch, fake_db)

    # 1. Default merge=False replaces doc completely & splits 49 docs into 2 batches (40 + 9)
    res1 = rfb.apply_restore_from_backup(archive, merge=False)
    assert res1["batches_planned"] == 2
    assert res1["batches_committed"] == 2
    assert fake_db.commit_calls == 2
    assert fake_db.data["races"]["flem-r1"]["settled"] is True
    assert "extra_post_backup_key" not in fake_db.data["races"]["flem-r1"]
    snapshot_after_first = json.loads(json.dumps(fake_db.data))

    # 2. Repeating restore is strictly idempotent
    res2 = rfb.apply_restore_from_backup(archive, merge=False)
    assert res2["batches_committed"] == 2
    assert fake_db.data == snapshot_after_first

    # 3. Selective --collection + --date restore with merge=True preserves unrelated fields
    fake_db.data["races"]["flem-r1"]["extra_post_backup_key"] = "keep-on-merge"
    fake_db.data["races"]["flem-r1"]["settled"] = False
    res_merge = rfb.apply_restore_from_backup(
        archive,
        collections=["races"],
        exact_date="2026-12-31",
        merge=True,
    )
    assert res_merge["merge"] is True
    assert res_merge["selected_counts"] == {"races": 23}
    assert fake_db.data["races"]["flem-r1"]["settled"] is True
    assert fake_db.data["races"]["flem-r1"]["extra_post_backup_key"] == "keep-on-merge"


def test_gdrive_backup_dry_run_makes_zero_drive_api_calls(tmp_path: Path, monkeypatch):
    """run_gdrive_backup(..., verify_restore_dry_run=True, dry_run=True) completes round-trip check with 0 Drive calls."""
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    dataset = _synthetic_collections()
    monkeypatch.setattr(bfg, "fetch_collection_rest", lambda col: list(dataset[col]))

    def _forbid_network(*args, **kwargs):
        raise AssertionError("Google Drive / external HTTP must NEVER be called in dry_run mode")

    monkeypatch.setattr(bfg.requests, "post", _forbid_network)
    monkeypatch.setattr(bfg.requests, "get", _forbid_network)
    monkeypatch.setattr(bfg.requests, "put", _forbid_network)
    monkeypatch.setattr(bfg.requests, "delete", _forbid_network)

    summary = bfg.run_gdrive_backup(
        mode="full",
        tier="weekly",
        verify_restore_dry_run=True,
        require_all_collections=True,
        dry_run=True,
        keep_local_dir=str(tmp_path),
    )
    assert summary["gdrive_status"] == "skipped_dry_run"
    assert summary["uploads"] == []
    assert summary["manifest"]["verified_gzip_roundtrip"] is True
    assert summary["restore_dry_run_check"]["sha256_verified"] is True
    assert summary["restore_dry_run_check"]["batches_committed"] == 0
    assert summary["restore_dry_run_check"]["selected_docs"] == 5
