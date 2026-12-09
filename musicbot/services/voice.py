"""Shared voice-channel state helpers."""
from __future__ import annotations

from typing import Any, Optional

from ..utils import count_members_in_voice


class VoiceService:
    """Stateless helper for querying voice channel membership and listeners."""

    def active_voice_channel(self, player: Any) -> Optional[Any]:
        vc = getattr(player, "voice_client", None)
        return getattr(vc, "channel", None) if vc is not None else None

    def is_member_in_bot_voice(self, player: Any, member: Any) -> bool:
        bot_channel = self.active_voice_channel(player)
        member_voice = getattr(member, "voice", None)
        member_channel = getattr(member_voice, "channel", None) if member_voice else None
        return bot_channel is not None and member_channel == bot_channel

    def listener_count(self, voice_channel: Any, *, exclude_bots: bool = True) -> int:
        if voice_channel is None:
            return 0
        return count_members_in_voice(voice_channel, exclude_bots=exclude_bots)


VOICE_SERVICE = VoiceService()
