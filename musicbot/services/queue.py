"""Shared queue mutation service for Discord commands, Slash commands, and Web Dashboard."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .. import exceptions


@dataclass(frozen=True)
class MoveResult:
    entry: Any
    source_index: int
    target_index: int


class QueueService:
    """Stateless application service for atomic queue mutations."""

    def shuffle(self, player: Any) -> int:
        """Shuffle all queued tracks and return the queue length."""
        player.playlist.shuffle()
        return len(player.playlist.entries)

    def move(self, player: Any, source_index: int, target_index: int) -> MoveResult:
        """Atomically move a queued track from 0-based ``source_index`` to ``target_index``."""
        size = len(player.playlist.entries)
        if source_index < 0 or source_index >= size or target_index < 0 or target_index >= size:
            raise exceptions.CommandError("You gave a position outside the playlist size!")
        entry = player.playlist.delete_entry_at_index(source_index)
        player.playlist.insert_entry_at_index(target_index, entry)
        return MoveResult(entry=entry, source_index=source_index, target_index=target_index)

    def clear(self, player: Any) -> int:
        """Clear all queued tracks and return the number removed."""
        count = len(player.playlist.entries)
        player.playlist.clear()
        return count


QUEUE_SERVICE = QueueService()
