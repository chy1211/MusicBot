"""Moderation, configuration, permissions, and bot lifecycle commands."""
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
import uuid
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


class AdminCommandsMixin:
    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} add <@USER>\n"
            + _Dd("    Block a mentioned user."),

            "{cmd} remove <@USER>\n"
            + _Dd("    Unblock a mentioned user."),

            "{cmd} status <@USER>\n"
            + _Dd("    Show the block status of a mentioned user."),
        ],
        # fmt: on
        desc=_Dd(
            "Manage the users in the user block list.\n"
            "Blocked users are forbidden from using all bot commands.\n"
        ),
        remap_subs={"+": "add", "-": "remove", "?": "status"},
    )
    async def cmd_blockuser(
        self,
        ssd_: Optional[GuildSpecificData],
        user_mentions: UserMentions,
        option: str,
        leftover_args: List[str],
    ) -> CommandResponse:
        """
        Usage:
            {command_prefix}blockuser [add | remove | status] @UserName [@UserName2 ...]

        Manage users in the block list.
        Blocked users are forbidden from using all bot commands.
        """

        if not user_mentions and not leftover_args:
            raise exceptions.CommandError(
                "You must mention a user or provide their ID number.",
            )

        if option not in ["+", "-", "?", "add", "remove", "status"]:
            raise exceptions.CommandError(
                "Invalid sub-command given. Use `help blockuser` for usage examples."
            )

        for p_user in leftover_args:
            if p_user.isdigit():
                u = self.get_user(int(p_user))
                if u:
                    user_mentions.append(u)

        if not user_mentions:
            raise exceptions.CommandError(
                "MusicBot could not find the user(s) you specified.",
            )

        for user in user_mentions.copy():
            if option in ["+", "add"] and user.id == self.config.owner_id:
                raise exceptions.CommandError(
                    "The owner cannot be added to the block list."
                )

            if option in ["+", "add"] and self.config.user_blocklist.is_blocked(user):
                log.info(
                    "Not adding user to block list, already blocked:  %(id)s/%(name)s",
                    {"id": user.id, "name": user.name},
                )
                user_mentions.remove(user)

            if option in ["-", "remove"] and not self.config.user_blocklist.is_blocked(
                user
            ):
                log.info(
                    "Not removing user from block list, not listed:  %(id)s/%(name)s",
                    {"id": user.id, "name": user.name},
                )
                user_mentions.remove(user)

        # allow management regardless, but tell the user if it will apply.
        if self.config.user_blocklist_enabled:
            status_msg = _D("User block list is currently enabled.", ssd_)
        else:
            status_msg = _D("User block list is currently disabled.", ssd_)

        old_len = len(self.config.user_blocklist)
        user_ids = {str(user.id) for user in user_mentions}

        if option in ["+", "add"]:
            if not user_mentions:
                raise exceptions.CommandError(
                    "Cannot add the users you listed, they are already added."
                )

            async with self.aiolocks["user_blocklist"]:
                self.config.user_blocklist.append_items(user_ids)

            n_users = len(self.config.user_blocklist) - old_len
            return Response(
                _D(
                    "%(number)s user(s) have been added to the block list.\n"
                    "%(status)s",
                    ssd_,
                )
                % {
                    "number": n_users,
                    "status": status_msg,
                }
            )

        if self.config.user_blocklist.is_disjoint(user_mentions):
            return Response(_D("None of those users are in the blacklist.", ssd_))

        if option in ["?", "status"]:
            ustatus = ""
            for user in user_mentions:
                blocked = _D("User: `%(user)s` is not blocked.\n", ssd_)
                if self.config.user_blocklist.is_blocked(user):
                    blocked = _D("User: `%(user)s` is blocked.\n", ssd_)
                ustatus += blocked % {"user": user.name}
            return Response(
                _D("**Block list status:**\n%(status)s\n%(users)s", ssd_)
                % {"status": status_msg, "users": ustatus},
            )

        async with self.aiolocks["user_blocklist"]:
            self.config.user_blocklist.remove_items(user_ids)

        n_users = old_len - len(self.config.user_blocklist)
        return Response(
            _D(
                "%(number)s user(s) have been removed from the block list.\n%(status)s",
                ssd_,
            )
            % {"number": n_users, "status": status_msg}
        )


    @owner_only
    @command_helper(
        usage=["{cmd} <add | remove> [SUBJECT]\n"],
        desc=_Dd(
            "Manage a block list applied to song requests and extracted song data.\n"
            "A subject may be a song URL or a word or phrase found in the track title.\n"
            "If subject is omitted, any currently playing track URL will be added instead.\n"
            "\n"
            "The song block list matches loosely, but is case-sensitive.\n"
            "This means adding 'Pie' will match 'cherry Pie' but not 'piecrust' in checks.\n"
        ),
        remap_subs={"+": "add", "-": "remove"},
    )
    async def cmd_blocksong(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        _player: Optional[MusicPlayer],
        option: str,
        leftover_args: List[str],
        song_subject: str = "",
    ) -> CommandResponse:
        """
        Command for managing the song block list.
        """
        if leftover_args:
            song_subject = " ".join([song_subject, *leftover_args])

        if not song_subject:
            valid_url = self._get_song_url_or_none(song_subject, _player)
            if not valid_url:
                raise exceptions.CommandError(
                    "You must provide a song subject if no song is currently playing.",
                )
            song_subject = valid_url

        if option not in ["+", "-", "add", "remove"]:
            raise exceptions.CommandError(
                "Invalid sub-command given. Use `help blocksong` for usage examples."
            )

        # allow management regardless, but tell the user if it will apply.
        if self.config.song_blocklist_enabled:
            status_msg = "Song block list is currently enabled."
        else:
            status_msg = "Song block list is currently disabled."

        if option in ["+", "add"]:
            if self.config.song_blocklist.is_blocked(song_subject):
                raise exceptions.CommandError(
                    "Subject `%(subject)s` is already in the song block list.",
                    fmt_args={"subject": song_subject},
                )

            # remove song from auto-playlist if it is blocked
            if (
                self.config.auto_playlist_remove_on_block
                and _player
                and _player.current_entry
                and song_subject == _player.current_entry.url
                and _player.current_entry.from_auto_playlist
            ):
                await self.server_data[guild.id].autoplaylist.remove_track(
                    song_subject,
                    ex=UserWarning("Removed and added to block list."),
                    delete_from_ap=True,
                )

            async with self.aiolocks["song_blocklist"]:
                self.config.song_blocklist.append_items([song_subject])

            return Response(
                _D(
                    "Added subject `%(subject)s` to the song block list.\n%(status)s",
                    ssd_,
                )
                % {"subject": song_subject, "status": status_msg}
            )

        # handle "remove" and "-"
        if not self.config.song_blocklist.is_blocked(song_subject):
            raise exceptions.CommandError(
                "The subject is not in the song block list and cannot be removed.",
            )

        async with self.aiolocks["song_blocklist"]:
            self.config.song_blocklist.remove_items([song_subject])

        return Response(
            _D(
                "Subject `%(subject)s` has been removed from the block list.\n%(status)s",
                ssd_,
            )
            % {"subject": song_subject, "status": status_msg}
        )


    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} add <ALIAS> <CMD> [ARGS]\n"
            + _Dd("    Add an new alias with optional arguments.\n"),

            "{cmd} remove <ALIAS>\n"
            + _Dd("    Remove an alias with the given name.\n"),

            "{cmd} <save | load>\n"
            + _Dd("    Reload or save aliases from/to the config file.\n"),
        ],
        # fmt: on
        desc=_Dd(
            "Allows management of aliases from discord. To see aliases use the help command."
        ),
        remap_subs={"+": "add", "-": "remove"},
    )
    async def cmd_setalias(
        self,
        ssd_: Optional[GuildSpecificData],
        opt: str,
        leftover_args: List[str],
        alias: str = "",
        cmd: str = "",
    ) -> CommandResponse:
        """
        Enable management of aliases from within discord.
        """
        opt = opt.lower()
        cmd = cmd.strip()
        args = " ".join(leftover_args)
        alias = alias.strip()
        if opt not in ["add", "remove", "save", "load"]:
            raise exceptions.CommandError(
                "Invalid option for command: `%(option)s`",
                fmt_args={"option": opt},
            )

        if opt == "load":
            self.aliases.load()
            return Response(_D("Aliases reloaded from config file.", ssd_))

        if opt == "save":
            try:
                self.aliases.save()
                return Response(_D("Aliases saved to config file.", ssd_))
            except (RuntimeError, OSError) as e:
                raise exceptions.CommandError(
                    "Failed to save aliases due to error:\n`%(raw_error)s`",
                    fmt_args={"raw_error": e},
                ) from e

        if opt == "add":
            if not alias or not cmd:
                raise exceptions.CommandError(
                    "You must supply an alias and a command to alias",
                )
            self.aliases.make_alias(alias, cmd, args)
            cmdstr = " ".join([cmd, args]).strip()
            return Response(
                _D(
                    "New alias added. `%(alias)s` is now an alias of `%(command)s`",
                    ssd_,
                )
                % {"alias": alias, "command": cmdstr}
            )

        if opt == "remove":
            if not alias:
                raise exceptions.CommandError(
                    "You must supply an alias name to remove.",
                )

            if not self.aliases.exists(alias):
                raise exceptions.CommandError(
                    "The alias `%(alias)s` does not exist.",
                    fmt_args={"alias": alias},
                )

            self.aliases.remove_alias(alias)
            return Response(
                _D("Alias `%(alias)s` was removed.", ssd_) % {"alias": alias}
            )

        return None


    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} missing\n"
            + _Dd("    Shows help text about any missing config options.\n"),

            "{cmd} diff\n"
            + _Dd("    Lists the names of options which have been changed since loading config file.\n"),

            "{cmd} list\n"
            + _Dd("    List the available config options and their sections.\n"),

            "{cmd} reload\n"
            + _Dd("    Reload the options.ini file from disk.\n"),

            "{cmd} help <SECTION> <OPTION>\n"
            + _Dd("    Shows help text for a specific option.\n"),

            "{cmd} show <SECTION> <OPTION>\n"
            + _Dd("    Display the current value of the option.\n"),

            "{cmd} save <SECTION> <OPTION>\n"
            + _Dd("    Saves the current value to the options file.\n"),

            "{cmd} set <SECTION> <OPTION> <VALUE>\n"
            + _Dd("    Validates the option and sets the config for the session, but not to file.\n"),

            "{cmd} reset <SECTION> <OPTION>\n"
            + _Dd("    Reset the option to its default value.\n"),
        ],
        # fmt: on
        desc=_Dd("Manage options.ini configuration from within Discord."),
    )
    async def cmd_config(
        self,
        ssd_: Optional[GuildSpecificData],
        user_mentions: UserMentions,
        channel_mentions: List[discord.abc.GuildChannel],
        option: str,
        leftover_args: List[str],
    ) -> CommandResponse:
        """
        Command to enable complex management of options.ini config file.
        """
        if user_mentions and channel_mentions:
            raise exceptions.CommandError(
                "Config cannot use channel and user mentions at the same time.",
            )

        option = option.lower()
        valid_options = [
            "missing",
            "diff",
            "list",
            "save",
            "help",
            "show",
            "set",
            "reload",
            "reset",
        ]
        if option not in valid_options:
            raise exceptions.CommandError(
                "Invalid option for command: `%(option)s`",
                fmt_args={"option": option},
            )

        # Show missing options with help text.
        if option == "missing":
            missed = ""
            for opt in sorted(self.config.register.ini_missing_options, key=str):
                missed += f"{opt}\n"  # pylint: disable=consider-using-join

            if not missed:
                missing = _D(
                    "*All config options are present and accounted for!*",
                    ssd_,
                )
            else:
                missing = _D(
                    "**Missing Options:**\n```\n%(missing)s```",
                    ssd_,
                ) % {"missing": missed}

            return Response(
                missing,
                delete_after=self.config.delete_delay_long,
            )

        # Show options names that have changed since loading.
        if option == "diff":
            changed = ""
            for opt in self.config.register.get_updated_options():
                changed += f"`{str(opt)}`\n"

            if not changed:
                changed = _D("No config options appear to be changed.", ssd_)
            else:
                changed = _D("**Changed Options:**\n%(changed)s", ssd_) % {
                    "changed": changed
                }

            return Response(
                changed,
                delete_after=self.config.delete_delay_long,
            )

        # List all available options.
        if option == "list":
            non_edit_opts = ""
            editable_opts = ""
            for opt in self.config.register.option_list:
                if opt.editable:
                    editable_opts += f"`{opt}`\n"
                else:
                    non_edit_opts += f"`{opt}`\n"

            opt_list = _D(
                "## Available Options:\n"
                "**Editable Options:**\n%(editable)s\n"
                "**Manual Edit Only:**\n%(manual)s",
                ssd_,
            ) % {
                "editable": editable_opts,
                "manual": non_edit_opts,
            }
            return Response(
                opt_list,
                delete_after=self.config.delete_delay_long,
            )

        # Try to reload options.ini file from disk.
        if option == "reload":
            try:
                new_conf = Config(self._config_file)
                await new_conf.async_validate(self)

                self.config = new_conf

                return Response(
                    _D("Config options reloaded from file successfully!", ssd_)
                )
            except Exception as e:
                raise exceptions.CommandError(
                    "Unable to reload Config due to the following error:\n%(raw_error)s",
                    fmt_args={"raw_error": e},
                ) from e

        # sub commands beyond here need 2 leftover_args
        if option in ["help", "show", "save", "set", "reset"]:
            largs = len(leftover_args)
            if (
                self.config.register.resolver_available
                and largs != 0
                and ((option == "set" and largs < 3) or largs < 2)
            ):
                # assume that section is omitted.
                possible_sections = self.config.register.get_sections_from_option(
                    leftover_args[0]
                )
                if len(possible_sections) == 0:
                    raise exceptions.CommandError(
                        "Could not resolve section name from option name. Please provide a valid section and option name.",
                    )
                if len(possible_sections) > 1:
                    raise exceptions.CommandError(
                        "The option given is ambiguous, please provide a section name.",
                    )
                # adjust the command arguments to include the resolved section.
                leftover_args = [list(possible_sections)[0]] + leftover_args
            elif largs < 2 or (option == "set" and largs < 3):
                raise exceptions.CommandError(
                    "You must provide a section name and option name for this command.",
                )

        # Get the command args from leftovers and check them.
        section_arg = leftover_args.pop(0)
        option_arg = leftover_args.pop(0)
        if user_mentions:
            leftover_args += [str(m.id) for m in user_mentions]
        if channel_mentions:
            leftover_args += [str(ch.id) for ch in channel_mentions]
        value_arg = " ".join(leftover_args)
        p_opt = self.config.register.get_config_option(section_arg, option_arg)

        if section_arg not in self.config.register.sections:
            sects = ", ".join(self.config.register.sections)
            raise exceptions.CommandError(
                "The section `%(section)s` is not available.\n"
                "The available sections are:  %(sections)s",
                fmt_args={"section": section_arg, "sections": sects},
            )

        if p_opt is None:
            option_arg = f"[{section_arg}] > {option_arg}"
            raise exceptions.CommandError(
                "The option `%(option)s` is not available.",
                fmt_args={"option": option_arg},
            )
        opt = p_opt

        # Display some commentary about the option and its default.
        if option == "help":
            default = _D(
                "This option can only be set by editing the config file.", ssd_
            )
            if opt.editable:
                default = _D(
                    "By default this option is set to: %(default)s",
                    ssd_,
                ) % {"default": opt.default}
            return Response(
                _D(
                    "**Option:** `%(config)s`\n%(comment)s\n\n%(default)s",
                    ssd_,
                )
                % {"config": opt, "comment": opt.comment, "default": default},
                delete_after=self.config.delete_delay_long,
            )

        # Save the current config value to the INI file.
        if option == "save":
            if not opt.editable:
                raise exceptions.CommandError(
                    "Option `%(option)s` is not editable. Cannot save to disk.",
                    fmt_args={"option": opt},
                )

            async with self.aiolocks["config_edit"]:
                saved = self.config.save_option(opt)

            if not saved:
                raise exceptions.CommandError(
                    "Failed to save the option:  `%(option)s`",
                    fmt_args={"option": opt},
                )
            return Response(
                _D(
                    "Successfully saved the option:  `%(config)s`",
                    ssd_,
                )
                % {"config": opt}
            )

        # Display the current config and INI file values.
        if option == "show":
            if not opt.editable:
                raise exceptions.CommandError(
                    "Option `%(option)s` is not editable, value cannot be displayed.",
                    fmt_args={"option": opt},
                )
            # TODO: perhaps make use of currently unused display value for empty configs.
            cur_val, ini_val, disp_val = self.config.register.get_values(opt)
            cur_val = str(cur_val)
            ini_val = str(ini_val)
            if not cur_val:
                cur_val = " " if not disp_val else disp_val
            if not ini_val:
                ini_val = " " if not disp_val else disp_val

            return Response(
                _D(
                    "**Option:** `%(config)s`\n"
                    "Current Value:  `%(loaded)s`\n"
                    "INI File Value:  `%(ini)s`",
                    ssd_,
                )
                % {
                    "config": opt,
                    "loaded": cur_val,
                    "ini": ini_val,
                }
            )

        # update a config variable, but don't save it.
        if option == "set":
            if not opt.editable:
                raise exceptions.CommandError(
                    "Option `%(option)s` is not editable. Cannot update setting.",
                    fmt_args={"option": opt},
                )

            if not value_arg:
                raise exceptions.CommandError(
                    "You must provide a section, option, and value for this sub command.",
                )

            log.debug(
                "Doing set with on %(config)s == %(value)s",
                {"config": opt, "value": value_arg},
            )
            async with self.aiolocks["config_update"]:
                updated = self.config.update_option(opt, value_arg)
            if not updated:
                raise exceptions.CommandError(
                    "Option `%(option)s` was not updated!",
                    fmt_args={"option": opt},
                )
            return Response(
                _D(
                    "Option `%(config)s` was updated for this session.\n"
                    "To save the change use `config save %(section)s %(option)s`",
                    ssd_,
                )
                % {"config": opt, "section": opt.section, "option": opt.option}
            )

        # reset an option to default value as defined in ConfigDefaults
        if option == "reset":
            if not opt.editable:
                raise exceptions.CommandError(
                    "Option `%(option)s` is not editable. Cannot reset to default.",
                    fmt_args={"option": opt},
                )

            # Use the default value from the option object
            default_value = self.config.register.to_ini(opt, use_default=True)

            # Prepare a user-friendly message for the reset operation
            # TODO look into option registry display code for use here
            reset_value_display = default_value if default_value else "an empty set"

            log.debug(
                "Resetting %(config)s to default %(value)s",
                {"config": opt, "value": default_value},
            )
            async with self.aiolocks["config_update"]:
                updated = self.config.update_option(opt, default_value)
            if not updated:
                raise exceptions.CommandError(
                    "Option `%(option)s` was not reset to default!",
                    fmt_args={"option": opt},
                )
            return Response(
                _D(
                    "Option `%(config)s` was reset to its default value `%(default)s`.\n"
                    "To save the change use `config save %(section)s %(option)s`",
                    ssd_,
                )
                % {
                    "config": opt,
                    "option": opt.option,
                    "section": opt.section,
                    "default": reset_value_display,
                }
            )

        return None


    @owner_only
    @command_helper(desc=_Dd("Deprecated command, use the config command instead."))
    async def cmd_option(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        option: str,
        value: str,
    ) -> CommandResponse:
        """
        Command previously used to change boolean options in config.
        Replaced by the config command.
        """
        raise exceptions.CommandError(
            "The option command is deprecated, use the config command instead.",
        )


    @owner_only
    @command_helper(
        usage=["{cmd} <info | clear | update>"],
        desc=_Dd(
            "Display information about cache storage or clear cache according to configured limits.\n"
            "Using update option will scan the cache for external changes before displaying details."
        ),
    )
    async def cmd_cache(
        self, ssd_: Optional[GuildSpecificData], opt: str = "info"
    ) -> CommandResponse:
        """
        Command to enable cache management from discord.
        """
        opt = opt.lower()
        if opt not in ["info", "update", "clear"]:
            raise exceptions.CommandError(
                "Invalid option specified, use: info, update, or clear"
            )

        # actually query the filesystem.
        if opt == "update":
            self.filecache.scan_audio_cache()
            # force output of info after we have updated it.
            opt = "info"

        # report cache info as it is.
        if opt == "info":
            save_videos = [_D("Disabled", ssd_), _D("Enabled", ssd_)][
                self.config.save_videos
            ]
            time_limit = _D("%(time)s days", ssd_) % {
                "time": self.config.storage_limit_days
            }
            size_limit = format_size_from_bytes(self.config.storage_limit_bytes)

            if not self.config.storage_limit_bytes:
                size_limit = _D("Unlimited", ssd_)

            if not self.config.storage_limit_days:
                time_limit = _D("Unlimited", ssd_)

            cached_bytes, cached_files = self.filecache.get_cache_size()
            return Response(
                _D(
                    "**Video Cache:** *%(state)s*\n"
                    "**Storage Limit:** *%(size)s*\n"
                    "**Time Limit:** *%(time)s*\n"
                    "\n"
                    "**Cached Now:  %(used)s in %(files)s file(s).",
                    ssd_,
                )
                % {
                    "state": save_videos,
                    "size": size_limit,
                    "time": time_limit,
                    "used": format_size_from_bytes(cached_bytes),
                    "files": cached_files,
                },
                delete_after=self.config.delete_delay_long,
            )

        # clear cache according to settings.
        if opt == "clear":
            if self.filecache.cache_dir_exists():
                if self.filecache.delete_old_audiocache():
                    return Response(
                        _D(
                            "Cache has been cleared.",
                            ssd_,
                        ),
                    )

                raise exceptions.CommandError(
                    "**Failed** to delete cache, check logs for more info...",
                )
            return Response(
                _D("No cache found to clear.", ssd_),
            )
        # TODO: maybe add a "purge" option that fully empties cache regardless of settings.
        return None


    @command_helper(
        usage=["{cmd} [RANGE]"],
        desc=_Dd(
            "Search for and remove bot messages and commands from the calling text channel.\n"
            "Optionally supply a number of messages to search through, 50 by default 500 max.\n"
            "This command may be slow if larger ranges are given.\n"
        ),
    )
    async def cmd_clean(
        self,
        ssd_: Optional[GuildSpecificData],
        message: Optional[discord.Message],
        channel: MessageableChannel,
        guild: discord.Guild,
        author: discord.Member,
        search_range_str: str = "50",
    ) -> CommandResponse:
        """
        Uses channel.purge() to delete valid bot messages or commands from the calling channel.
        """

        try:
            float(search_range_str)  # lazy check
            search_range = min(int(search_range_str), 500)
        except ValueError:
            return Response(
                _D(
                    "Invalid parameter. Please provide a number of messages to search.",
                    ssd_,
                )
            )

        # TODO:  add alias names to the command names list here.
        # cmd_names = await self.gen_cmd_list(message)

        def is_possible_command_invoke(entry: discord.Message) -> bool:
            prefix_list = self.server_data[guild.id].command_prefix_list
            content = entry.content
            for prefix in prefix_list:
                if content.startswith(prefix):
                    content = content.replace(prefix, "", 1).strip()
                    if content:
                        # TODO: this should check for command names and alias names.
                        return True
            return False

        delete_invokes = True
        delete_all = (
            channel.permissions_for(author).manage_messages
            or self.config.owner_id == author.id
        )

        def check(message: discord.Message) -> bool:
            if is_possible_command_invoke(message) and delete_invokes:
                return delete_all or message.author == author
            return message.author == self.user

        if isinstance(
            channel,
            (discord.DMChannel, discord.GroupChannel, discord.PartialMessageable),
        ):
            # TODO: maybe fix this to work?
            raise exceptions.CommandError("Cannot use purge on private DM channel.")

        if channel.permissions_for(guild.me).manage_messages:
            deleted = await channel.purge(
                check=check, limit=search_range, before=message if message else discord.utils.utcnow()
            )
            return Response(
                _D("Cleaned up %(number)s message(s).", ssd_)
                % {"number": len(deleted)},
            )
        return ErrorResponse(
            _D("Bot does not have permission to manage messages.", ssd_)
        )


    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} list\n"
            + _Dd("    Show loaded groups and list permission options.\n"),

            "{cmd} reload\n"
            + _Dd("    Reloads permissions from the permissions.ini file.\n"),

            "{cmd} add <GROUP>\n"
            + _Dd("    Add new group with defaults.\n"),

            "{cmd} remove <GROUP>\n"
            + _Dd("    Remove existing group.\n"),

            "{cmd} help <PERMISSION>\n"
            + _Dd("    Show help text for the permission option.\n"),

            "{cmd} show <GROUP> <PERMISSION>\n"
            + _Dd("    Show permission value for given group and permission.\n"),

            "{cmd} save <GROUP>\n"
            + _Dd("    Save permissions group to file.\n"),

            "{cmd} set <GROUP> <PERMISSION> [VALUE]\n"
            + _Dd("    Set permission value for the group.\n"),
        ],
        # fmt: on
        desc=_Dd("Manage permissions.ini configuration from within discord."),
    )
    async def cmd_setperms(
        self,
        ssd_: Optional[GuildSpecificData],
        user_mentions: UserMentions,
        leftover_args: List[str],
        option: str = "list",
    ) -> CommandResponse:
        """
        Allows management of permissions.ini settings for the bot.
        """
        # TODO: add a method to clear / reset to default.
        if user_mentions:
            raise exceptions.CommandError(
                "Permissions cannot use channel and user mentions at the same time.",
            )

        option = option.lower()
        valid_options = [
            "list",
            "add",
            "remove",
            "save",
            "help",
            "show",
            "set",
            "reload",
        ]
        if option not in valid_options:
            raise exceptions.CommandError(
                "Invalid option for command: `%(option)s`",
                fmt_args={"option": option},
            )

        # Reload the permissions file from disk.
        if option == "reload":
            try:
                new_permissions = Permissions(self._perms_file)
                # Set the owner ID in case it wasn't auto...
                new_permissions.set_owner_id(self.config.owner_id)
                await new_permissions.async_validate(self)

                self.permissions = new_permissions

                return Response(
                    _D("Permissions reloaded from file successfully!", ssd_)
                )
            except Exception as e:
                raise exceptions.CommandError(
                    "Unable to reload Permissions due to an error:\n%(raw_error)s",
                    fmt_args={"raw_error": e},
                ) from e

        # List permission groups and available permission options.
        if option == "list":
            gl = []
            for section in self.permissions.register.sections:
                gl.append(f"`{section}`\n")

            editable_opts = ""
            for opt in self.permissions.register.option_list:
                if opt.section != DEFAULT_PERMS_GROUP_NAME:
                    continue

                # if opt.editable:
                editable_opts += f"`{opt.option}`\n"

            groups = "".join(gl)
            opt_list = _D(
                "## Available Groups:\n%(groups)s\n"
                "## Available Options:\n"
                "%(options)s\n",
                ssd_,
            ) % {
                "groups": groups,
                "options": editable_opts,
            }
            return Response(
                opt_list,
                delete_after=self.config.delete_delay_long,
            )

        # sub commands beyond here need 2 leftover_args
        if option in ["help", "show", "save", "add", "remove"]:
            if len(leftover_args) < 1:
                raise exceptions.CommandError(
                    "You must provide a group or option name for this command.",
                )
        if option == "set" and len(leftover_args) < 3:
            raise exceptions.CommandError(
                "You must provide a group, option, and value to set for this command.",
            )

        # Get the command args from leftovers and check them.
        group_arg = ""
        option_arg = ""
        if option == "help":
            group_arg = DEFAULT_PERMS_GROUP_NAME
            option_arg = leftover_args.pop(0)
        else:
            group_arg = leftover_args.pop(0)
        if option in ["set", "show"]:
            if not leftover_args:
                raise exceptions.CommandError(
                    "The %(option)s sub-command requires a group and permission name.",
                    fmt_args={"option": option},
                )
            option_arg = leftover_args.pop(0)

        if user_mentions:
            leftover_args += [str(m.id) for m in user_mentions]
        value_arg = " ".join(leftover_args)

        if group_arg not in self.permissions.register.sections and option != "add":
            sects = ", ".join(self.permissions.register.sections)
            raise exceptions.CommandError(
                "The group `%(group)s` is not available.\n"
                "The available groups are:  %(sections)s",
                fmt_args={"group": group_arg, "sections": sects},
            )

        # Make sure the option is set if the sub-command needs it.
        if option in ["help", "set", "show"]:
            p_opt = self.permissions.register.get_config_option(group_arg, option_arg)
            if p_opt is None:
                option_arg = f"[{group_arg}] > {option_arg}"
                raise exceptions.CommandError(
                    "The permission `%(option)s` is not available.",
                    fmt_args={"option": option_arg},
                )
            opt = p_opt

        # Display some commentary about the option and its default.
        if option == "help":
            default = _D(
                "This permission can only be set by editing the permissions file.",
                ssd_,
            )
            # TODO:  perhaps use empty display values here.
            if opt.editable:
                dval = self.permissions.register.to_ini(opt, use_default=True)
                if dval == "":
                    dval = " "
                default = _D(
                    "By default this permission is set to: `%(value)s`",
                    ssd_,
                ) % {"value": dval}
            return Response(
                _D(
                    "**Permission:** `%(option)s`\n%(comment)s\n\n%(default)s",
                    ssd_,
                )
                % {
                    "option": opt.option,
                    "comment": opt.comment,
                    "default": default,
                },
                delete_after=self.config.delete_delay_long,
            )

        if option == "add":
            if group_arg in self.permissions.register.sections:
                raise exceptions.CommandError(
                    "Cannot add group `%(group)s` it already exists.",
                    fmt_args={"group": group_arg},
                )
            async with self.aiolocks["permission_edit"]:
                self.permissions.add_group(group_arg)

            return Response(
                _D(
                    "Successfully added new group:  `%(group)s`\n"
                    "You can now customize the permissions with:  `setperms set %(group)s`\n"
                    "Make sure to save the new group with:  `setperms save %(group)s`",
                    ssd_,
                )
                % {"group": group_arg}
            )

        if option == "remove":
            if group_arg in [DEFAULT_OWNER_GROUP_NAME, DEFAULT_PERMS_GROUP_NAME]:
                raise exceptions.CommandError("Cannot remove built-in group.")

            async with self.aiolocks["permission_edit"]:
                self.permissions.remove_group(group_arg)

            return Response(
                _D(
                    "Successfully removed group:  `%(group)s`\n"
                    "Make sure to save this change with:  `setperms save %(group)s`",
                    ssd_,
                )
                % {"group": group_arg}
            )

        # Save the current config value to the INI file.
        if option == "save":
            if group_arg == DEFAULT_OWNER_GROUP_NAME:
                raise exceptions.CommandError(
                    "The owner group is not editable.",
                )

            async with self.aiolocks["permission_edit"]:
                saved = self.permissions.save_group(group_arg)

            if not saved:
                raise exceptions.CommandError(
                    "Failed to save the group:  `%(group)s`",
                    fmt_args={"group": group_arg},
                )
            return Response(
                _D("Successfully saved the group:  `%(group)s`", ssd_)
                % {"group": group_arg}
            )

        # Display the current permissions group and INI file values.
        if option == "show":
            cur_val, ini_val, empty_display_val = self.permissions.register.get_values(
                opt
            )
            return Response(
                _D(
                    "**Permission:** `%(permission)s`\n"
                    "Current Value:  `%(loaded)s`\n"
                    "INI File Value:  `%(ini)s`",
                    ssd_,
                )
                % {
                    "permission": opt,
                    "loaded": cur_val if cur_val == "" else empty_display_val,
                    "ini": ini_val if ini_val == "" else empty_display_val,
                },
            )

        # update a permission, but don't save it.
        if option == "set":
            if group_arg == DEFAULT_OWNER_GROUP_NAME:
                raise exceptions.CommandError(
                    "The owner group is not editable.",
                )

            if not value_arg:
                raise exceptions.CommandError(
                    "You must provide a section, option, and value for this sub command.",
                )

            log.debug(
                "Doing set on %(option)s with value: %(value)s",
                {"option": opt, "value": value_arg},
            )
            async with self.aiolocks["permission_update"]:
                updated = self.permissions.update_option(opt, value_arg)
            if not updated:
                raise exceptions.CommandError(
                    "Permission `%(option)s` was not updated!",
                    fmt_args={"option": opt},
                )
            return Response(
                _D(
                    "Permission `%(permission)s` was updated for this session.\n"
                    "To save the change use `setperms save %(section)s %(option)s`",
                    ssd_,
                )
                % {
                    "permission": opt,
                    "section": opt.section,
                    "option": opt.option,
                }
            )

        return None


    @owner_only
    @command_helper(
        usage=["{cmd} <NAME>"],
        desc=_Dd(
            "Change the bot's username on discord.\n"
            "Note: The API may limit name changes to twice per hour."
        ),
    )
    async def cmd_setname(
        self, ssd_: Optional[GuildSpecificData], leftover_args: List[str], name: str
    ) -> CommandResponse:
        """
        Update the bot's username on discord.
        """

        name = " ".join([name, *leftover_args])

        try:
            if self.user:
                await self.user.edit(username=name)

        except discord.HTTPException as e:
            raise exceptions.CommandError(
                "Failed to change username. Did you change names too many times?\n"
                "Remember name changes are limited to twice per hour.\n"
            ) from e

        except Exception as e:
            raise exceptions.CommandError(
                "Failed to change username due to error:  \n%(raw_error)s",
                fmt_args={"raw_error": e},
            ) from e

        return Response(
            _D("Set the bot's username to `%(name)s`", ssd_) % {"name": name}
        )


    @command_helper(usage=["{cmd} <NICK>"], desc=_Dd("Change the MusicBot's nickname."))
    async def cmd_setnick(
        self,
        ssd_: Optional[GuildSpecificData],
        guild: discord.Guild,
        channel: MessageableChannel,
        leftover_args: List[str],
        nick: str,
    ) -> CommandResponse:
        """
        Update the bot nickname.
        """

        if not channel.permissions_for(guild.me).change_nickname:
            raise exceptions.CommandError("Unable to change nickname: no permission.")

        nick = " ".join([nick, *leftover_args])

        try:
            await guild.me.edit(nick=nick)
        except Exception as e:
            raise exceptions.CommandError(
                "Failed to set nickname due to error:  \n%(raw_error)s",
                fmt_args={"raw_error": e},
            ) from e

        return Response(
            _D("Set the bot's nickname to `%(nick)s`", ssd_) % {"nick": nick}
        )


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} <PREFIX>\n"
            + _Dd("    Set a per-server command prefix."),
            "{cmd} clear\n"
            + _Dd("    Clear the per-server command prefix."),
        ],
        # fmt: on
        desc=_Dd(
            "Override the default command prefix in the server.\n"
            "The option EnablePrefixPerGuild must be enabled first."
        ),
    )
    async def cmd_setprefix(
        self, ssd_: Optional[GuildSpecificData], prefix: str
    ) -> CommandResponse:
        """
        Override the command prefix for the calling guild.
        """
        if ssd_ and self.config.enable_options_per_guild:
            # TODO: maybe filter odd unicode or bad words...
            # Filter custom guild emoji, bot can only use in-guild emoji.
            emoji_match = re.match(r"^<a?:(.+):(\d+)>$", prefix)
            if emoji_match:
                _e_name, e_id = emoji_match.groups()
                try:
                    emoji = self.get_emoji(int(e_id))
                except ValueError:
                    emoji = None
                if not emoji:
                    raise exceptions.CommandError(
                        "Custom emoji must be from this server to use as a prefix.",
                    )

            if "clear" == prefix:
                ssd_.command_prefix = ""
                await ssd_.save_guild_options_file()
                return Response(_D("Server command prefix is cleared.", ssd_))

            ssd_.command_prefix = prefix
            await ssd_.save_guild_options_file()
            return Response(
                _D("Server command prefix is now:  %(prefix)s", ssd_)
                % {"prefix": prefix},
                delete_after=self.config.delete_delay_long,
            )

        raise exceptions.CommandError(
            "Prefix per server is not enabled!\n"
            "Use the config command to update the prefix instead.",
        )


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} show\n"
            + _Dd("    Show language codes available to use.\n"),

            "{cmd} set [LOCALE]\n"
            + _Dd("    Set the desired language for this server.\n"),

            "{cmd} reset\n"
            + _Dd("    Reset the server language to bot's default language.\n"),
        ],
        # fmt: on
        desc=_Dd("Manage the language used for messages in the calling server."),
    )
    async def cmd_language(
        self,
        ssd_: Optional[GuildSpecificData],
        subcmd: str = "show",
        lang_code: str = "",
    ) -> CommandResponse:
        """
        Allow management of per-server language settings.
        This does not depend on an option, outside of default language.
        """
        if not ssd_:
            raise exceptions.CommandError("This command can only be used in guilds.")

        subcmd = subcmd.lower()
        if subcmd not in ["show", "set", "reset"]:
            raise exceptions.CommandError(
                "Invalid sub-command given. Use the help command for more information."
            )

        langdir = pathlib.Path(DEFAULT_I18N_DIR)
        available_langs = set()
        for f in langdir.glob("*/LC_MESSAGES/*.mo"):
            available_langs.add(f.parent.parent.name)

        if subcmd == "show":
            return Response(
                _D(
                    "**Current Language:** `%(locale)s`\n"
                    "**Available Languages:**\n```\n%(languages)s```",
                    ssd_,
                )
                % {"locale": ssd_.lang_code, "languages": ", ".join(available_langs)}
            )

        if subcmd == "set":
            if lang_code not in available_langs:
                raise exceptions.CommandError(
                    "Cannot set language to `%(locale)s` it is not available.",
                    fmt_args={"locale": ssd_.lang_code},
                )
            ssd_.lang_code = lang_code
            await ssd_.save_guild_options_file()
            return Response(
                _D("Language for this server now set to: `%(locale)s`", ssd_)
                % {"locale": lang_code},
            )

        if subcmd == "reset":
            ssd_.lang_code = ""
            return Response(
                _D(
                    "Language for this server has been reset to: `%(locale)s`",
                    ssd_,
                )
                % {"locale": DEFAULT_I18N_LANG},
            )

        return None


    @owner_only
    @command_helper(
        usage=["{cmd} [URL]"],
        desc=_Dd(
            "Change MusicBot's avatar.\n"
            "Attaching a file and omitting the url parameter also works.\n"
        ),
    )
    async def cmd_setavatar(
        self,
        ssd_: Optional[GuildSpecificData],
        message: discord.Message,
        av_url: str = "",
    ) -> CommandResponse:
        """
        Update the bot avatar with an image URL or attachment.
        """

        url = self.downloader.get_url_or_none(av_url)
        if message.attachments:
            thing = message.attachments[0].url
        elif url:
            thing = url
        else:
            raise exceptions.CommandError("You must provide a URL or attach a file.")

        try:
            timeout = aiohttp.ClientTimeout(total=10)
            if self.user and self.session:
                async with self.session.get(thing, timeout=timeout) as res:
                    await self.user.edit(avatar=await res.read())

        except Exception as e:
            raise exceptions.CommandError(
                "Unable to change avatar due to error:  \n%(raw_error)s",
                fmt_args={"raw_error": e},
            ) from e

        return Response(_D("Changed the bot's avatar.", ssd_))


    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd}\n"
            + _Dd("    Update the cookies.txt file using a cookies.txt attachment."),

            "{cmd} [off | on]\n"
            + _Dd("    Enable or disable cookies.txt file without deleting it."),
        ],
        # fmt: on
        desc=_Dd(
            "Allows management of the cookies feature in yt-dlp.\n"
            "When updating cookies, you must upload a file named cookies.txt\n"
            "If cookies are disabled, uploading will enable the feature.\n"
            "Uploads will delete existing cookies, including disabled cookies file.\n"
            "\n"
            "WARNING:\n"
            "  Copying cookies can risk exposing your personal information or accounts,\n"
            "  and may result in account bans or theft if you are not careful.\n"
            "  It is not recommended due to these risks, and you should not use this\n"
            "  feature if you do not understand how to avoid the risks."
        ),
    )
    async def cmd_setcookies(
        self, ssd_: Optional[GuildSpecificData], message: Optional[discord.Message], opt: str = ""
    ) -> CommandResponse:
        """
        setcookies command allows management of yt-dlp cookies feature.
        """
        opt = opt.lower()
        if opt == "on":
            if self.downloader.cookies_enabled:
                raise exceptions.CommandError("Cookies already enabled.")

            if (
                not self.config.disabled_cookies_path.is_file()
                and not self.config.cookies_path.is_file()
            ):
                raise exceptions.CommandError(
                    "Cookies must be uploaded to be enabled. (Missing cookies file.)"
                )

            # check for cookies file and use it.
            if self.config.cookies_path.is_file():
                await asyncio.to_thread(self.downloader.enable_ytdl_cookies)
            else:
                # or rename the file as needed.
                try:
                    self.config.disabled_cookies_path.rename(self.config.cookies_path)
                    await asyncio.to_thread(self.downloader.enable_ytdl_cookies)
                except OSError as e:
                    raise exceptions.CommandError(
                        "Could not enable cookies due to error:  %(raw_error)s",
                        fmt_args={"raw_error": e},
                    ) from e
            return Response(_D("Cookies have been enabled.", ssd_))

        if opt == "off":
            await asyncio.to_thread(self.downloader.disable_ytdl_cookies)

            if self.config.cookies_path.is_file():
                try:
                    self.config.cookies_path.rename(self.config.disabled_cookies_path)
                except OSError as e:
                    raise exceptions.CommandError(
                        "Could not rename cookies file due to error:  %(raw_error)s\n"
                        "Cookies temporarily disabled and will be re-enabled on next restart.",
                        fmt_args={"raw_error": e},
                    ) from e
            return Response(_D("Cookies have been disabled.", ssd_))

        # check for attached files and inspect them for use.
        if not message or not message.attachments:
            raise exceptions.CommandError(
                "No attached uploads were found, try again while uploading a cookie file."
            )

        # check for a disabled cookies file and remove it.
        if self.config.disabled_cookies_path.is_file():
            try:
                self.config.disabled_cookies_path.unlink()
            except OSError as e:
                log.warning(
                    "Could not remove old, disabled cookies file:  %(raw_error)s",
                    {"raw_error": e},
                )

        # Publish uploads atomically so concurrent workers never read a partial
        # attachment. The temporary file is on the same filesystem.
        upload_path = self.config.cookies_path.with_name(".cookies-upload-" + uuid.uuid4().hex)
        # Save only attachment 1.
        try:
            assert message is not None
            await message.attachments[0].save(upload_path)
            upload_path.replace(self.config.cookies_path)
        except discord.HTTPException as e:
            raise exceptions.CommandError(
                "Error downloading the cookies file from discord:  %(raw_error)s",
                fmt_args={"raw_error": e},
            ) from e
        except OSError as e:
            raise exceptions.CommandError(
                "Could not save cookies to disk:  %(raw_error)s",
                fmt_args={"raw_error": e},
            ) from e

        finally:
            upload_path.unlink(missing_ok=True)

        # Always reload after an upload; params alone do not invalidate yt-dlp's
        # cached cookiejar when cookies were already in use.
        await asyncio.to_thread(self.downloader.enable_ytdl_cookies)

        return Response(_D("Cookies uploaded and enabled.", ssd_))


    @owner_only
    @command_helper(
        desc=_Dd(
            "Generate an invite link that can be used to add this bot to another server."
        ),
        allow_dm=True,
    )
    async def cmd_joinserver(
        self, ssd_: Optional[GuildSpecificData]
    ) -> CommandResponse:
        """
        Generate an oauth invite link for the bot in chat.
        """
        url = await self.generate_invite_link()
        return Response(
            _D("Click here to add me to a discord server:\n%(url)s", ssd_)
            % {"url": url},
        )


    @command_helper(
        # fmt: off
        usage=[
            "{cmd} <NAME | ID>\n"
            + _Dd("   Leave the discord server given by name or server ID."),
        ],
        # fmt: on
        desc=_Dd(
            "Force MusicBot to leave the given Discord server.\n"
            "Names are case-sensitive, so using an ID number is more reliable.\n"
        ),
    )
    async def cmd_leaveserver(
        self, ssd_: Optional[GuildSpecificData], val: str, leftover_args: List[str]
    ) -> CommandResponse:
        """
        Forces the bot to leave a server.
        """
        guild_id = 0
        guild_name = ""
        if leftover_args:
            guild_name = " ".join([val, *leftover_args])

        try:
            guild_id = int(val)
        except ValueError as e:
            if not guild_name:
                raise exceptions.CommandError("You must provide an ID or name.") from e

        if guild_id:
            leave_guild = self.get_guild(guild_id)

        if leave_guild is None:
            # Get guild by name
            leave_guild = discord.utils.get(self.guilds, name=guild_name)

        if leave_guild is None:
            raise exceptions.CommandError(
                "No guild was found with the ID or name `%(input)s`",
                fmt_args={"input": val},
            )

        await leave_guild.leave()

        guild_name = leave_guild.name
        guild_owner = (
            leave_guild.owner.name if leave_guild.owner else _D("Unknown Owner", ssd_)
        )
        guild_id = leave_guild.id
        # TODO: this response doesn't make sense if the command is issued
        # from within the server being left.
        return Response(
            _D(
                "Left the guild: `%(name)s` (Owner: `%(owner)s`, ID: `%(id)s`)",
                ssd_,
            )
            % {"name": guild_name, "owner": guild_owner, "id": guild_id}
        )


    @owner_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} [soft]\n"
            + _Dd("    Attempt to reload without process restart. The default option.\n"),
            "{cmd} full\n"
            + _Dd("    Attempt to restart the entire MusicBot process, reloading everything.\n"),
            "{cmd} uppip\n"
            + _Dd("    Full restart, but attempt to update pip packages before restart.\n"),
            "{cmd} upgit\n"
            + _Dd("    Full restart, but update MusicBot source code with git first.\n"),
            "{cmd} upgrade\n"
            + _Dd("    Attempt to update all dependency and source code before fully restarting.\n"),
        ],
        # fmt: on
        desc=_Dd(
            "Attempts to restart the MusicBot in a number of different ways.\n"
            "With no option supplied, a `soft` restart is implied.\n"
            "It can be used to remotely update a MusicBot installation, but should be used with care.\n"
            "If you have a service manager, we recommend using it instead of this command for restarts.\n"
        ),
    )
    async def cmd_restart(
        self,
        _player: Optional[MusicPlayer],
        guild: discord.Guild,
        channel: MessageableChannel,
        opt: str = "soft",
    ) -> CommandResponse:
        """
        Usage:
            {command_prefix}restart [soft|full|upgrade|upgit|uppip]
        """
        # TODO:  move the update stuff to its own command, including update check.
        opt = opt.strip().lower()
        if opt not in ["soft", "full", "upgrade", "uppip", "upgit"]:
            raise exceptions.CommandError(
                "Invalid option given, use one of:  soft, full, upgrade, uppip, or upgit"
            )

        out_msg = ""
        if opt == "soft":
            out_msg = _D(
                "%(emoji)s Restarting current instance...",
                self.server_data[guild.id],
            ) % {"emoji": EMOJI_RESTART_SOFT}
        elif opt == "full":
            out_msg = _D(
                "%(emoji)s Restarting bot process...",
                self.server_data[guild.id],
            ) % {"emoji": EMOJI_RESTART_FULL}
        elif opt == "uppip":
            out_msg = _D(
                "%(emoji)s Will try to upgrade required pip packages and restart the bot...",
                self.server_data[guild.id],
            ) % {"emoji": EMOJI_UPDATE_PIP}
        elif opt == "upgit":
            out_msg = _D(
                "%(emoji)s Will try to update bot code with git and restart the bot...",
                self.server_data[guild.id],
            ) % {"emoji": EMOJI_UPDATE_GIT}
        elif opt == "upgrade":
            out_msg = _D(
                "%(emoji)s Will try to upgrade everything and restart the bot...",
                self.server_data[guild.id],
            ) % {"emoji": EMOJI_UPDATE_ALL}

        await self.safe_send_message(channel, Response(out_msg))

        if _player and _player.is_paused:
            _player.resume()

        await self.disconnect_all_voice_clients()
        if opt == "soft":
            raise exceptions.RestartSignal(code=exceptions.RestartCode.RESTART_SOFT)

        if opt == "full":
            raise exceptions.RestartSignal(code=exceptions.RestartCode.RESTART_FULL)

        if opt == "upgrade":
            raise exceptions.RestartSignal(
                code=exceptions.RestartCode.RESTART_UPGRADE_ALL
            )

        if opt == "uppip":
            raise exceptions.RestartSignal(
                code=exceptions.RestartCode.RESTART_UPGRADE_PIP
            )

        if opt == "upgit":
            raise exceptions.RestartSignal(
                code=exceptions.RestartCode.RESTART_UPGRADE_GIT
            )

        return None


    @owner_only
    @command_helper(
        desc=_Dd("Disconnect from all voice channels and close the MusicBot process.")
    )
    async def cmd_shutdown(
        self, guild: discord.Guild, channel: MessageableChannel
    ) -> CommandResponse:
        """
        Disconnects from voice channels and raises the TerminateSignal
        which is hopefully respected by all the loopy async processes
        and then results in MusicBot cleanly shutting down.
        """
        await self.safe_send_message(
            channel,
            Response("\N{WAVING HAND SIGN}", force_text=True),
        )

        player = self.get_player_in(guild)
        if player and player.is_paused:
            player.resume()

        await self.disconnect_all_voice_clients()
        raise exceptions.TerminateSignal()


    @owner_only
    @command_helper(
        desc=_Dd(
            "Display the current bot version and check for updates to MusicBot or dependencies.\n"
        ),
    )
    async def cmd_checkupdates(
        self, ssd_: Optional[GuildSpecificData], channel: MessageableChannel
    ) -> CommandResponse:
        """
        Usage:
            {command_prefix}checkupdates

        Display the current bot version and check for updates to MusicBot or dependencies.
        The option `GitUpdatesBranch` must be set to check for updates to MusicBot.
        """
        git_status = ""
        pip_status = ""
        updates = False

        await channel.typing()

        # attempt fetching git info.
        try:
            git_bin = shutil.which("git")
            if not git_bin:
                git_status = "Could not locate git executable."
                raise exceptions.CommandError("Could not locate git executable.")

            git_cmd_branch = [git_bin, "rev-parse", "--abbrev-ref", "HEAD"]
            git_cmd_check = [git_bin, "fetch", "--dry-run"]

            # extract current git branch name.
            cmd_branch = await asyncio.create_subprocess_exec(
                *git_cmd_branch,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            branch_stdout, _stderr = await cmd_branch.communicate()
            branch_name = branch_stdout.decode("utf8").strip()

            # check if fetch would update.
            cmd_check = await asyncio.create_subprocess_exec(
                *git_cmd_check,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            check_stdout, check_stderr = await cmd_check.communicate()
            check_stdout += check_stderr
            lines = check_stdout.decode("utf8").split("\n")

            # inspect dry run for our branch name to see if there are updates.
            commit_to = ""
            for line in lines:
                parts = line.split()
                if branch_name in parts:
                    commits = line.strip().split(" ", maxsplit=1)[0]
                    _commit_at, commit_to = commits.split("..")
                    break

            if not commit_to:
                git_status = _D("No updates in branch `%(branch)s` remote.", ssd_) % {
                    "branch": branch_name
                }
            else:
                git_status = _D(
                    "New commits are available in `%(branch)s` branch remote.",
                    ssd_,
                ) % {"branch": branch_name}
                updates = True
        except (OSError, ValueError, ConnectionError, RuntimeError):
            log.exception("Failed while checking for updates via git command.")
            git_status = _D("Error while checking, see logs for details.", ssd_)

        # attempt to fetch pip info.
        try:
            pip_cmd_check = [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-U",
                "-r",
                "./requirements.txt",
                "--quiet",
                "--dry-run",
                "--report",
                "-",
            ]
            pip_cmd = await asyncio.create_subprocess_exec(
                *pip_cmd_check,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            pip_stdout, _stderr = await pip_cmd.communicate()
            pip_json = json.loads(pip_stdout)
            pip_packages = ""
            for pkg in pip_json.get("install", []):
                meta = pkg.get("metadata", {})
                if not meta:
                    log.debug("Package missing meta in pip report.")
                    continue
                name = meta.get("name", "")
                ver = meta.get("version", "")
                if name and ver:
                    pip_packages += _D(
                        "Update for `%(name)s` to version: `%(version)s`\n", ssd_
                    ) % {"name": name, "version": ver}
            if pip_packages:
                pip_status = pip_packages
                updates = True
            else:
                pip_status = _D("No updates for dependencies found.", ssd_)
        except (OSError, ValueError, ConnectionError):
            log.exception("Failed to get pip update status due to some error.")
            pip_status = _D("Error while checking, see logs for details.", ssd_)

        if updates:
            header = _D("There are updates for MusicBot available for download.", ssd_)
        else:
            header = _D("MusicBot is totally up-to-date!", ssd_)

        return Response(
            _D(
                "%(status)s\n\n"
                "**Source Code Updates:**\n%(git_status)s\n\n"
                "**Dependency Updates:**\n%(pip_status)s",
                ssd_,
            )
            % {
                "status": header,
                "git_status": git_status,
                "pip_status": pip_status,
            },
            delete_after=self.config.delete_delay_long,
        )

