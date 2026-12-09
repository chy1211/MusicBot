"""Voice channel connection and follow commands."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
import pathlib
import random
import re
import shutil
import sys
import time
import traceback
from io import BytesIO, StringIO
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Union

import aiohttp
import discord
from discord.ext import commands
import yt_dlp as youtube_dl  # type: ignore[import-untyped]

from .. import downloader, exceptions, write_path
from ..aliases import Aliases, AliasesDefault
from ..config import Config, ConfigDefaults
from ..constants import (
    DEFAULT_BOT_ICON,
    DEFAULT_BOT_NAME,
    DEFAULT_FOOTER_TEXT,
    DEFAULT_I18N_DIR,
    DEFAULT_I18N_LANG,
    DEFAULT_OWNER_GROUP_NAME,
    DEFAULT_PERMS_GROUP_NAME,
    DISCORD_MSG_CHAR_LIMIT,
    EMOJI_CHECK_MARK_BUTTON,
    EMOJI_CROSS_MARK_BUTTON,
    EMOJI_NEXT_ICON,
    EMOJI_PREV_ICON,
    EMOJI_RESTART_FULL,
    EMOJI_RESTART_SOFT,
    EMOJI_STOP_SIGN,
    EMOJI_UPDATE_ALL,
    EMOJI_UPDATE_GIT,
    EMOJI_UPDATE_PIP,
    EXAMPLE_OPTIONS_FILE,
    EXAMPLE_PERMS_FILE,
    MUSICBOT_USER_AGENT_AIOHTTP,
    VERSION as BOTVERSION,
)
from ..constructs import ErrorResponse, GuildSpecificData, MusicBotResponse, Response
from ..entry import LocalFilePlaylistEntry, StreamPlaylistEntry, URLPlaylistEntry
from ..i18n import _D, _L, _Dd
from ..permissions import PermissionGroup, Permissions, PermissionsDefaults
from ..player import MusicPlayer
from ..spotify import Spotify
from ..utils import (
    _func_,
    check_extractor,
    command_helper,
    count_members_in_voice,
    dev_only,
    format_size_from_bytes,
    format_song_duration,
    format_time_to_seconds,
    get_compound_link_ids,
    is_empty_voice_channel,
    owner_only,
    slugify,
)

if TYPE_CHECKING:
    from ..bot import (
        CommandResponse,
        EntryTypes,
        ExitSignals,
        GuildMessageableChannels,
        MessageAuthor,
        MessageableChannel,
        UserMentions,
        VoiceableChannel,
    )

log = logging.getLogger(__name__)


class VoiceCommandsMixin:
    @command_helper(desc=_Dd("Tell MusicBot to join the channel you're in."))
    async def cmd_summon(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        author: discord.Member,
        message: Optional[discord.Message],
    ) -> CommandResponse:
        """
        With a lock, join the caller's voice channel.
        This method will create a MusicPlayer and VoiceClient pair if needed.
        """

        lock_key = f"summon:{guild.id}"

        if self.aiolocks[lock_key].locked():
            log.debug("Waiting for summon lock: %s", lock_key)

        async with self.aiolocks[lock_key]:
            log.debug("Summon lock acquired for: %s", lock_key)

            if not author.voice or not author.voice.channel:
                raise exceptions.CommandError(
                    "You are not connected to voice. Try joining a voice channel!",
                )

            # either move an existing VoiceClient / MusicPlayer pair or make them.
            player = self.get_player_in(guild)
            newly_joined = False
            if player and player.voice_client and guild == author.voice.channel.guild:
                # NOTE:  .move_to() does not support setting self-deafen flag,
                # nor respect flags set in initial connect call.
                # TODO: keep tabs on how this changes in later versions of d.py.
                # await player.voice_client.move_to(author.voice.channel)
                await guild.change_voice_state(
                    channel=author.voice.channel,
                    self_deaf=self.config.self_deafen,
                )
            else:
                newly_joined = True
                player = await self.get_player(
                    author.voice.channel,
                    create=True,
                    deserialize=self.config.persistent_queue,
                )

                if player.is_stopped:
                    player.play()

            log.info(
                "Joining %(guild)s/%(channel)s",
                {
                    "guild": author.voice.channel.guild.name,
                    "channel": author.voice.channel.name,
                },
            )

            if message is not None:
                self.server_data[guild.id].last_np_msg = message

            content = _D("Connected to `%(channel)s`", ssd_) % {
                "channel": author.voice.channel
            }
            # Optional web dashboard link, only when the bot newly joins voice.
            if newly_joined:
                try:
                    from ..dashboard.server import summon_dashboard_url

                    url = summon_dashboard_url(self)
                except Exception:  # pylint: disable=broad-exception-caught
                    url = ""
                if url:
                    content += "\n" + _D("Web dashboard: %(url)s", ssd_) % {
                        "url": f"<{url}>"
                    }
            return Response(content)


    @command_helper(
        desc=_Dd(
            "Makes MusicBot follow a user when they change channels in a server.\n"
        )
    )
    async def cmd_follow(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        author: discord.Member,
        user_mentions: UserMentions,
    ) -> CommandResponse:
        """
        Bind a user to be followed by MusicBot between channels in a server.
        """
        # If MusicBot is already following a user, either change user or un-follow.
        followed_user = self.server_data[guild.id].follow_user
        if followed_user is not None:
            # Un-follow current user.
            if followed_user.id == author.id:
                # TODO:  maybe check the current channel for users and decide if
                # we should automatically move back to guilds auto_join_channel.
                self.server_data[guild.id].follow_user = None
                return Response(
                    _D(
                        "No longer following user `%(user)s`",
                        ssd_,
                    )
                    % {"user": author.name}
                )

            # Change to following a new user.
            self.server_data[guild.id].follow_user = author
            return Response(
                _D(
                    "Now following user `%(user)s` between voice channels.",
                    ssd_,
                )
                % {"user": author.name}
            )

        # Follow the invoking user.
        # If owner mentioned a user, bind to the mentioned user instead.
        bind_to_member = author
        if author.id == self.config.owner_id and user_mentions:
            m = user_mentions.pop(0)
            if not isinstance(m, discord.Member):
                raise exceptions.CommandError(
                    "MusicBot cannot follow a user that is not a member of the server.",
                )
            bind_to_member = m

        self.server_data[guild.id].follow_user = bind_to_member
        return Response(
            _D(
                "Will follow user `%(user)s` between voice channels.",
                ssd_,
            )
            % {"user": bind_to_member.name}
        )


    @command_helper(
        desc=_Dd("Force MusicBot to disconnect from the discord server."),
    )
    async def cmd_disconnect(self, guild: discord.Guild) -> CommandResponse:
        """
        Forcibly disconnect the voice client from the calling server.
        """
        ssd = self.server_data[guild.id]
        voice_client = self.get_player_in(guild)
        if voice_client:
            await self.disconnect_voice_client(guild)
            return Response(
                _D("Disconnected from server `%(guild)s`", ssd) % {"guild": guild.name},
            )

        # check for a raw voice client instead.
        for vc in self.voice_clients:
            if not hasattr(vc.channel, "guild"):
                log.warning(
                    "MusicBot found a %s with no guild!  This could be a problem.",
                    type(vc),
                )
                continue

            if vc.channel.guild and vc.channel.guild == guild:
                await self.disconnect_voice_client(guild)
                return Response(
                    _D("Disconnected a playerless voice client? [BUG]", ssd)
                )

        raise exceptions.CommandError(
            "Not currently connected to server `%(guild)s`",
            fmt_args={"guild": guild.name},
        )

