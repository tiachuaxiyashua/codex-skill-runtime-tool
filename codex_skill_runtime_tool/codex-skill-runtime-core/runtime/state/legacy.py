"""Recoverable import/export of legacy JSON state."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .repository import StateRepository
from .blobs import BlobStore


class LegacyImportError(ValueError):
    def __init__(self, message: str, backup_path: Path) -> None:
        super().__init__(message)
        self.backup_path = backup_path


@dataclass(frozen=True)
class LegacyImportResult:
    source_path: Path
    backup_path: Path
    content_hash: str
    imported_count: int
    already_imported: bool


class LegacyStateMigrator:
    def __init__(self, state_root: Path, repository: StateRepository) -> None:
        self.state_root = Path(state_root).resolve()
        self.repository = repository

    def import_jobs(self, source: Path) -> LegacyImportResult:
        source = Path(source).resolve()
        content = source.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        existing = self.repository.get_import(str(source), digest)
        if existing:
            return LegacyImportResult(source, Path(existing["backup_path"]), digest, int(existing["imported_count"]), True)
        backup = self._backup(source, digest)
        try:
            payload = json.loads(content.decode("utf-8"))
            jobs = payload.get("jobs") if isinstance(payload, dict) else payload
            if not isinstance(jobs, list) or not all(isinstance(item, dict) and item.get("id") for item in jobs):
                raise ValueError("legacy jobs document must contain job objects with ids")
        except (UnicodeDecodeError, ValueError) as exc:
            raise LegacyImportError(f"cannot import {source}: {exc}", backup) from exc
        for job in jobs:
            self.repository.upsert_job(job)
        self.repository.record_import(str(source), digest, str(backup), len(jobs))
        return LegacyImportResult(source, backup, digest, len(jobs), False)

    def export_jobs(self, target: Path) -> Path:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps({"jobs": self.repository.list_jobs()}, ensure_ascii=False, indent=2), encoding="utf-8")
        json.loads(temporary.read_text(encoding="utf-8"))
        temporary.replace(target)
        return target

    def import_sessions(self, sessions_root: Path) -> LegacyImportResult:
        sessions_root = Path(sessions_root).resolve()
        digest = _directory_digest(sessions_root)
        existing = self.repository.get_import(str(sessions_root), digest)
        if existing:
            return LegacyImportResult(
                sessions_root, Path(existing["backup_path"]), digest, int(existing["imported_count"]), True
            )
        backup = self._backup_directory(sessions_root, digest)
        parsed = []
        try:
            for session_dir in sorted(path for path in sessions_root.iterdir() if path.is_dir()):
                state_path = session_dir / "session-state.json"
                if not state_path.is_file():
                    continue
                state = json.loads(state_path.read_text(encoding="utf-8"))
                if not isinstance(state, dict):
                    raise ValueError(f"invalid session state {state_path}")
                events = []
                events_path = session_dir / "events.jsonl"
                if events_path.is_file():
                    for index, line in enumerate(events_path.read_text(encoding="utf-8").splitlines(), start=1):
                        if line.strip():
                            event = json.loads(line)
                            if not isinstance(event, dict):
                                raise ValueError(f"invalid event {events_path}:{index}")
                            events.append(event)
                parsed.append((session_dir, state, events))
        except (OSError, ValueError) as exc:
            raise LegacyImportError(f"cannot import {sessions_root}: {exc}", backup) from exc

        blobs = BlobStore(self.state_root, self.repository.database)
        for session_dir, state, events in parsed:
            session_id = str(state.get("session_id") or session_dir.name)
            self.repository.upsert_session(
                session_id,
                label=str(state.get("label") or session_dir.name),
                status=str(state.get("status") or "unknown"),
                metadata=state.get("metadata") if isinstance(state.get("metadata"), dict) else {},
            )
            for index, event in enumerate(events, start=1):
                self.repository.append_event(
                    session_id,
                    str(event.get("type") or "legacy.event"),
                    str(event.get("message") or ""),
                    event.get("data") if isinstance(event.get("data"), dict) else {},
                    idempotency_key=f"legacy-{index}",
                )
            transcript = session_dir / "transcript.jsonl"
            if transcript.is_file():
                blob = blobs.put(transcript.read_bytes(), media_type="application/x-ndjson")
                blobs.add_reference(
                    hashlib.sha256(f"{session_id}\0legacy-transcript\0{blob.digest}".encode()).hexdigest(),
                    session_id,
                    blob.digest,
                    path=str(transcript),
                    media_type="application/x-ndjson",
                    provenance={"source": "legacy_import"},
                )
        self.repository.record_import(str(sessions_root), digest, str(backup), len(parsed))
        return LegacyImportResult(sessions_root, backup, digest, len(parsed), False)

    def export_sessions(self, target_root: Path) -> Path:
        target_root = Path(target_root)
        target_root.mkdir(parents=True, exist_ok=True)
        for session in self.repository.list_sessions():
            session_dir = target_root / str(session["id"])
            session_dir.mkdir(parents=True, exist_ok=True)
            _atomic_json(
                session_dir / "session-state.json",
                {"session_id": session["id"], "label": session["label"], "status": session["status"],
                 "metadata": session["metadata"]},
            )
            events = self.repository.list_events(str(session["id"]))
            target = session_dir / "events.jsonl"
            temporary = target.with_suffix(".jsonl.tmp")
            temporary.write_text("\n".join(json.dumps({"type": item["type"], "message": item["message"],
                                                       "data": item["payload"]}, ensure_ascii=False)
                                                  for item in events), encoding="utf-8")
            temporary.replace(target)
        return target_root

    def _backup(self, source: Path, digest: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = self.state_root / "backups" / f"{stamp}-{digest[:12]}" / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        manifest = target.parent / "manifest.json"
        temporary = manifest.with_suffix(".json.tmp")
        payload = {
            "source_path": str(source),
            "backup_path": str(target),
            "sha256": digest,
            "backed_up_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        json.loads(temporary.read_text(encoding="utf-8"))
        temporary.replace(manifest)
        return target

    def _backup_directory(self, source: Path, digest: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = self.state_root / "backups" / f"{stamp}-{digest[:12]}" / source.name
        shutil.copytree(source, target)
        _atomic_json(target.parent / "manifest.json", {
            "source_path": str(source), "backup_path": str(target), "sha256": digest,
            "backed_up_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        return target


def _directory_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _atomic_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    json.loads(temporary.read_text(encoding="utf-8"))
    temporary.replace(path)
