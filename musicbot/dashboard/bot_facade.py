"""Facade isolating the Web Dashboard layer from direct MusicBot internals."""
from __future__ import annotations

from typing import Any

from ..services import PLAYBACK_SERVICE, QUEUE_SERVICE, VOICE_SERVICE


class BotFacade:
    """Typed boundary between dashboard HTTP routes and the Discord MusicBot instance.

    All lookups delegate dynamically to the underlying bot instance so unit tests
    patching attributes on ``bot`` and future Milestone C service extraction work
    without duplicating state.
    """

    def __init__(self, bot: Any):
        self._bot = bot

    @property
    def raw(self) -> Any:
        return self._bot

    @property
    def config(self) -> Any:
        return self._bot.config

    @property
    def permissions(self) -> Any:
        return self._bot.permissions

    @property
    def downloader(self) -> Any:
        return self._bot.downloader

    @property
    def server_data(self) -> Any:
        return self._bot.server_data

    @property
    def guilds(self) -> Any:
        return self._bot.guilds

    def is_available(self) -> bool:
        return bool(
            self._bot.is_ready()
            and self._bot.init_ok
            and not self._bot.logout_called
        )

    def get_guild(self, guild_id: int) -> Any:
        return self._bot.get_guild(guild_id)

    def get_player_in(self, guild: Any) -> Any:
        return self._bot.get_player_in(guild)

    async def get_player(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.get_player(*args, **kwargs)

    def check_song_blocklist(self, *args: Any, **kwargs: Any) -> Any:
        return self._bot._do_song_blocklist_check(*args, **kwargs)

    async def check_ignore_non_voice(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot._check_ignore_non_voice(*args, **kwargs)

    async def serialize_queue(self, guild: Any, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.serialize_queue(guild, *args, **kwargs)

    async def safe_send_message(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.safe_send_message(*args, **kwargs)

    async def cmd_play(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_play(*args, **kwargs)

    async def cmd_skip(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_skip(*args, **kwargs)

    async def cmd_seek(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_seek(*args, **kwargs)

    async def cmd_volume(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_volume(*args, **kwargs)

    async def cmd_repeat(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_repeat(*args, **kwargs)

    async def cmd_remove(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_remove(*args, **kwargs)

    @property
    def playback_service(self) -> Any:
        return getattr(self._bot, "playback_service", None) or PLAYBACK_SERVICE

    @property
    def queue_service(self) -> Any:
        return getattr(self._bot, "queue_service", None) or QUEUE_SERVICE

    @property
    def voice_service(self) -> Any:
        return getattr(self._bot, "voice_service", None) or VOICE_SERVICE

    async def cmd_playnext(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_playnext(*args, **kwargs)

    async def cmd_pause(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_pause(*args, **kwargs)

    async def cmd_resume(self, *args: Any, **kwargs: Any) -> Any:
        return await self._bot.cmd_resume(*args, **kwargs)

    def move_queue_entry(self, player: Any, source_index: int, target_index: int) -> Any:
        return self.queue_service.move(player, source_index, target_index)

    def shuffle_queue(self, player: Any) -> int:
        return self.queue_service.shuffle(player)
