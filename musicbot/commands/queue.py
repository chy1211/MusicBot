"""Queue management and autoplaylist commands."""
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
    DATA_GUILD_FILE_QUEUE,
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


class QueueCommandsMixin:
    @command_helper(
        usage=["{cmd} [PAGE]"],
        desc=_Dd(
            "Display information about the current player queue.\n"
            "Optional page number shows later entries in the queue.\n"
        ),
    )
    async def cmd_queue(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        channel: MessageableChannel,
        player: MusicPlayer,
        page: str = "0",
        update_msg: Optional[discord.Message] = None,
    ) -> CommandResponse:
        """
        Interactive display for player queue, which expires after inactivity.
        """

        # handle the page argument.
        page_number = 0
        if page:
            try:
                page_number = abs(int(page))
            except (ValueError, TypeError) as e:
                raise exceptions.CommandError(
                    "Queue page argument must be a whole number.",
                ) from e

        # check for no entries at all.
        total_entry_count = len(player.playlist.entries)
        if not total_entry_count:
            raise exceptions.CommandError(
                "There are no songs queued! Queue something with a play command.",
            )

        # now check if page number is out of bounds.
        pages_total = math.ceil(total_entry_count / self.config.queue_length)
        if page_number > pages_total:
            raise exceptions.CommandError(
                "Requested page number is out of bounds.\n"
                "There are **%(total)s** pages.",
                fmt_args={"total": pages_total},
            )

        # Get current entry info if any.
        current_progress = ""
        if player.is_playing and player.current_entry:
            song_progress = format_song_duration(player.progress)
            song_total = (
                format_song_duration(player.current_entry.duration_td)
                if player.current_entry.duration is not None
                else _D("(unknown duration)", ssd_)
            )
            added_by = _D("[autoplaylist]", ssd_)
            cur_entry_channel = player.current_entry.channel
            cur_entry_author = player.current_entry.author
            if cur_entry_channel and cur_entry_author:
                added_by = cur_entry_author.name

            current_progress = _D(
                "Currently playing: `%(title)s`\n"
                "Added by: `%(user)s`\n"
                "Progress: `[%(progress)s/%(total)s]`\n",
                ssd_,
            ) % {
                "title": _D(player.current_entry.title, ssd_),
                "user": added_by,
                "progress": song_progress,
                "total": song_total,
            }

        # calculate start and stop slice indices
        start_index = self.config.queue_length * page_number
        end_index = start_index + self.config.queue_length
        starting_at = start_index + 1  # add 1 to index for display.

        # add the tracks to the embed fields
        tracks_list = ""
        tracks_per_page = 0
        queue_segment = list(player.playlist.entries)[start_index:end_index]
        for idx, item in enumerate(queue_segment, starting_at):
            if item == player.current_entry:
                # TODO: remove this debug later
                log.debug("Skipped the current playlist entry.")
                continue

            added_by = _D("[autoplaylist]", ssd_)
            if item.channel and item.author:
                added_by = item.author.name

            # shorten the titles to get more tracks in the list.
            title = item.title
            if len(item.title) > 40:
                title = item.title[:40] + " ..."

            next_track_list = _D(
                "**Entry #%(index)s:**"
                "Title: `%(title)s`\n"
                "Added by: `%(user)s`\n\n",
                ssd_,
            ) % {"index": idx, "title": _D(title, ssd_), "user": added_by}
            # We limit the track list, and leave extra space for the rest of the description text.
            if (len(tracks_list) + len(next_track_list)) < 3840:
                tracks_per_page += 1
                tracks_list += next_track_list

        if (
            self.config.queue_length > tracks_per_page
            and total_entry_count > self.config.queue_length
        ):
            log.warning(
                "You may have QueueLength set too high! "
                "The setting is %(option)d but we could only list %(count)d tracks.",
                {"option": self.config.queue_length, "count": tracks_per_page},
            )

        embed = Response(
            _D(
                "%(progress)s"
                "There are `%(total)s` entries in the queue.\n"
                "Here are the next %(per_page)s songs, starting at song #%(start)s\n"
                "\n%(tracks)s",
                ssd_,
            )
            % {
                "progress": current_progress,
                "total": total_entry_count,
                "per_page": self.config.queue_length,
                "start": starting_at,
                "tracks": tracks_list,
            },
            title=_D("Songs in queue", ssd_),
            delete_after=self.config.delete_delay_long,
        )

        # handle sending or editing the queue message.
        if update_msg:
            q_msg = await self.safe_edit_message(update_msg, embed, send_if_fail=True)
        else:
            if pages_total <= 1:
                q_msg = await self.safe_send_message(channel, embed)
            else:
                q_msg = await self.safe_send_message(channel, embed)

        if pages_total <= 1:
            log.debug("Not enough entries to paginate the queue.")
            return None

        if not q_msg:
            log.warning("Could not post queue message, no message to add reactions to.")
            raise exceptions.CommandError(
                "Try that again. MusicBot couldn't make or get a reference to the queue message.\n"
                "If the issue persists, file a bug report."
            )

        # set up the page numbers to be used by reactions.
        # this essentially make the pages wrap around.
        prev_index = page_number - 1
        next_index = page_number + 1
        if prev_index < 0:
            prev_index = pages_total
        if next_index > pages_total:
            next_index = 0

        for r in [EMOJI_PREV_ICON, EMOJI_NEXT_ICON, EMOJI_CROSS_MARK_BUTTON]:
            await q_msg.add_reaction(r)

        def _check_react(reaction: discord.Reaction, user: discord.Member) -> bool:
            # Do not check for the requesting author, any reaction is valid.
            if not self.user:
                return False
            return q_msg.id == reaction.message.id and user.id != self.user.id

        try:
            reaction, _user = await self.wait_for(
                "reaction_add",
                timeout=self.config.delete_delay_long,
                check=_check_react,
            )
            if reaction.emoji == EMOJI_NEXT_ICON:
                await q_msg.clear_reactions()
                await self.cmd_queue(
                    ssd_, guild, channel, player, str(next_index), q_msg
                )

            if reaction.emoji == EMOJI_PREV_ICON:
                await q_msg.clear_reactions()
                await self.cmd_queue(
                    ssd_, guild, channel, player, str(prev_index), q_msg
                )

            if reaction.emoji == EMOJI_CROSS_MARK_BUTTON:
                await self.safe_delete_message(q_msg)

        except asyncio.TimeoutError:
            await self.safe_delete_message(q_msg)

        return None


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} <FROM> <TO>\n"
            + _Dd("    Move song at position FROM to position TO.\n"),
        ],
        # fmt: on
        desc=_Dd(
            "Swap existing songs in the queue using their position numbers.\n"
            "Use the queue command to find track position numbers.\n"
        ),
    )
    async def cmd_move(
        self,
        ssd_: Optional[GuildSpecificData],
        player: MusicPlayer,
        guild: discord.Guild,
        channel: MessageableChannel,
        command: str,
        leftover_args: List[str],
    ) -> CommandResponse:
        """
        Swaps the location of a song within the playlist.
        """
        if not player.current_entry:
            return Response(
                _D(
                    "There are no songs queued. Play something with a play command.",
                    ssd_,
                ),
            )

        indexes = []
        try:
            indexes.append(int(command) - 1)
            indexes.append(int(leftover_args[0]) - 1)
        except (ValueError, IndexError) as e:
            raise exceptions.CommandError("Song positions must be integers!") from e

        for i in indexes:
            if i < 0 or i > len(player.playlist.entries) - 1:
                raise exceptions.CommandError(
                    "You gave a position outside the playlist size!"
                )

        await self.safe_send_message(
            channel,
            Response(
                _D(
                    "Successfully moved song from position %(from)s in queue to position %(to)s!",
                    self.server_data[guild.id],
                )
                % {"from": indexes[0] + 1, "to": indexes[1] + 1},
            ),
        )

        song = player.playlist.delete_entry_at_index(indexes[0])

        player.playlist.insert_entry_at_index(indexes[1], song)
        return None


    @command_helper(desc=_Dd("Shuffle all current tracks in the queue."))
    async def cmd_shuffle(
        self,
        ssd_: Optional[GuildSpecificData],
        channel: MessageableChannel,
        player: MusicPlayer,
    ) -> CommandResponse:
        """
        Shuffle all tracks in the player queue for the calling guild.
        """

        player.playlist.shuffle()

        cards = [
            "\N{BLACK SPADE SUIT}",
            "\N{BLACK CLUB SUIT}",
            "\N{BLACK HEART SUIT}",
            "\N{BLACK DIAMOND SUIT}",
        ]
        random.shuffle(cards)

        hand = await self.safe_send_message(
            channel, Response(" ".join(cards), force_text=True)
        )
        await asyncio.sleep(0.6)

        if hand:
            for _ in range(4):
                random.shuffle(cards)
                await self.safe_edit_message(
                    hand, Response(" ".join(cards), force_text=True)
                )
                await asyncio.sleep(0.6)

            await self.safe_delete_message(hand)
        return Response(_D("Shuffled all songs in the queue.", ssd_))


    @command_helper(desc=_Dd("Removes all songs currently in the queue."))
    async def cmd_clear(
        self,
        ssd_: Optional[GuildSpecificData],
        _player: MusicPlayer,
        guild: discord.Guild,
    ) -> CommandResponse:
        """
        Clears the playlist but does not skip current playing track.
        If no player is available the queue file will be removed if it exists.
        """

        # Ensure player is not none and that there is actually something queued.
        # Note: current_entry is the playing track, not a queue entry — don't count it.
        if _player and not _player.playlist.entries:
            raise exceptions.CommandError(
                "There is nothing in the queue to clear."
            )

        # Try to gracefully clear the guild queue if we're not in a vc.
        if not _player:
            queue_path = self.config.data_path.joinpath(
                f"{guild.id}/{DATA_GUILD_FILE_QUEUE}"
            )
            try:
                queue_path.unlink()
            except FileNotFoundError:
                pass  # Silently ignore if file doesn't exist.
            except PermissionError:
                log.error(
                    "Missing permissions to delete queue file for %(guild)s(%(id)s) at: %(path)s",
                    {"guild": guild.name, "id": guild.id, "path": queue_path},
                )
            except OSError:
                log.exception(
                    "OS level error while trying to delete queue file: %(path)s",
                    {"path": queue_path},
                )
        else:
            _player.playlist.clear()  # Clear playlist from vc

        return Response(_D("Cleared all songs from the queue.", ssd_))


    @command_helper(
        usage=[
            "{cmd} [POSITION]\n"
            + _Dd("    Remove a song at the end of the queue or at [POSITION].\n"),
            "{cmd} <FROM> <TO>\n"
            + _Dd("    Remove songs from position FROM to position TO.\n"),
            "{cmd} <@USER>\n" + _Dd("    Remove songs added by the mentioned user.\n"),
        ],
        desc=_Dd(
            "Remove a song from the queue at POSITION specified.\n"
            "Remove multiple songs from the queue from position FROM to position TO specified.\n"
            "Remove all songs from the queue added by the mentioned user.\n"
            "If the user-mention, position or positions are omitted, the song at the end of the queue is removed.\n"
            "Use the queue command to find position number of your track.\n"
            "However, positions of all songs are changed when a new song starts playing.\n"
        ),
    )
    async def cmd_remove(
        self,
        ssd_: Optional[GuildSpecificData],
        user_mentions: UserMentions,
        author: discord.Member,
        permissions: PermissionGroup,
        player: MusicPlayer,
        leftover_args: List[str],
        position: str = "",
    ) -> CommandResponse:
        """
        Command to remove entries from the player queue.
        You can:
        - Provide one position: `remove 3` removes song at position 3.
        - Provide two positions: `remove 3 6` removes songs 3 through 6.
        - Mention a user: `remove @user` removes their entries.
        - Provide nothing: `remove` removes the last song. (LIFO-style)
        """

        if not player.playlist.entries:
            raise exceptions.CommandError("Nothing in the queue to remove!")

        # removing range (2 positions used, FROM and TO)
        if len(leftover_args) == 1:
            indexes = []
            try:
                indexes.append(int(position) - 1)
                indexes.append(int(leftover_args[0]) - 1)
            except (ValueError, IndexError) as e:
                raise exceptions.CommandError("Song positions must be integers!") from e

            for i in indexes:
                if i < 0 or i > len(player.playlist.entries) - 1:
                    raise exceptions.CommandError(
                        "Invalid positions. Use the queue command to find queue positions."
                    )

            # if wrong indices are the wrong order, simply reverse order
            if indexes[0] > indexes[1]:
                temp_index = indexes[0]
                indexes[0] = indexes[1]
                indexes[1] = temp_index

            permission_to_remove = permissions.remove

            # checks to see if all authors of entries to be removed is the same as the user running the cmd
            if not permission_to_remove:
                # Collects the authors of playlist entries from the given range
                authors = [
                    player.playlist.get_entry_at_index(idx).author
                    for idx in range(indexes[0], indexes[1] + 1)
                ]
                permission_to_remove = set(authors) == {author}

            if not permission_to_remove:
                raise exceptions.PermissionsError(
                    "You do not have the permission to remove all the songs in the given range from the queue.\n"
                )

            player.playlist.removerange(indexes[0], indexes[1])

            return Response(
                _D(
                    "Successfully removed songs %(from)s through %(to)s!",
                    ssd_,
                )
                % {"from": indexes[0] + 1, "to": indexes[1] + 1},
            )

        # else: (if no range is set, but user-mentions is set.)
        if user_mentions:
            for user in user_mentions:
                if permissions.remove or author == user:
                    try:
                        entry_indexes = [
                            e for e in player.playlist.entries if e.author == user
                        ]
                        for entry in entry_indexes:
                            player.playlist.entries.remove(entry)
                        entry_text = f"{len(entry_indexes)} item"
                        if len(entry_indexes) > 1:
                            entry_text += "s"
                        return Response(
                            _D("Removed `%(track)s` added by `%(user)s`", ssd_)
                            % {"track": entry_text, "user": user.name},
                        )

                    except ValueError as e:
                        raise exceptions.CommandError(
                            "Nothing found in the queue from user `%(user)s`",
                            fmt_args={"user": user.name},
                        ) from e

                raise exceptions.PermissionsError(
                    "You do not have the permission to remove that entry from the queue.\n"
                    "You must be the one who queued it or have instant skip permissions.",
                )
        # End user-mentions.

        # if no argument was given, get the last item in the queue.
        if not position:
            idx = len(player.playlist.entries)
        else:
            try:
                idx = int(position)
            except (TypeError, ValueError) as e:
                raise exceptions.CommandError(
                    "Invalid entry number. Use the queue command to find queue positions.",
                ) from e

        if idx < 1 or idx > len(player.playlist.entries):
            raise exceptions.CommandError(
                "Invalid entry number. Use the queue command to find queue positions.",
            )

        if (
            permissions.remove
            or author == player.playlist.get_entry_at_index(idx - 1).author
        ):
            entry = player.playlist.delete_entry_at_index((idx - 1))
            if entry.channel and entry.author:
                return Response(
                    _D("Removed entry `%(track)s` added by `%(user)s`", ssd_)
                    % {"track": _D(entry.title, ssd_), "user": entry.author.name},
                )

            return Response(
                _D("Removed entry `%(track)s`", ssd_)
                % {"track": _D(entry.title, ssd_)},
            )

        raise exceptions.PermissionsError(
            "You do not have the permission to remove that entry from the queue.\n"
            "You must be the one who queued it or have instant skip permissions.",
        )


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} <add | remove> [URL]\n"
            + _Dd("    Adds or removes the specified song or currently playing song to/from the current playlist.\n"),

            "{cmd} add all\n"
            + _Dd("    Adds the entire queue to the guilds playlist.\n"),

            "{cmd} queue [NAME]\n"
            + _Dd(
                "    Add all tracks in the given auto playlist to the normal playback queue.\n"
                "    If playlist name is omitted, the currently loaded playlist is used.\n"
            ),

            "{cmd} clear [NAME]\n"
            + _Dd(
                "    Clear all songs from the named playlist file.\n"
                "    If playlist name is omitted, the currently loaded playlist is emptied.\n"
            ),

            "{cmd} show\n"
            + _Dd("    Show the currently selected playlist and a list of existing playlist files.\n"),

            "{cmd} restart\n"
            + _Dd(
                "    Reload the auto playlist queue, restarting at the first track unless randomized.\n"
            ),

            "{cmd} set <NAME>\n"
            + _Dd("    Set a playlist as default for this guild and reloads the guild auto playlist.\n"),

            "{cmd} reload [NAME]\n"
            + _Dd(
                "    Reload the given playlist from disk into memory, but does not update the current auto playlist queue."
            ),
        ],
        # fmt: on
        desc=_Dd(
            "Manage auto playlist files and per-guild settings.\n"
            "Auto playlists use their own queue, only playing when the main queue is empty."
        ),
        remap_subs={"+": "add", "-": "remove"},
    )
    async def cmd_autoplaylist(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        author: discord.Member,
        channel: GuildMessageableChannels,
        voice_channel: Optional[VoiceableChannel],
        message: discord.Message,
        _player: Optional[MusicPlayer],
        player: MusicPlayer,
        option: str,
        opt_url: str = "",
    ) -> CommandResponse:
        """
        Manage auto playlists globally and per-guild.
        """
        option = option.lower()
        if option not in [
            "+",
            "-",
            "add",
            "remove",
            "clear",
            "show",
            "set",
            "restart",
            "queue",
            "reload",
        ]:
            raise exceptions.CommandError(
                "Invalid sub-command given. Use `help autoplaylist` for usage examples.",
            )

        def _get_url() -> str:
            url = self._get_song_url_or_none(opt_url, _player)

            if not url:
                raise exceptions.CommandError("The supplied song link is invalid")
            return url

        if option in ["+", "add"] and opt_url.lower() == "all":
            if not player.playlist.entries:
                raise exceptions.CommandError(
                    "The queue is empty. Add some songs with a play command!",
                )

            added_songs = set()
            for e in player.playlist.entries:
                if e.url not in self.server_data[guild.id].autoplaylist:
                    await self.server_data[guild.id].autoplaylist.add_track(e.url)
                    added_songs.add(e.url)

            if not added_songs:
                return Response(
                    _D("All songs in the queue are already in the autoplaylist.", ssd_)
                )

            return Response(
                _D("Added %(number)d songs to the autoplaylist.", ssd_)
                % {"number": len(added_songs)},
            )

        if option in ["+", "add"]:
            url = _get_url()
            self._do_song_blocklist_check(url)
            if url not in self.server_data[guild.id].autoplaylist:
                await self.server_data[guild.id].autoplaylist.add_track(url)
                return Response(
                    _D("Added `%(url)s` to the autoplaylist.", ssd_) % {"url": url},
                )
            raise exceptions.CommandError(
                "This song is already in the autoplaylist.",
            )

        if option in ["-", "remove"]:
            url = _get_url()
            if url in self.server_data[guild.id].autoplaylist:
                await self.server_data[guild.id].autoplaylist.remove_track(
                    url,
                    ex=UserWarning(
                        f"Removed by command from user:  {author.id}/{author.name}#{author.discriminator}"
                    ),
                    delete_from_ap=True,
                )
                return Response(
                    _D("Removed `%(url)s` from the autoplaylist.", ssd_) % {"url": url},
                )
            raise exceptions.CommandError(
                "This song is not yet in the autoplaylist.",
            )

        if option == "restart":
            apl = self.server_data[guild.id].autoplaylist
            await apl.load(force=True)
            player.autoplaylist = list(apl)
            return Response(
                _D(
                    "Loaded a fresh copy of the playlist: `%(file)s`",
                    ssd_,
                )
                % {"file": apl.filename}
            )

        if option == "show":
            self.playlist_mgr.discover_playlists()
            filename = " "
            if ssd_:
                filename = ssd_.autoplaylist.filename
            names = "\n".join([f"`{pl}`" for pl in self.playlist_mgr.playlist_names])
            return Response(
                _D(
                    "**Current Playlist:** `%(playlist)s`"
                    "**Available Playlists:**\n%(names)s",
                    ssd_,
                )
                % {"playlist": filename, "names": names},
                delete_after=self.config.delete_delay_long,
            )

        if option == "set":
            if not opt_url:
                raise exceptions.CommandError(
                    "You must provide a playlist filename.",
                )

            # Add file extension if one was not given.
            if not opt_url.lower().endswith(".txt"):
                opt_url += ".txt"

            # Update the server specific data.
            pl = self.playlist_mgr.get_playlist(opt_url)
            self.server_data[guild.id].autoplaylist = pl
            await self.server_data[guild.id].save_guild_options_file()
            await pl.load()

            # Update the player copy if needed.
            if _player and self.config.auto_playlist:
                _player.autoplaylist = list(pl)

            new_msg = ""
            if not self.playlist_mgr.playlist_exists(opt_url):
                new_msg = _D(
                    "\nThis playlist is new, you must add songs to save it to disk!",
                    ssd_,
                )
            return Response(
                _D(
                    "The playlist for this server has been updated to: `%(name)s`%(note)s",
                    ssd_,
                )
                % {"name": opt_url, "note": new_msg},
            )

        if option == "clear":
            if not opt_url and ssd_:
                plname = ssd_.autoplaylist.filename
            else:
                plname = opt_url.lower()
                if not plname.endswith(".txt"):
                    plname += ".txt"
                if not self.playlist_mgr.playlist_exists(plname):
                    raise exceptions.CommandError(
                        "No playlist file exists with the name: `%(playlist)s`",
                        fmt_args={"playlist": plname},
                    )
            pl = self.playlist_mgr.get_playlist(plname)
            await pl.clear_all_tracks(f"Playlist was cleared by user: {author}")
            return Response(
                _D("The playlist `%(playlist)s` has been cleared.", ssd_)
                % {"playlist": plname}
            )

        if option == "queue":
            if not voice_channel:
                raise exceptions.CommandError(
                    "You must be in a voice channel to use this command."
                )
            if not opt_url and ssd_:
                plname = ssd_.autoplaylist.filename
            else:
                plname = opt_url.lower()
                if not plname.endswith(".txt"):
                    plname += ".txt"
                if not self.playlist_mgr.playlist_exists(plname):
                    raise exceptions.CommandError(
                        "No playlist file exists with the name: `%(playlist)s`",
                        fmt_args={"playlist": plname},
                    )

            premsg = _D(
                "The tracks in playlist `%(playlist)s` will be added to the queue.\n"
                "Please wait while MusicBot processes the playlist.",
                ssd_,
            ) % {"playlist": plname}
            await self.safe_send_message(
                channel,
                Response(premsg, reply_to=message),
            )

            try:
                info = await self.downloader.extract_info(
                    f"mbapl://{plname}", download=False, process=True
                )
            except Exception as e:
                # TODO: i18n for translated exceptions.
                info = None
                log.exception("Issue with extract_info(): ")
                if isinstance(e, exceptions.MusicbotException):
                    raise
                raise exceptions.CommandError(
                    "Failed to extract info due to error:\n%(raw_error)s",
                    fmt_args={"raw_error": e},
                ) from e

            entries: List[EntryTypes] = []
            if info:
                _player = self.get_player_in(guild)
                if _player is None:
                    player = await self.get_player(voice_channel, create=True)
                else:
                    player = _player
                entries, _pos = await player.playlist.import_from_info(
                    info,
                    head=False,
                    channel=channel,
                    author=author,
                )
                if len(entries) and player.is_stopped:
                    player.play()

            return Response(
                _D(
                    "Added %(number)d track(s) to the queue from playlist `%(playlist)s`",
                    ssd_,
                )
                % {"number": len(entries), "playlist": plname}
            )

        if option == "reload":
            if not opt_url and ssd_:
                plname = ssd_.autoplaylist.filename
            else:
                plname = opt_url.lower()
                if not plname.endswith(".txt"):
                    plname += ".txt"
                if not self.playlist_mgr.playlist_exists(plname):
                    raise exceptions.CommandError(
                        "No playlist file exists with the name: `%(playlist)s`",
                        fmt_args={"playlist": plname},
                    )
            await self.playlist_mgr.get_playlist(plname).load()
            return Response(_D("The playlist has been reloaded from disk.", ssd_))

        return None


    @command_helper(
        desc=_Dd(
            "Reset the auto playlist queue by copying it back into player memory.\n"
            "This command will be removed in a future version, replaced by the autoplaylist command(s)."
        )
    )
    async def cmd_resetplaylist(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        player: MusicPlayer,
    ) -> CommandResponse:
        """
        Deprecated command, to be replaced with autoplaylist restart sub-command.
        """
        player.autoplaylist = list(self.server_data[guild.id].autoplaylist)
        return Response(
            _D("\N{OK HAND SIGN}", ssd_),
            force_text=True,
        )


    @command_helper(
        usage=["{cmd} <URL>"],
        desc=_Dd("Dump the individual URLs of a playlist to a file."),
    )
    async def cmd_pldump(
        self,
        ssd_: Optional[GuildSpecificData],
        author: discord.Member,
        song_subject: str,
    ) -> CommandResponse:
        """
        Extracts all URLs from a playlist and create a file attachment with the resulting links.
        This method does not validate the resulting links are actually playable.
        """

        song_url = self.downloader.get_url_or_none(song_subject)
        if not song_url:
            raise exceptions.CommandError(
                "The given URL was not a valid URL.",
            )

        try:
            info = await self.downloader.extract_info(
                song_url, download=False, process=True
            )
        # TODO: i18n stuff with translatable exceptions.
        except Exception as e:
            raise exceptions.CommandError(
                "Could not extract info from input url\n%(raw_error)s\n",
                fmt_args={"raw_error": e},
            )

        if not info.get("entries", None):
            raise exceptions.CommandError("This does not seem to be a playlist.")

        filename = "playlist.txt"
        if info.title:
            safe_title = slugify(info.title)
            filename = f"playlist_{safe_title}.txt"

        with BytesIO() as fcontent:
            total = info.playlist_count or info.entry_count
            fcontent.write(f"# Title:  {info.title}\n".encode("utf8"))
            fcontent.write(f"# Total:  {total}\n".encode("utf8"))
            fcontent.write(f"# Extractor:  {info.extractor}\n\n".encode("utf8"))

            for item in info.get_entries_objects():
                # TODO: maybe add track-name as a comment?
                url = item.get_playable_url()
                line = f"{url}\n"
                fcontent.write(line.encode("utf8"))

            fcontent.seek(0)
            msg_str = _D("Here is the playlist dump for:  %(url)s", ssd_) % {
                "url": song_url
            }
            datafile = discord.File(fcontent, filename=filename)

            return Response(msg_str, send_to=author, files=[datafile], force_text=True)

