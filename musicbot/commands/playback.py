"""Playback, search, and audio control commands."""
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


class PlaybackCommandsMixin:
    @command_helper(
        usage=["{cmd} <URL | SEARCH>"],
        desc=_Dd(
            "Add a song to be played in the queue. If no song is playing or paused, playback will be started.\n"
            "\n"
            "You may supply a URL to a video or audio file or the URL of a service supported by yt-dlp.\n"
            "Playlist links will be extracted into multiple links and added to the queue.\n"
            "If you enter a non-URL, the input will be used as search criteria on YouTube and the first result played.\n"
            "MusicBot also supports Spotify URIs and URLs, but audio is fetched from YouTube regardless.\n"
        ),
    )
    async def cmd_play(
        self,
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
        song_url: str,
    ) -> CommandResponse:
        """
        The default play command logic.
        """
        await self._do_cmd_unpause_check(player, channel, author, message)

        return await self._cmd_play(
            message,
            player,
            channel,
            guild,
            author,
            permissions,
            leftover_args,
            song_url,
            head=False,
        )


    @command_helper(
        usage=["{cmd} [URL]"],
        desc=_Dd(
            "Play command that shuffles playlist entries before adding them to the queue.\n"
        ),
    )
    async def cmd_shuffleplay(
        self,
        ssd_: Optional[GuildSpecificData],
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
        song_url: str,
    ) -> CommandResponse:
        """
        Usage:
            {command_prefix}shuffleplay playlist_link

        Like play command but explicitly shuffles entries before adding them to the queue.
        """
        await self._do_cmd_unpause_check(player, channel, author, message)

        await self._cmd_play(
            message,
            player,
            channel,
            guild,
            author,
            permissions,
            leftover_args,
            song_url,
            head=False,
            shuffle_entries=True,
        )

        return Response(
            _D("Shuffled playlist items into the queue from `%(request)s`", ssd_)
            % {"request": song_url},
        )


    @command_helper(
        usage=["{cmd} <URL | SEARCH>"],
        desc=_Dd(
            "A play command that adds the song as the next to play rather than last.\n"
            "Read help for the play command for information on supported inputs.\n"
        ),
    )
    async def cmd_playnext(
        self,
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
        song_url: str,
    ) -> CommandResponse:
        """
        Add a song directly as the next entry in the queue, if one is playing.
        """
        await self._do_cmd_unpause_check(player, channel, author, message)

        return await self._cmd_play(
            message,
            player,
            channel,
            guild,
            author,
            permissions,
            leftover_args,
            song_url,
            head=True,
        )


    @command_helper(
        usage=["{cmd} <URL | SEARCH>"],
        desc=_Dd(
            "A play command which skips any current song and plays immediately.\n"
            "Read help for the play command for information on supported inputs.\n"
        ),
    )
    async def cmd_playnow(
        self,
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
        song_url: str,
    ) -> CommandResponse:
        """
        Play immediately, skip any playing track.  Don't check skip perms.
        """
        await self._do_cmd_unpause_check(player, channel, author, message)

        # attempt to queue the song, but used the front of the queue and skip current playback.
        return await self._cmd_play(
            message,
            player,
            channel,
            guild,
            author,
            permissions,
            leftover_args,
            song_url,
            head=True,
            skip_playing=True,
        )


    @command_helper(
        usage=["{cmd} <URL>"],
        desc=_Dd(
            "Add a media URL to the queue as a Stream.\n"
            "The URL may be actual streaming media, like Twitch, Youtube, or a shoutcast like service.\n"
            "You can also use non-streamed media to play it without downloading it.\n"
            "Note: FFmpeg may drop the stream randomly or if connection hiccups happen.\n"
        ),
    )
    async def cmd_stream(
        self,
        ssd_: Optional[GuildSpecificData],
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        author: discord.Member,
        permissions: PermissionGroup,
        message: discord.Message,
        song_url: str,
    ) -> CommandResponse:
        """
        Tries to add media to the queue as a stream entry type.
        """

        await self._do_cmd_unpause_check(player, channel, author, message)

        # TODO: make sure these permissions checks are used in all play* functions.
        if (
            permissions.max_songs
            and player.playlist.count_for_user(author) >= permissions.max_songs
        ):
            raise exceptions.PermissionsError(
                "You have reached your enqueued song limit (%(max)s)",
                fmt_args={"max": permissions.max_songs},
            )

        if player.karaoke_mode and not permissions.bypass_karaoke_mode:
            raise exceptions.PermissionsError(
                "Karaoke mode is enabled, please try again when its disabled!",
            )

        async with channel.typing():
            # TODO: find more streams to test.
            # NOTE: this will return a URL if one was given but ytdl doesn't support it.
            try:
                info = await self.downloader.extract_info(
                    song_url, download=False, process=True, as_stream=True
                )
            # TODO: i18n handle translation of exceptions
            except Exception as e:
                log.exception(
                    "Failed to get info from the stream request: %s", song_url
                )
                raise exceptions.CommandError(
                    "Failed to extract info due to error:\n%(raw_error)s",
                    fmt_args={"raw_error": e},
                ) from e

            if info.has_entries:
                raise exceptions.CommandError(
                    "Streaming playlists is not yet supported.",
                )
                # TODO: could process these and force them to be stream entries...

            self._do_song_blocklist_check(info.url)
            # if its a "forced stream" this would be a waste.
            if info.url != info.title:
                self._do_song_blocklist_check(info.title)

            await player.playlist.add_stream_from_info(
                info, channel=channel, author=author, head=False
            )

            if player.is_stopped:
                player.play()

        return Response(
            _D("Now streaming track `%(track)s`", ssd_) % {"track": info.title},
        )


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} [SERVICE] [NUMBER] <QUERY>\n"
            + _Dd("    Search with service for a number of results with the search query.\n"),

            "{cmd} [NUMBER] \"<QUERY>\"\n"
            + _Dd(
                "    Search YouTube for query but get a custom number of results.\n"
                "    Note: the double-quotes are required in this case.\n"
            ),
        ],
        # fmt: on
        desc=_Dd(
            "Search a supported service and select from results to add to queue.\n"
            "Service and number arguments can be omitted, default number is 3 results.\n"
            "Select from these services:\n"
            "- yt, youtube (default)\n"
            "- sc, soundcloud\n"
            "- yh, yahoo\n"
            "- gv, google\n"
            "- nv, nico\n"
            "- bb, bili\n"
        ),
    )
    async def cmd_search(
        self,
        ssd_: Optional[GuildSpecificData],
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
    ) -> CommandResponse:
        """
        Facilitate search with yt-dlp and some select services.
        This starts an interactive message where reactions are used to navigate
        and select from the results.  Only the calling member may react.
        """

        if (
            permissions.max_songs
            and player.playlist.count_for_user(author) > permissions.max_songs
        ):
            raise exceptions.PermissionsError(
                "You have reached your playlist item limit (%(max)s)",
                fmt_args={"max": permissions.max_songs},
            )

        if player.karaoke_mode and not permissions.bypass_karaoke_mode:
            raise exceptions.PermissionsError(
                "Karaoke mode is enabled, please try again when its disabled!",
            )

        def argcheck() -> None:
            if not leftover_args:
                raise exceptions.CommandError(
                    "Please specify a search query.  Use `help search` for more information.",
                )

        argcheck()

        service = self.config.default_search_service
        items_requested = self.config.defaultsearchresults
        max_items = permissions.max_search_items
        services = {
            "bili": "bilisearch",
            "bb": "bilisearch",
            "nico": "nicosearch",
            "nv": "nicosearch",
            "youtube": "ytsearch",
            "google": "gvsearch",
            "soundcloud": "scsearch",
            "yahoo": "yvsearch",
            "yt": "ytsearch",
            "sc": "scsearch",
            "yh": "yvsearch",
            "gv": "gvsearch",
        }
        service_keys = [*services.keys(), *list(set(services.values()))]

        # handle optional [SERVICE] arg
        if leftover_args[0] in service_keys:
            service = leftover_args.pop(0)
            argcheck()

        # handle optional [RESULTS]
        if leftover_args[0].isdigit():
            items_requested = int(leftover_args.pop(0))
            argcheck()

            if items_requested > max_items:
                raise exceptions.CommandError(
                    "You cannot search for more than %(max)s videos",
                    fmt_args={"max": max_items},
                )

        # Look jake, if you see this and go "what the fuck are you doing"
        # and have a better idea on how to do this, I'd be delighted to know.
        # I don't want to just do ' '.join(leftover_args).strip("\"'")
        # Because that eats both quotes if they're there
        # where I only want to eat the outermost ones
        if leftover_args[0][0] in "'\"":
            lchar = leftover_args[0][0]
            leftover_args[0] = leftover_args[0].lstrip(lchar)
            leftover_args[-1] = leftover_args[-1].rstrip(lchar)

        ssd = self.server_data[guild.id]
        srvc = services.get(service, service)
        args_str = " ".join(leftover_args)
        search_query = f"{srvc}{items_requested}:{args_str}"

        self._do_song_blocklist_check(args_str)

        search_msg = await self.safe_send_message(
            channel,
            Response(_D("Searching for videos...", ssd)),
        )
        await channel.typing()

        try:  # pylint: disable=no-else-return
            info = await self.downloader.extract_info(
                search_query, download=False, process=True
            )

        except (
            exceptions.ExtractionError,
            exceptions.SpotifyError,
            youtube_dl.utils.YoutubeDLError,
            youtube_dl.networking.exceptions.RequestError,
        ) as e:
            if search_msg:
                error = str(e)
                if isinstance(e, exceptions.MusicbotException):
                    error = _D(e.message, ssd_) % e.fmt_args
                await self.safe_edit_message(
                    search_msg,
                    ErrorResponse(
                        _D("Search failed due to an error: %(error)s", ssd_)
                        % {"error": error},
                    ),
                    send_if_fail=True,
                )
            return None

        else:
            if search_msg:
                await self.safe_delete_message(search_msg)

        if not info:
            return Response(_D("No videos found.", ssd_))

        entries = info.get_entries_objects()

        # Decide if the list approach or the reaction approach should be used
        if self.config.searchlist:
            result_message_array = []

            content = Response(
                _D("To select a song, type the corresponding number.", ssd_),
                title=_D("Search results from %(service)s:", ssd_)
                % {"service": service},
            )

            for entry in entries:
                # This formats the results and adds it to an array
                # format_song_duration removes the hour section
                # if the song is shorter than an hour
                result_message_array.append(
                    _D("**%(index)s**. **%(track)s** | %(length)s", ssd_)
                    % {
                        "index": entries.index(entry) + 1,
                        "track": entry["title"],
                        "length": format_song_duration(entry.duration_td),
                    },
                )
            # This combines the formatted result strings into one list.
            result_string = "\n".join(str(result) for result in result_message_array)
            result_string += _D("\n**0**. Cancel", ssd_)

            # Add the result entries to the embedded message and send it to the channel
            content.add_field(
                name=_D("Pick a song", ssd_),
                value=result_string,
                inline=False,
            )
            result_message = await self.safe_send_message(channel, content)

            # Check to verify that received message is valid.
            def check(reply: discord.Message) -> bool:
                return (
                    reply.channel.id == channel.id
                    and reply.author == message.author
                    and reply.content.isdigit()
                    and -1 <= int(reply.content) - 1 <= info.entry_count
                )

            # Wait for a response from the author.
            try:
                choice = await self.wait_for(
                    "message",
                    timeout=self.config.delete_delay_long,
                    check=check,
                )
            except asyncio.TimeoutError:
                if result_message:
                    await self.safe_delete_message(result_message)
                return None

            if choice.content == "0":
                # Choice 0 will cancel the search
                if self.config.delete_invoking:
                    await self.safe_delete_message(choice)
                if result_message:
                    await self.safe_delete_message(result_message)
            else:
                # Here we have a valid choice lets queue it.
                if self.config.delete_invoking:
                    await self.safe_delete_message(choice)
                if result_message:
                    await self.safe_delete_message(result_message)
                await self.cmd_play(
                    message,
                    player,
                    channel,
                    guild,
                    author,
                    permissions,
                    [],
                    entries[int(choice.content) - 1]["url"],
                )

                return Response(
                    _D("Added song [%(track)s](%(url)s) to the queue.", ssd_)
                    % {
                        "track": entries[int(choice.content) - 1]["title"],
                        "url": entries[int(choice.content) - 1]["url"],
                    },
                )
        else:
            # patch for loop-defined cell variable.
            res_msg_ids = []
            # Original code
            for entry in entries:
                result_message = await self.safe_send_message(
                    channel,
                    Response(
                        _D("Result %(number)s of %(total)s: %(url)s", ssd)
                        % {
                            "number": entries.index(entry) + 1,
                            "total": info.entry_count,
                            "url": entry["url"],
                        },
                    ),
                )
                if not result_message:
                    continue

                res_msg_ids.append(result_message.id)

                def check_react(
                    reaction: discord.Reaction, user: discord.Member
                ) -> bool:
                    return (
                        user == message.author and reaction.message.id in res_msg_ids
                    )  # why can't these objs be compared directly?

                reactions = [
                    EMOJI_CHECK_MARK_BUTTON,
                    EMOJI_CROSS_MARK_BUTTON,
                    EMOJI_STOP_SIGN,
                ]
                for r in reactions:
                    await result_message.add_reaction(r)

                try:
                    reaction, _user = await self.wait_for(
                        "reaction_add", timeout=60.0, check=check_react
                    )
                except asyncio.TimeoutError:
                    await self.safe_delete_message(result_message)
                    return None

                if str(reaction.emoji) == EMOJI_CHECK_MARK_BUTTON:  # check
                    # play the next and respond, stop the search entry loop.
                    await self.safe_delete_message(result_message)
                    await self.cmd_play(
                        message,
                        player,
                        channel,
                        guild,
                        author,
                        permissions,
                        [],
                        entry["url"],
                    )
                    return Response(
                        _D("Alright, coming right up!", ssd_),
                    )

                if str(reaction.emoji) == EMOJI_CROSS_MARK_BUTTON:  # cross
                    # delete last result and move on to next
                    await self.safe_delete_message(result_message)
                else:  # stop
                    # delete last result and stop showing results.
                    await self.safe_delete_message(result_message)
                    break
        return None


    @command_helper(
        usage=["{cmd} <TIME>"],
        desc=_Dd(
            "Restarts the current song at the given time.\n"
            "If time starts with + or - seek will be relative to current playback time.\n"
            "Time should be given in seconds, fractional seconds are accepted.\n"
            "Due to codec specifics in ffmpeg, this may not be accurate.\n"
        ),
    )
    async def cmd_seek(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        player: MusicPlayer,
        leftover_args: List[str],
        seek_time: str = "",
    ) -> CommandResponse:
        """
        Allows for playback seeking functionality in non-streamed entries.
        """
        # TODO: perhaps a means of listing chapters and seeking to them. like `seek ch1` & `seek list`
        pending = getattr(player, "_pending_seek", None) if player else None
        entry = (player.current_entry or (pending["entry"] if pending else None)) if player else None
        if entry is None:
            raise exceptions.CommandError(
                "Cannot use seek if there is nothing playing.",
            )

        if entry.duration is None:
            raise exceptions.CommandError(
                "Cannot use seek on current track, it has an unknown duration.",
            )

        if not isinstance(
            entry, (URLPlaylistEntry, LocalFilePlaylistEntry)
        ):
            raise exceptions.CommandError("Seeking is not supported for streams.")

        # take in all potential arguments.
        if leftover_args:
            args = leftover_args
            args.insert(0, seek_time)
            seek_time = " ".join(args)

        if not seek_time:
            raise exceptions.CommandError(
                "Cannot use seek without a time to position playback.",
            )

        relative_seek: int = 0
        f_seek_time: float = 0
        if seek_time.startswith("-"):
            relative_seek = -1
        if seek_time.startswith("+"):
            relative_seek = 1

        if "." in seek_time:
            try:
                p1, p2 = seek_time.rsplit(".", maxsplit=1)
                i_seek_time = format_time_to_seconds(p1)
                f_seek_time = float(f"0.{p2}")
                f_seek_time += i_seek_time
            except (ValueError, TypeError) as e:
                raise exceptions.CommandError(
                    "Could not convert `%(input)s` to a valid time in seconds.",
                    fmt_args={"input": seek_time},
                ) from e
        else:
            f_seek_time = 0.0 + format_time_to_seconds(seek_time)

        if relative_seek != 0:
            f_seek_time = player.progress + (relative_seek * f_seek_time)

        if f_seek_time > entry.duration or f_seek_time < 0:
            td = format_song_duration(entry.duration_td)
            prog = format_song_duration(player.progress)
            raise exceptions.CommandError(
                "Cannot seek to `%(input)s` (`%(seconds)s` seconds) in the current track with a length of `%(progress)s / %(total)s`",
                fmt_args={
                    "input": seek_time,
                    "seconds": f"{f_seek_time:.2f}",
                    "progress": prog,
                    "total": td,
                },
            )

        # A seek restarts an audio source asynchronously. Keep one transition
        # record so state/ETA never combines the new entry offset with old frames.
        previous = getattr(player, "_pending_seek", None)
        if previous and previous["entry"] is entry:
            player.playlist.entries = type(player.playlist.entries)(
                item for item in player.playlist.entries if item is not entry)
        player._pending_seek = {"entry": entry, "position": f_seek_time,
                                "paused": previous["paused"] if previous else player.is_paused}
        entry.set_start_time(f_seek_time)
        player.playlist.insert_entry_at_index(0, entry)

        # handle history playlist updates.
        if (
            self.config.enable_queue_history_global
            or self.config.enable_queue_history_guilds
        ):
            self.server_data[guild.id].current_playing_url = ""

        player.skip(_seek=True)

        return Response(
            _D(
                "Seeking to time `%(input)s` (`%(seconds).2f` seconds) in the current song.",
                ssd_,
            )
            % {
                "input": seek_time,
                "seconds": f_seek_time,
            },
        )


    @command_helper(
        usage=["{cmd} [all | song | playlist | on | off]"],
        desc=_Dd(
            "Toggles playlist or song looping.\n"
            "If no option is provided the current song will be repeated.\n"
            "If no option is provided and the song is already repeating, repeating will be turned off.\n"
        ),
    )
    async def cmd_repeat(
        self, ssd_: Optional[GuildSpecificData], player: MusicPlayer, option: str = ""
    ) -> CommandResponse:
        """
        switch through the various repeat modes.
        """
        # TODO: this command needs TLC.

        option = option.lower() if option else ""

        if not player.current_entry:
            return Response(
                _D(
                    "No songs are currently playing. Play something with a play command.",
                    ssd_,
                )
            )

        if option not in ["all", "playlist", "on", "off", "song", ""]:
            raise exceptions.CommandError(
                "Invalid sub-command. Use the command `help repeat` for usage examples.",
            )

        if option in ["all", "playlist"]:
            player.loopqueue = not player.loopqueue
            if player.loopqueue:
                return Response(_D("Playlist is now repeating.", ssd_))

            return Response(
                _D("Playlist is no longer repeating.", ssd_),
            )

        if option == "song":
            player.repeatsong = not player.repeatsong
            if player.repeatsong:
                return Response(_D("Player will now loop the current song.", ssd_))

            return Response(_D("Player will no longer loop the current song.", ssd_))

        if option == "on":
            if player.repeatsong:
                return Response(_D("Player is already looping a song!", ssd_))

            player.repeatsong = True
            return Response(_D("Player will now loop the current song.", ssd_))

        if option == "off":
            # TODO: This will fail to behave is both are somehow on.
            if player.repeatsong:
                player.repeatsong = False
                return Response(
                    _D("Player will no longer loop the current song.", ssd_)
                )

            if player.loopqueue:
                player.loopqueue = False
                return Response(_D("Playlist is no longer repeating.", ssd_))

            raise exceptions.CommandError("The player is not currently looping.")

        if player.repeatsong:
            player.loopqueue = True
            player.repeatsong = False
            return Response(_D("Playlist is now repeating.", ssd_))

        if player.loopqueue:
            if len(player.playlist.entries) > 0:
                message = _D("Playlist is no longer repeating.", ssd_)
            else:
                message = _D("Song is no longer repeating.", ssd_)
            player.loopqueue = False
        else:
            player.repeatsong = True
            message = _D("Song is now repeating.", ssd_)

        return Response(message)


    @command_helper(desc=_Dd("Pause playback if a track is currently playing."))
    async def cmd_pause(
        self, ssd_: Optional[GuildSpecificData], player: MusicPlayer
    ) -> CommandResponse:
        """
        Pauses playback of the current song.
        """

        if player.is_playing:
            player.pause()
            return Response(
                _D("Paused music in `%(channel)s`", ssd_)
                % {"channel": player.voice_client.channel},
            )

        raise exceptions.CommandError("Player is not playing.")


    @command_helper(desc=_Dd("Resumes playback if the player was previously paused."))
    async def cmd_resume(
        self, ssd_: Optional[GuildSpecificData], player: MusicPlayer
    ) -> CommandResponse:
        """
        Resume a paused player.
        """

        if player.is_paused:
            player.resume()
            return Response(
                _D("Resumed music in `%(channel)s`", ssd_)
                % {"channel": player.voice_client.channel.name},
            )

        if player.is_stopped and player.playlist:
            player.play()
            return Response(_D("Resumed music queue", ssd_))

        return ErrorResponse(_D("Player is not paused.", ssd_))


    @command_helper(
        usage=["{cmd} [force | f]"],
        desc=_Dd(
            "Skip or vote to skip the current playing song.\n"
            "Members with InstaSkip permission may use force parameter to bypass voting.\n"
            "If LegacySkip option is enabled, the force parameter can be ignored.\n"
        ),
    )
    async def cmd_skip(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        player: MusicPlayer,
        author: discord.Member,
        message: Optional[discord.Message],
        permissions: PermissionGroup,
        voice_channel: Optional[VoiceableChannel],
        param: str = "",
    ) -> CommandResponse:
        """
        Implements the multi-featured skip logic for skip voting or forced skiping.
        Several options and a permission change how this command works.
        InstaSkip permission will allow force, which is not required if LegacySkip option is enabled.
        SkipRatio and SkipsRequired determine how voting is counted and if voting is enabled.
        """

        if player.is_stopped:
            raise exceptions.CommandError("Can't skip! The player is not playing!")

        if not player.current_entry:
            next_entry = player.playlist.peek()
            if next_entry:
                if next_entry.is_downloading:
                    return Response(
                        _D(
                            "The next song `%(track)s` is downloading, please wait.",
                            ssd_,
                        )
                        % {"track": _D(next_entry.title, ssd_)},
                    )

                if next_entry.is_downloaded:
                    return Response(
                        _D("The next song will be played shortly. Please wait.", ssd_)
                    )

                return Response(
                    _D(
                        "Something odd is happening.\n"
                        "You might want to restart the bot if it doesn't start working.",
                        ssd_,
                    )
                )
            return Response(
                _D(
                    "Something strange is happening.\n"
                    "You might want to restart the bot if it doesn't start working.",
                    ssd_,
                )
            )

        current_entry = player.current_entry
        entry_author = current_entry.author
        entry_author_id = 0
        if entry_author:
            entry_author_id = entry_author.id

        permission_force_skip = permissions.instaskip or (
            self.config.allow_author_skip and author.id == entry_author_id
        )
        force_skip = param.lower() in ["force", "f"]

        # One guild-scoped decision; all command surfaces share this skip path.
        from ..dashboard.core.guild_settings import vote_skip_enabled
        if not vote_skip_enabled(self, guild) or (
            permission_force_skip and (force_skip or self.config.legacy_skip)
        ):
            if (
                not permission_force_skip
                and not permissions.skip_looped
                and player.repeatsong
            ):
                raise exceptions.PermissionsError(
                    "You do not have permission to force skip a looped song.",
                )

            # handle history playlist updates.
            if (
                self.config.enable_queue_history_global
                or self.config.enable_queue_history_guilds
            ):
                self.server_data[guild.id].current_playing_url = ""

            if player.repeatsong:
                player.repeatsong = False
            player.skip()
            return Response(
                _D("Force skipped `%(track)s`.", ssd_)
                % {"track": _D(current_entry.title, ssd_)},
            )

        if not permission_force_skip and force_skip:
            raise exceptions.PermissionsError(
                "You do not have permission to force skip."
            )

        # get the number of users in the channel who are not deaf, exclude bots with exceptions.
        num_voice = count_members_in_voice(
            voice_channel,
            # make sure we include bot exceptions.
            include_bots=self.config.bot_exception_ids,
        )
        # If all users are deaf, avoid ZeroDivisionError
        if num_voice == 0:
            num_voice = 1

        # add the current skipper id so we can count it. message may be None
        # when this is invoked from a slash command; skip_state only needs
        # the author id to count the vote, message is optional bookkeeping.
        player.skip_state.add_skipper(author.id, message)
        # count all members who are in skippers set.
        num_skips = count_members_in_voice(
            voice_channel,
            # This will exclude all other members in the channel who have not skipped.
            include_only=player.skip_state.skippers,
            # If a bot has skipped, this allows the exceptions to be counted.
            include_bots=self.config.bot_exception_ids,
        )

        skips_remaining = (
            min(
                self.config.skips_required,
                math.ceil(
                    self.config.skip_ratio_required / (1 / num_voice)
                ),  # Number of skips from config ratio
            )
            - num_skips
        )

        if skips_remaining <= 0:
            if not permissions.skip_looped and player.repeatsong:
                raise exceptions.PermissionsError(
                    "You do not have permission to skip a looped song.",
                )

            if player.repeatsong:
                player.repeatsong = False

            # handle history playlist updates.
            if (
                self.config.enable_queue_history_global
                or self.config.enable_queue_history_guilds
            ):
                self.server_data[guild.id].current_playing_url = ""

            player.skip()
            return Response(
                _D(
                    "Your skip for `%(track)s` was acknowledged.\n"
                    "The vote to skip has been passed.%(next_up)s",
                    ssd_,
                )
                % {
                    "track": _D(current_entry.title, ssd_),
                    "next_up": (
                        _D(" Next song coming up!", ssd_)
                        if player.playlist.peek()
                        else ""
                    ),
                },
            )

        # TODO: When a song gets skipped, delete the old x needed to skip messages
        if not permissions.skip_looped and player.repeatsong:
            raise exceptions.PermissionsError(
                "You do not have permission to skip a looped song.",
            )

        if player.repeatsong:
            player.repeatsong = False
        return Response(
            _D(
                "Your skip for `%(track)s` was acknowledged.\n"
                "Need **%(votes)s** more vote(s) to skip this song.",
                ssd_,
            )
            % {
                "track": _D(current_entry.title, ssd_),
                "votes": skips_remaining,
            },
        )


    @command_helper(
        usage=["{cmd} [VOLUME]"],
        desc=_Dd(
            "Set the output volume level of MusicBot from 1 to 100.\n"
            "Volume parameter allows a leading + or - for relative adjustments.\n"
            "The volume setting is retained until MusicBot is restarted.\n"
        ),
    )
    async def cmd_volume(
        self,
        ssd_: Optional[GuildSpecificData],
        player: MusicPlayer,
        new_volume: str = "",
    ) -> CommandResponse:
        """
        Command to set volume level of MusicBot output for the session.
        """

        if not new_volume:
            return Response(
                _D("Current volume: `%(volume)s%%`", ssd_)
                % {"volume": int(player.volume * 100)},
            )

        relative = False
        if new_volume[0] in "+-":
            relative = True

        try:
            int_volume = int(new_volume)

        except ValueError as e:
            raise exceptions.CommandError(
                "`%(new_volume)s` is not a valid number",
                fmt_args={"new_volume": new_volume},
            ) from e

        vol_change = 0
        if relative:
            vol_change = int_volume
            int_volume += int(player.volume * 100)

        old_volume = int(player.volume * 100)

        if 0 < int_volume <= 100:
            player.volume = int_volume / 100.0

            previous = getattr(player, "_pending_seek", None)
            entry = player.current_entry or (previous["entry"] if previous else None)
            previous = previous if previous and previous["entry"] is entry else None
            if (
                (self.config.use_opus_audio or self.config.use_opus_probe)
                and entry
                and (player.is_playing or player.is_paused or previous)
            ):
                # FFmpeg filters are fixed for one source. Rebuild it at the
                # current position and retain pause state, even with probing.
                seekable = isinstance(entry, (URLPlaylistEntry, LocalFilePlaylistEntry))
                position = (previous["position"] if previous else player.progress) if seekable else 0.0
                paused = previous["paused"] if previous else player.is_paused
                if previous:
                    player.playlist.entries = type(player.playlist.entries)(
                        item for item in player.playlist.entries if item is not entry)
                if seekable:
                    entry.set_start_time(position)
                player._pending_seek = {
                    "entry": entry, "position": position,
                    "paused": paused,
                }
                player.playlist.insert_entry_at_index(0, entry)

                # handle history playlist updates.
                if ssd_ and (
                    self.config.enable_queue_history_global
                    or self.config.enable_queue_history_guilds
                ):
                    ssd_.current_playing_url = ""

                player.skip(_seek=True)

            return Response(
                _D("Updated volume from **%(old)d** to **%(new)d**", ssd_)
                % {"old": old_volume, "new": int_volume},
            )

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


    @command_helper(
        usage=["{cmd} [RATE]"],
        desc=_Dd(
            "Change the playback speed of the currently playing track only.\n"
            "The rate must be between 0.5 and 100.0 due to ffmpeg limits.\n"
            "Streaming playback does not support speed adjustments.\n"
        ),
    )
    async def cmd_speed(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        player: MusicPlayer,
        new_speed: str = "",
    ) -> CommandResponse:
        """
        Check for playing entry and apply a speed to ffmpeg for playback.
        """
        previous = getattr(player, "_pending_seek", None)
        entry = player.current_entry or (previous["entry"] if previous else None)
        previous = previous if previous and previous["entry"] is entry else None
        if not entry:
            raise exceptions.CommandError(
                "No track is playing, cannot set speed.\n"
                "Use the config command to set a default playback speed.",
            )

        if not isinstance(
            entry, (URLPlaylistEntry, LocalFilePlaylistEntry)
        ):
            raise exceptions.CommandError(
                "Speed cannot be applied to streamed media.",
            )

        if not new_speed:
            raise exceptions.CommandError(
                "You must provide a speed to set.",
            )

        try:
            speed = float(new_speed)
            if speed < 0.5 or speed > 100.0:
                raise ValueError("Value out of range.")
        except (ValueError, TypeError) as e:
            raise exceptions.CommandError(
                "The speed you provided is invalid. Use a number between 0.5 and 100.",
            ) from e

        # Rebuild FFmpeg at the current position, preserving paused state.
        position = previous["position"] if previous else player.progress
        paused = previous["paused"] if previous else player.is_paused
        if previous:
            player.playlist.entries = type(player.playlist.entries)(
                item for item in player.playlist.entries if item is not entry)
        entry.set_start_time(position)
        entry.set_playback_speed(speed)
        player._pending_seek = {
            "entry": entry, "position": position,
            "paused": paused,
        }
        player.playlist.insert_entry_at_index(0, entry)

        # handle history playlist updates.
        if (
            self.config.enable_queue_history_global
            or self.config.enable_queue_history_guilds
        ):
            self.server_data[guild.id].current_playing_url = ""

        player.skip(_seek=True)

        return Response(
            _D("Setting playback speed to `%(speed).3f` for current track.", ssd_)
            % {"speed": speed},
        )


    @command_helper(desc=_Dd("Show information on what is currently playing."))
    async def cmd_np(
        self,
        ssd_: Optional[GuildSpecificData],
        player: MusicPlayer,
        channel: MessageableChannel,
        guild: discord.Guild,
    ) -> CommandResponse:
        """
        Displays data on the current track if any.
        """
        # TODO: this may still need more tweaks for better i18n support.
        # Something to address the fragmented nature of strings in embeds.
        if player.current_entry:
            last_np_msg = self.server_data[guild.id].last_np_msg
            if last_np_msg:
                await self.safe_delete_message(last_np_msg)
                self.server_data[guild.id].last_np_msg = None

            song_progress = format_song_duration(player.progress)
            song_total = (
                format_song_duration(player.current_entry.duration_td)
                if player.current_entry.duration is not None
                else "(no duration data)"
            )

            streaming = isinstance(player.current_entry, StreamPlaylistEntry)
            prog_str = (
                "`[{progress}]`" if streaming else "`[{progress}/{total}]`"
            ).format(progress=song_progress, total=song_total)
            prog_bar_str = ""

            # percentage shows how much of the current song has already been played
            percentage = 0.0
            if (
                player.current_entry.duration
                and player.current_entry.duration_td.total_seconds() > 0
            ):
                percentage = (
                    player.progress / player.current_entry.duration_td.total_seconds()
                )

            # create the actual bar
            progress_bar_length = 30
            for i in range(progress_bar_length):
                if percentage < 1 / progress_bar_length * i:
                    prog_bar_str += "□"
                else:
                    prog_bar_str += "■"

            entry = player.current_entry
            entry_author = player.current_entry.author
            added_by = _D("[autoplaylist]", ssd_)
            if entry_author:
                added_by = entry_author.name

            content = Response("", title=_D("Now playing", ssd_))
            content.add_field(
                name=(
                    _D("Currently streaming:", ssd_)
                    if streaming
                    else _D("Currently playing:", ssd_)
                ),
                value=_D(entry.title, ssd_),
                inline=False,
            )
            content.add_field(
                name=_D("Added By:", ssd_),
                value=_D("`%(user)s`", ssd_) % {"user": added_by},
                inline=False,
            )
            content.add_field(
                name=_D("Progress:", ssd_),
                value=f"{prog_str}\n{prog_bar_str}\n\n",
                inline=False,
            )
            if len(entry.url) <= 1024:
                # TRANSLATORS:  URL field title for embeds.
                content.add_field(name=_D("URL:", ssd_), value=entry.url, inline=False)
            if entry.thumbnail_url:
                content.set_image(url=entry.thumbnail_url)
            else:
                log.warning("No thumbnail set for entry with URL: %s", entry.url)

            self.server_data[guild.id].last_np_msg = await self.safe_send_message(
                channel,
                content,
            )
            return None

        return Response(
            _D("There are no songs queued! Queue something with a play command.", ssd_)
        )


    @command_helper(
        desc=_Dd(
            "Toggle karaoke mode on or off. While enabled, only karaoke members may queue songs.\n"
            "Groups with BypassKaraokeMode permission control which members are Karaoke members.\n"
        )
    )
    async def cmd_karaoke(
        self, ssd_: Optional[GuildSpecificData], player: MusicPlayer
    ) -> CommandResponse:
        """
        Toggle the player's karaoke mode.
        """
        player.karaoke_mode = not player.karaoke_mode
        if player.karaoke_mode:
            return Response(_D("\N{OK HAND SIGN} Karaoke mode is now enabled.", ssd_))
        return Response(
            _D("\N{OK HAND SIGN} Karaoke mode is now disabled.", ssd_),
        )

