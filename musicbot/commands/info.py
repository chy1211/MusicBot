"""Help, diagnostics, permissions inspection, and status commands."""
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


class InfoCommandsMixin:
    @command_helper(
        usage=["{cmd} [COMMAND]"],
        desc=_Dd(
            "Show usage and description of a command, or list all available commands.\n"
        ),
    )
    async def cmd_help(
        self,
        ssd_: Optional[GuildSpecificData],
        message: discord.Message,
        guild: Optional[discord.Guild],
        command: Optional[str] = None,
    ) -> CommandResponse:
        """
        Display help text for usage of MusicBot or specific commmands.
        """
        commands = []
        is_all = False
        is_emoji = False
        alias_of = ""
        if not guild:
            prefix = self.config.command_prefix
        else:
            prefix = self.server_data[guild.id].command_prefix
        # Its OK to skip unicode emoji here, they render correctly inside of code boxes.
        emoji_regex = re.compile(r"^(<a?:.+:\d+>|:.+:)$")
        if emoji_regex.match(prefix):
            is_emoji = True

        def _get_aliases(cmd: str) -> str:
            aliases = ""
            if cmd and self.config.usealias:
                alias_list = self.aliases.for_command(cmd)
                if alias_list:
                    aliases = _D("**Aliases for this command:**\n", ssd_)
                    for alias in alias_list:
                        aliases += _D(
                            "`%(alias)s` alias of `%(command)s %(args)s`\n",
                            ssd_,
                        ) % {
                            "alias": alias[0],
                            "command": cmd,
                            "args": alias[1],
                        }
            return aliases

        if command:
            if command.lower() == "all":
                is_all = True
                commands = await self.gen_cmd_list(message, list_all_cmds=True)

            else:
                a_command = command
                cmd = getattr(self, "cmd_" + command, None)
                # check for aliases if natural command is not found.
                if not cmd and self.config.usealias:
                    a_command, alias_arg_str = self.aliases.from_alias(command)
                    cmd = getattr(self, "cmd_" + a_command, None)
                    if cmd:
                        alias_of = " ".join([a_command, alias_arg_str]).strip()

                aid = message.author.id
                if cmd and (
                    not hasattr(cmd, "dev_cmd")
                    or self.config.owner_id == aid
                    or aid in self.config.dev_ids
                ):
                    alias_usage = ""
                    if alias_of:
                        alias_usage = _D(
                            "**Alias of command:**\n  `%(command)s`\n", ssd_
                        ) % {
                            "command": alias_of,
                        }

                    return Response(
                        # TRANSLATORS: template string for command-specific help output.
                        _D("%(is_alias)s\n%(docs)s\n%(alias_list)s", ssd_)
                        % {
                            "is_alias": alias_usage,
                            "docs": await self.gen_cmd_help(a_command, guild),
                            "alias_list": _get_aliases(a_command),
                        },
                        delete_after=self.config.delete_delay_long,
                    )

                raise exceptions.CommandError("No such command")

        elif message.author.id == self.config.owner_id:
            commands = await self.gen_cmd_list(message, list_all_cmds=True)

        else:
            commands = await self.gen_cmd_list(message)

        example_help_cmd = f"`{prefix}help [COMMAND]`"
        example_help_all = f"`{prefix}help all`"
        if is_emoji:
            example_help_cmd = f"{prefix}`help [COMMAND]`"
            example_help_all = f"{prefix}`help all`"
        else:
            prefix = f"`{prefix}`"

        all_note = ""
        if not is_all:
            all_note = _D(
                "The list above shows only commands permitted for your use.\n"
                "For a list of all commands, run: %(example_all)s\n",
                ssd_,
            ) % {"example_all": example_help_all}

        desc = _D(
            "**Commands by name:** *(without prefix)*\n"
            "```\n%(command_list)s\n```\n"
            "**Command Prefix:** %(prefix)s\n\n"
            "For help with a particular command, run: %(example_command)s\n"
            "%(all_note)s",
            ssd_,
        ) % {
            "command_list": ", ".join(commands),
            "prefix": prefix,
            "example_command": example_help_cmd,
            "all_note": all_note,
        }

        return Response(desc, delete_after=self.config.delete_delay_long)


    @command_helper(
        usage=["{cmd} [@USER]"],
        desc=_Dd(
            "Display your Discord User ID, or the ID of a mentioned user.\n"
            "This command is deprecated in favor of Developer Mode in Discord clients.\n"
        ),
    )
    async def cmd_id(
        self,
        ssd_: Optional[GuildSpecificData],
        author: discord.Member,
        user_mentions: UserMentions,
    ) -> CommandResponse:
        """
        Respond with the Discord User ID / snowflake.
        """
        if not user_mentions:
            return Response(
                _D("Your user ID is `%(id)s`", ssd_) % {"id": author.id},
            )

        usr = user_mentions[0]
        return Response(
            _D("The user ID for `%(username)s` is `%(id)s`", ssd_)
            % {"username": usr.name, "id": usr.id},
        )


    @command_helper(
        usage=["{cmd} [all | users | roles | channels]"],
        desc=_Dd(
            "List the Discord IDs for the selected category.\n"
            "Returns all ID data by default, but one or more categories may be selected.\n"
            "This command is deprecated in favor of using Developer mode in Discord clients.\n"
        ),
    )
    async def cmd_listids(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        author: discord.Member,
        leftover_args: List[str],
        cat: str = "all",
    ) -> CommandResponse:
        """
        Fetch discord IDs from the guild.
        """

        cats = ["channels", "roles", "users"]

        if cat not in cats and cat != "all":
            cats_str = " ".join([f"`{c}`" for c in cats])
            return Response(
                _D("Valid categories: %(cats)s", ssd_) % {"cats": cats_str},
            )

        if cat == "all":
            requested_cats = cats
        else:
            requested_cats = [cat] + [
                c.strip(",") for c in leftover_args if c.strip(",") in cats
            ]

        data = [f"Your ID: {author.id}"]

        for cur_cat in requested_cats:
            rawudata = None

            if cur_cat == "users":
                data.append("\nUser IDs:")
                rawudata = [
                    f"{m.name} #{m.discriminator}: {m.id}" for m in guild.members
                ]

            elif cur_cat == "roles":
                data.append("\nRole IDs:")
                rawudata = [f"{r.name}: {r.id}" for r in guild.roles]

            elif cur_cat == "channels":
                data.append("\nText Channel IDs:")
                tchans = [
                    c for c in guild.channels if isinstance(c, discord.TextChannel)
                ]
                rawudata = [f"{c.name}: {c.id}" for c in tchans]

                rawudata.append("\nVoice Channel IDs:")
                vchans = [
                    c for c in guild.channels if isinstance(c, discord.VoiceChannel)
                ]
                rawudata.extend(f"{c.name}: {c.id}" for c in vchans)

            if rawudata:
                data.extend(rawudata)

        with BytesIO() as sdata:
            slug = slugify(guild.name)
            fname = f"{slug}-ids-{cat}.txt"
            sdata.writelines(d.encode("utf8") + b"\n" for d in data)
            sdata.seek(0)
            datafile = discord.File(sdata, filename=fname)
            msg_str = _D("Here are the IDs you requested:", ssd_)

            return Response(msg_str, send_to=author, files=[datafile])


    @command_helper(
        usage=["{cmd} [@USER]"],
        desc=_Dd(
            "Get a list of your permissions, or the permissions of the mentioned user."
        ),
    )
    async def cmd_perms(
        self,
        ssd_: Optional[GuildSpecificData],
        author: discord.Member,
        user_mentions: UserMentions,
        guild: discord.Guild,
        permissions: PermissionGroup,
        target: str = "",
    ) -> CommandResponse:
        """
        Generate a permission report fit for human consumption, attempt to DM the data.
        """

        user: Optional[MessageAuthor] = None
        if user_mentions:
            user = user_mentions[0]

        if not user_mentions and not target:
            user = author

        if not user_mentions and target:
            getuser = guild.get_member_named(target)
            if getuser is None:
                try:
                    user = await self.fetch_user(int(target))
                except (discord.NotFound, ValueError) as e:
                    raise exceptions.CommandError(
                        "Invalid user ID or server nickname, please double-check the ID and try again.",
                    ) from e
            else:
                user = getuser

        if not user:
            raise exceptions.CommandError(
                "Could not determine the discord User.  Try again.",
            )

        permissions = self.permissions.for_user(user)

        if user == author:
            perms = _D(
                "Your command permissions in %(server)s are:\n"
                "```\n%(permissions)s\n```",
                ssd_,
            ) % {
                "server": guild.name,
                "permissions": permissions.format(for_user=True),
            }
        else:
            perms = _D(
                "The command permissions for %(username)s in %(server)s are:\n"
                "```\n%(permissions)s\n```",
                ssd_,
            ) % {
                "username": user.name,
                "server": guild.name,
                "permissions": permissions.format(),
            }

        return Response(perms, send_to=author)


    @command_helper(
        desc=_Dd("Displays the MusicBot uptime, or time since last start / restart."),
    )
    async def cmd_uptime(self, ssd_: Optional[GuildSpecificData]) -> CommandResponse:
        """
        Usage:
            {command_prefix}uptime

        Displays the MusicBot uptime, since last start/restart.
        """
        uptime = time.time() - self._init_time
        delta = format_song_duration(uptime)
        name = DEFAULT_BOT_NAME
        if self.user:
            name = self.user.name
        return Response(
            _D("%(name)s has been online for `%(time)s`", ssd_)
            % {"name": name, "time": delta},
        )


    @owner_only
    @command_helper(
        desc=_Dd(
            "Display latency information for Discord API and all connected voice clients."
        ),
    )
    async def cmd_botlatency(
        self, ssd_: Optional[GuildSpecificData]
    ) -> CommandResponse:
        """
        Command botlatency Prints latency info for everything.
        """
        vclats = ""
        cur_bw: float = 0
        for vc in self.voice_clients:
            if not isinstance(vc, discord.VoiceClient) or not hasattr(
                vc.channel, "rtc_region"
            ):
                log.debug("Got a strange voice client entry.")
                continue

            kbitrate = int(vc.channel.bitrate / 1000)
            cur_bw += kbitrate
            vl = vc.latency * 1000
            vla = vc.average_latency * 1000
            # Display Auto for region instead of None
            region = vc.channel.rtc_region or "auto"
            vclats += _D(
                "- `%(delay).0f ms` (`%(avg).0f ms` Avg.) in region: `%(region)s` using %(bitrate)s kbps.\n",
                ssd_,
            ) % {"delay": vl, "avg": vla, "region": region, "bitrate": kbitrate}

        if not vclats:
            vclats = _D("No voice clients connected.\n", ssd_)

        sl = self.latency * 1000
        cur_suffix = "kbps"
        if cur_bw > 1000:
            cur_bw /= 1000
            cur_suffix = "mbps"
        return Response(
            _D(
                "**API Latency:** `%(delay).0f ms`\n"
                "**VoiceClient Latency:**\n%(voices)s\n"
                "Using approximately %(rate).2f %(suffix)s of bandwidth total.",
                ssd_,
            )
            % {"delay": sl, "voices": vclats, "rate": cur_bw, "suffix": cur_suffix}
        )


    @command_helper(
        desc=_Dd("Display API latency and Voice latency if MusicBot is connected."),
    )
    async def cmd_latency(
        self, ssd_: Optional[GuildSpecificData], guild: discord.Guild
    ) -> CommandResponse:
        """
        Command latency for current guild / voice connections.
        """

        voice_lat = ""
        if guild.id in self.players:
            vc = self.players[guild.id].voice_client
            if vc:
                bitrate = int(vc.channel.bitrate / 1000)
                vl = vc.latency * 1000
                vla = vc.average_latency * 1000
                # TRANSLATORS: short for automatic, displayed when voice region is not selected.
                vcr = vc.channel.rtc_region or _D("auto", ssd_)
                voice_lat = _D(
                    "\n**Voice Latency:** `%(delay).0f ms` (`%(average).0f ms` Avg.) in region `%(region)s` using %(bitrate)s kbps",
                    ssd_,
                ) % {"delay": vl, "average": vla, "region": vcr, "bitrate": bitrate}
        sl = self.latency * 1000
        return Response(
            _D("**API Latency:** `%(delay).0f ms`%(voice)s", ssd_)
            % {"delay": sl, "voice": voice_lat},
        )


    @command_helper(
        desc=_Dd("Display MusicBot version number in the chat."),
    )
    async def cmd_botversion(
        self, ssd_: Optional[GuildSpecificData]
    ) -> CommandResponse:
        """Command to check MusicBot version string in discord."""
        return Response(
            _D(
                "https://github.com/Just-Some-Bots/MusicBot\n"
                "Current version:  `%(version)s`",
                ssd_,
            )
            % {"version": BOTVERSION}
        )

