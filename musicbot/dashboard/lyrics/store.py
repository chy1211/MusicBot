"""Atomic bounded lyric results and server-wide calibration; no requester data."""
from __future__ import annotations
import asyncio
import json
import math
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from musicbot.dashboard.core.stats import atomic_write, normalized_url

VIDEO = re.compile(r"[A-Za-z0-9_-]{11}\Z")

def video_id(url):
    url = normalized_url(url)
    if not url.startswith("https://www.youtube.com/watch?v="):
        return ""
    value = parse_qs(urlsplit(url).query).get("v", [""])[0]
    return value if VIDEO.fullmatch(value) else ""

class LyricsStore:
    CACHE_LIMIT = 2000
    MAX_BYTES = 50 * 1024 * 1024
    MAX_FILE = 1024 * 1024
    PRUNE_INTERVAL = 60.0
    PRUNE_EVERY_WRITES = 16
    SELECTED_LIMIT_PER_GUILD = 200
    def __init__(self, root):
        self.root = Path(root)
        self.lock = asyncio.Lock()
        self.allowed = {}
        self._last_prune = 0.0
        self._writes_since_prune = 0
        self._estimated_cache_count = 0
        self._estimated_cache_bytes = 0

    @staticmethod
    def guild_id(guild):
        gid = getattr(guild, "id", guild)
        if type(gid) is not int or not 0 < gid < 10**20:
            raise ValueError()
        return str(gid)

    def path(self, area, key):
        if area not in ("cache", "analysis") or not VIDEO.fullmatch(key):
            raise ValueError()
        return self.root / area / (key+".json")

    def read(self, path):
        try:
            with path.open("rb") as stream:
                raw = stream.read(self.MAX_FILE+1)
            if len(raw) > self.MAX_FILE:
                return None
            value = json.loads(raw)
            return value if isinstance(value, dict) else None
        except (ValueError, OSError, TypeError):
            return None

    def prune(self):
        files = []
        for area in ("cache", "analysis"):
            for path in (self.root / area).glob("*.json"):
                try:
                    stat = path.stat()
                    files.append((stat.st_mtime_ns, path, stat.st_size))
                except OSError:
                    pass
        files.sort(key=lambda row: row[0])
        size, count = sum(row[2] for row in files), len(files)
        for _, path, length in files:
            if count <= self.CACHE_LIMIT and size <= self.MAX_BYTES:
                break
            try:
                path.unlink()
                size -= length; count -= 1
            except OSError:
                pass

        self._estimated_cache_count = count
        self._estimated_cache_bytes = size

    async def get(self, key, area="cache"):
        async with self.lock:
            row = await asyncio.to_thread(self.read, self.path(area, key))
            if row and type(row.get("expires")) in (int, float) and row["expires"] > time.time() and isinstance(row.get("value"), dict):
                if area == "cache" and row["value"].get("status") == "unavailable":
                    return None
                if area == "cache" and row["value"].get("status") == "not_found":
                    try:
                        if self.path(area, key).stat().st_mtime + 3*3600 <= time.time():
                            return None
                    except OSError:
                        return None
                return row["value"]
            return None

    @staticmethod
    def _write_cache(path, row):
        atomic_write(path, row)
        return path.stat().st_size

    async def put(self, key, value, ttl, area="cache"):
        if area == "cache" and value.get("status") == "unavailable":
            return
        if area == "cache" and value.get("status") == "not_found":
            ttl = min(ttl, 3*3600)
        async with self.lock:
            written_bytes = await asyncio.to_thread(self._write_cache, self.path(area, key),
                                    {"expires": time.time()+ttl, "value": value})
            self._writes_since_prune += 1
            # Conservative upper bounds: overwrites can trigger an early scan,
            # but our writes never silently bypass count/byte pressure.
            self._estimated_cache_count += 1
            self._estimated_cache_bytes += written_bytes
            now = time.monotonic()
            if (self._last_prune == 0 or self._writes_since_prune >= self.PRUNE_EVERY_WRITES
                    or now - self._last_prune >= self.PRUNE_INTERVAL
                    or self._estimated_cache_count > self.CACHE_LIMIT
                    or self._estimated_cache_bytes > self.MAX_BYTES):
                # Still off the event loop, serialized with puts under the lock.
                await asyncio.to_thread(self.prune)
                self._last_prune = time.monotonic()
                self._writes_since_prune = 0

    async def enabled(self, guild):
        gid = int(self.guild_id(guild))
        if gid not in self.allowed:
            row = await asyncio.to_thread(self.read, self.root / "settings" / (str(gid)+".json"))
            self.allowed[gid] = row.get("enabled", True) if row and type(row.get("enabled")) is bool else True
        return self.allowed[gid]

    async def set_enabled(self, guild, enabled):
        if type(enabled) is not bool:
            raise ValueError()
        async with self.lock:
            await asyncio.to_thread(atomic_write, self.root / "settings" / (self.guild_id(guild)+".json"), {"enabled": enabled})
            self.allowed[int(self.guild_id(guild))] = enabled

    def selected_path(self, guild, key):
        if not VIDEO.fullmatch(key):
            raise ValueError()
        return self.root / "selected" / self.guild_id(guild) / (key + ".json")

    async def selected(self, guild, key):
        row = await asyncio.to_thread(self.read, self.selected_path(guild, key))
        if (row and type(row.get("expires")) in (int, float)
                and row["expires"] > time.time() and isinstance(row.get("value"), dict)
                and row["value"].get("status") in ("synced", "plain", "instrumental")):
            return row["value"]
        return None

    def _write_selected(self, path, value):
        atomic_write(path, {"expires": time.time() + 7 * 86400,
                            "value": dict(value, manual_selection=True)})
        files = sorted(path.parent.glob("*.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True)
        for stale in files[self.SELECTED_LIMIT_PER_GUILD:]:
            stale.unlink()

    async def set_selected(self, guild, key, value):
        if not isinstance(value, dict) or value.get("status") not in ("synced", "plain", "instrumental"):
            raise ValueError("Only a valid lyrics result can be selected")
        async with self.lock:
            await asyncio.to_thread(self._write_selected, self.selected_path(guild, key), value)

    def offset_path(self, guild, key):
        if not VIDEO.fullmatch(key):
            raise ValueError()
        return self.root / "offsets" / self.guild_id(guild) / (key+".json")

    async def manual(self, guild, key, record_id=None):
        row = await asyncio.to_thread(self.read, self.offset_path(guild, key))
        if row and row.get("record_id") != record_id:
            return None
        value = row.get("offset") if row else None
        return float(value) if type(value) in (int, float) and math.isfinite(value) and -30 <= value <= 60 else None

    async def set_manual(self, guild, key, value, record_id=None):
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or not -30 <= value <= 60):
            raise ValueError()
        if record_id is not None and (type(record_id) is not int or not 0 < record_id < 2**63):
            raise ValueError()
        async with self.lock:
            await asyncio.to_thread(atomic_write, self.offset_path(guild, key),
                                    {"offset": value, "record_id": record_id})
