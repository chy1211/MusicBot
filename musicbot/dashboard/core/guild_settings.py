"""Bounded per-guild settings using round17's atomic settings writer."""
from __future__ import annotations
import asyncio
import json
import logging
from pathlib import Path
from ... import write_path
from musicbot.dashboard.core.stats import atomic_write

log = logging.getLogger(__name__)


class GuildSettingsStore:
    # Round17 bounded reads and atomic writes, shared by both settings.
    def __init__(self, root, validator, default):
        self.root = Path(root)
        self.validator, self.default = validator, default
        self.lock = asyncio.Lock()
        self._cache = {}

    def path(self, guild):
        gid = getattr(guild, "id", guild)
        if type(gid) is not int or gid <= 0:
            raise ValueError()
        return self.root / (str(gid) + ".json")

    def read(self, guild):
        # Small bounded reads also let direct atomic file edits take effect.
        try:
            file_path = self.path(guild)
            st = file_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
            cached = self._cache.get(file_path)
            if cached is not None and cached[0] == sig:
                return dict(cached[1])
            with file_path.open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                raise ValueError()
            value = self.validator(json.loads(raw))
            self._cache[file_path] = (sig, value)
            return dict(value)
        except FileNotFoundError:
            try:
                self._cache.pop(self.path(guild), None)
            except ValueError:
                pass
            return dict(self.default)
        except (ValueError, TypeError, OSError):
            log.warning("Guild settings unavailable; using defaults")
            return dict(self.default)

    async def put(self, guild, data):
        value = self.validator(data)
        async with self.lock:
            file_path = self.path(guild)
            await asyncio.to_thread(atomic_write, file_path, value)
            self._cache.pop(file_path, None)
        return value


def validate_vote_skip(data):
    if not isinstance(data, dict) or set(data) != {"enabled"} or type(data["enabled"]) is not bool:
        raise ValueError()
    return {"enabled": data["enabled"]}


class VoteSkipStore(GuildSettingsStore):
    def __init__(self, root=None):
        super().__init__(root if root is not None else write_path("data/web_dashboard/vote_skip"),
                         validate_vote_skip, {"enabled": True})


def vote_skip_enabled(bot, guild):
    # Native commands also work with the dashboard disabled, and with --write-dir.
    dashboard = getattr(bot, "_web_dashboard", None)
    store = getattr(dashboard, "vote_skip_store", None)
    return (store if store is not None else VoteSkipStore()).read(guild)["enabled"]
