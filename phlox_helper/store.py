"""Built graphs, one per person, kept on disk so a restart is instant."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

# Saved names per person: at most this many (oldest dropped first).
MAX_NAMES = 500


def _write(path: Path, data: bytes) -> None:
    """Writes a file whole or not at all: a unique temp file, then renamed."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class Built:
    owner: str
    signature: str
    version: str
    built_at: float
    seconds: float
    photos: int
    clusters: int
    links: int
    body: bytes  # gzipped JSON, sent as is


@dataclass
class OwnerState:
    built: Built | None = None
    building: bool = False
    seen_signature: str | None = None
    error: str | None = None
    wanted: threading.Event = field(default_factory=threading.Event)
    # Held while names are put on the graph and it's saved, so a rename and
    # a rebuild can't write over each other.
    lock: threading.RLock = field(default_factory=threading.RLock)


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.owners: dict[str, OwnerState] = {}
        self.lock = threading.Lock()
        for f in folder.glob("*.json.gz"):
            meta = folder / (f.name.removesuffix(".json.gz") + ".meta.json")
            try:
                m = json.loads(meta.read_text())
                b = Built(body=f.read_bytes(), **m)
                self.owners[b.owner] = OwnerState(built=b)
            except (OSError, ValueError, TypeError):
                continue

    def state(self, owner: str) -> OwnerState:
        with self.lock:
            return self.owners.setdefault(owner, OwnerState())

    # ── what you changed about clusters: names, icons, removed ──

    def _names_file(self, owner: str) -> Path:
        return self.folder / f"{owner}.names.json"

    def names(self, owner: str) -> list[dict]:
        """[{"photos": [ids], "name": "lake trip", "icon": "ti:beach",
        "removed": true}], newest last; each has photos and at least one
        of the others."""
        try:
            data = json.loads(self._names_file(owner).read_text())
        except (OSError, ValueError):
            return []
        return [
            n
            for n in data
            if isinstance(n, dict)
            and isinstance(n.get("photos"), list)
            and isinstance(n.get("name", ""), str)
            and isinstance(n.get("icon", ""), str)
            and isinstance(n.get("removed", False), bool)
            and (n.get("name") or n.get("icon") or n.get("removed"))
        ]

    def set_mark(self, owner: str, photos: list[str], **changes: str | bool) -> list[dict]:
        """Changes the cluster with these photos: name, icon or removed. An
        empty value goes back to the automatic one. Merges what was saved
        before for (mostly) the same photos, so a new icon keeps the name."""
        from .graph import overlap

        mine = set(photos)
        entry: dict = {}
        keep = []
        for n in self.names(owner):
            if overlap(set(n["photos"]), mine) >= 0.5:
                entry.update({k: v for k, v in n.items() if k != "photos"})
            else:
                keep.append(n)
        for k, v in changes.items():
            if isinstance(v, str):
                v = v.strip()[:60] if k == "name" else v.strip()
            if v:
                entry[k] = v
            else:
                entry.pop(k, None)
        if entry:
            keep.append({**entry, "photos": sorted(mine)})
        return self._save_names(owner, keep[-MAX_NAMES:])

    def set_name(self, owner: str, photos: list[str], name: str) -> list[dict]:
        """Names the cluster with these photos; an empty name forgets it."""
        return self.set_mark(owner, photos, name=name)

    def prune_names(self, owner: str, existing: set[str]) -> list[dict]:
        """Forgets names none of whose photos exist any more."""
        names = self.names(owner)
        keep = [n for n in names if existing.intersection(n["photos"])]
        return self._save_names(owner, keep) if len(keep) != len(names) else names

    def _save_names(self, owner: str, names: list[dict]) -> list[dict]:
        _write(self._names_file(owner), json.dumps(names).encode())
        return names

    def graph(self, owner: str) -> dict | None:
        b = self.state(owner).built
        return None if b is None else json.loads(gzip.decompress(b.body))

    def save(self, owner: str, signature: str, graph: dict, seconds: float) -> Built:
        doc = {k: v for k, v in graph.items() if k != "version"}
        # From the content, so a rename alone is a new version too.
        version = hashlib.sha256(owner.encode() + json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
        doc["version"] = version
        body = gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), compresslevel=6)
        b = Built(
            owner=owner,
            signature=signature,
            version=version,
            built_at=time.time(),
            seconds=round(seconds, 2),
            photos=len(graph["nodes"]),
            clusters=len(graph["clusters"]),
            links=len(graph["links"]),
            body=body,
        )
        _write(self.folder / f"{owner}.json.gz", body)
        meta = {k: v for k, v in b.__dict__.items() if k != "body"}
        _write(self.folder / f"{owner}.meta.json", json.dumps(meta).encode())
        self.state(owner).built = b
        return b
