"""Shared playback control service for Discord commands, Slash commands, and Web Dashboard."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .. import exceptions
from ..entry import LocalFilePlaylistEntry, URLPlaylistEntry


@dataclass(frozen=True)
class VolumeChange:
    old_percent: int
    new_percent: int


@dataclass(frozen=True)
class RepeatChange:
    action: str  # "loop_all_on", "loop_all_off", "loop_song_on", "loop_song_off", "already_song", "cleared_both"


class PlaybackService:
    """Stateless application service encapsulating core playback state transitions."""

    def pause(self, player: Any) -> bool:
        """Pause active playback. Returns True if paused, False if not playing."""
        if player.is_playing:
            player.pause()
            return True
        return False

    def resume(self, player: Any) -> str:
        """Resume paused playback or restart a stopped non-empty queue.

        Returns one of ``"resumed"``, ``"started_queue"``, or ``"not_paused"``.
        """
        if player.is_paused:
            player.resume()
            return "resumed"
        if player.is_stopped and player.playlist:
            player.play()
            return "started_queue"
        return "not_paused"

    def set_volume(
        self,
        player: Any,
        new_volume: str,
        *,
        config: Any,
        ssd: Optional[Any] = None,
    ) -> VolumeChange:
        """Validate and apply an absolute or relative (+/-) volume percentage (1..100)."""
        relative = bool(new_volume) and new_volume[0] in "+-"
        try:
            int_volume = int(new_volume)
        except ValueError as e:
            raise exceptions.CommandError(
                "`%(new_volume)s` is not a valid number",
                fmt_args={"new_volume": new_volume},
            ) from e

        old_volume = int(player.volume * 100)
        vol_change = 0
        if relative:
            vol_change = int_volume
            int_volume += old_volume

        if not (0 < int_volume <= 100):
            if relative:
                raise exceptions.CommandError(
                    "Unreasonable volume change provided: %(old_volume)s%(adjustment)s is %(new_volume)s.\n"
                    "Volume can only be set from 1 to 100.",
                    fmt_args={
                        "old_volume": old_volume,
                        "new_volume": old_volume + vol_change,
                        "adjustment": f"{vol_change:+}",
                    },
                )
            raise exceptions.CommandError(
                "Unreasonable volume provided: %(volume)s. Provide a value between 1 and 100.",
                fmt_args={"volume": new_volume},
            )

        player.volume = int_volume / 100.0

        previous = getattr(player, "_pending_seek", None)
        entry = player.current_entry or (previous["entry"] if previous else None)
        previous = previous if previous and previous["entry"] is entry else None
        if (
            (config.use_opus_audio or config.use_opus_probe)
            and entry
            and (player.is_playing or player.is_paused or previous)
        ):
            seekable = isinstance(entry, (URLPlaylistEntry, LocalFilePlaylistEntry))
            position = (previous["position"] if previous else player.progress) if seekable else 0.0
            paused = previous["paused"] if previous else player.is_paused
            if previous:
                player.playlist.entries = type(player.playlist.entries)(
                    item for item in player.playlist.entries if item is not entry
                )
            if seekable:
                entry.set_start_time(position)
            player._pending_seek = {
                "entry": entry,
                "position": position,
                "paused": paused,
            }
            player.playlist.insert_entry_at_index(0, entry)

            if ssd and (
                config.enable_queue_history_global
                or config.enable_queue_history_guilds
            ):
                ssd.current_playing_url = ""

            player.skip(_seek=True)

        return VolumeChange(old_percent=old_volume, new_percent=int_volume)

    def apply_repeat_option(self, player: Any, option: str = "") -> RepeatChange:
        """Apply a repeat subcommand (all/playlist/song/on/off/toggle).

        Fixes the historical bug where ``off`` only cleared ``repeatsong`` when
        both ``repeatsong`` and ``loopqueue`` were simultaneously enabled.
        """
        opt = option.lower() if option else ""
        if opt not in ("all", "playlist", "on", "off", "song", ""):
            raise exceptions.CommandError(
                "Invalid sub-command. Use the command `help repeat` for usage examples."
            )

        if opt in ("all", "playlist"):
            player.loopqueue = not player.loopqueue
            return RepeatChange("loop_all_on" if player.loopqueue else "loop_all_off")

        if opt == "song":
            player.repeatsong = not player.repeatsong
            return RepeatChange("loop_song_on" if player.repeatsong else "loop_song_off")

        if opt == "on":
            if player.repeatsong:
                return RepeatChange("already_song")
            player.repeatsong = True
            return RepeatChange("loop_song_on")

        if opt == "off":
            was_song = bool(player.repeatsong)
            was_queue = bool(player.loopqueue)
            if was_song and was_queue:
                player.repeatsong = False
                player.loopqueue = False
                return RepeatChange("cleared_both")
            if was_song:
                player.repeatsong = False
                return RepeatChange("loop_song_off")
            if was_queue:
                player.loopqueue = False
                return RepeatChange("loop_all_off")
            raise exceptions.CommandError("The player is not currently looping.")

        # Default toggle cycle: off -> song -> all -> off
        if player.repeatsong:
            player.loopqueue = True
            player.repeatsong = False
            return RepeatChange("loop_all_on")

        if player.loopqueue:
            player.loopqueue = False
            return RepeatChange(
                "loop_all_off" if len(player.playlist.entries) > 0 else "toggle_song_off"
            )

        player.repeatsong = True
        return RepeatChange("toggle_song_on")


PLAYBACK_SERVICE = PlaybackService()
