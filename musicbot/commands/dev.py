"""Developer-only debugging and generator commands."""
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

try:
    import objgraph  # type: ignore[import-untyped]
except ImportError:
    objgraph = None

log = logging.getLogger(__name__)


class DevCommandsMixin:
    @dev_only
    @command_helper(
        usage=["{cmd} [dry]"],
        desc=_Dd("Command used to automate testing of commands."),
    )
    async def cmd_testready(
        self, message: discord.Message, opt: str = ""
    ) -> CommandResponse:
        """Command used to signal command testing."""
        cmd_list = await self.gen_cmd_list(message, list_all_cmds=True)

        from ..testrig import run_cmd_tests

        dry = False
        if opt.lower() == "dry":
            dry = True

        await run_cmd_tests(self, message, cmd_list, dry)

        return Response(
            f"Tested commands:\n```\n{', '.join(cmd_list)}```", force_text=True
        )


    @dev_only
    @command_helper(
        desc=_Dd(
            "This command issues a log at level CRITICAL, but does nothing else.\n"
            "Can be used to manually pinpoint events in the MusicBot log file.\n"
        ),
    )
    async def cmd_breakpoint(self, guild: discord.Guild) -> CommandResponse:
        """
        Do nothing but print a critical level error to the log.
        """
        uid = str(uuid.uuid4())
        ssd = self.server_data[guild.id]
        log.critical("Activating debug breakpoint ID: %(uuid)s", {"uuid": uid})
        return Response(_D("Logged breakpoint with ID:  %(uuid)s", ssd) % {"uuid": uid})


    @dev_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd}\n"
            + _Dd("    View most common types reported by objgraph.\n"),

            "{cmd} growth\n"
            + _Dd("    View limited objgraph.show_growth() output.\n"),

            "{cmd} leaks\n"
            + _Dd("    View most common types of leaking objects.\n"),

            "{cmd} leakstats\n"
            + _Dd("    View typestats of leaking objects.\n"),

            "{cmd} [objgraph.function(...)]\n"
            + _Dd("    Evaluate the given function and arguments on objgraph.\n"),
        ],
        # fmt: on
        desc=_Dd(
            "Interact with objgraph, if it is installed, to gain insight into memory usage.\n"
            "You can pass an arbitrary method with arguments (but no spaces!) that is a member of objgraph.\n"
            "Since this method evaluates arbitrary code, it is considered dangerous like the debug command.\n"
        )
    )
    async def cmd_objgraph(
        self,
        message: discord.Message,  # pylint: disable=unused-argument
        channel: MessageableChannel,
        func: str = "most_common_types()",
    ) -> CommandResponse:
        """
        Interact with objgraph to make it spill the beans.
        """
        if not objgraph:
            raise exceptions.CommandError(
                "Could not import `objgraph`, is it installed?"
            )

        await channel.typing()

        data: Any = None
        if func == "growth":
            f = StringIO()
            objgraph.show_growth(limit=10, file=f)
            f.seek(0)
            data = f.read()
            f.close()

        elif func == "leaks":
            f = StringIO()
            objgraph.show_most_common_types(
                objects=objgraph.get_leaking_objects(), file=f
            )
            f.seek(0)
            data = f.read()
            f.close()

        elif func == "leakstats":
            data = objgraph.typestats(objects=objgraph.get_leaking_objects())

        else:
            data = eval("objgraph." + func)  # pylint: disable=eval-used

        return Response(data, codeblock="py")


    @dev_only
    @command_helper(
        # fmt: off
        usage=[
            "{cmd} [PYCODE]\n",
        ],
        # fmt: on
        desc=_Dd(
            "This command will execute arbitrary python code in the command scope.\n"
            "First eval() is attempted, if exceptions are thrown exec() is tried next.\n"
            "If eval is successful, it's return value is displayed.\n"
            "If exec is successful, a value can be set to local variable `result` and that value will be returned.\n"
            "\n"
            "Multi-line code can be executed if wrapped in code-block.\n"
            "Otherwise only a single line may be executed.\n"
            "\n"
            "This command may be removed in a future version, and is used by developers to debug MusicBot behaviour.\n"
            "The danger of this command cannot be understated. Do not use it or give access to it if you do not understand the risks!\n"
        ),
    )
    async def cmd_debug(
        self,
        _player: Optional[MusicPlayer],
        message: discord.Message,  # pylint: disable=unused-argument
        channel: GuildMessageableChannels,  # pylint: disable=unused-argument
        guild: discord.Guild,  # pylint: disable=unused-argument
        author: discord.Member,  # pylint: disable=unused-argument
        permissions: PermissionGroup,  # pylint: disable=unused-argument
        *,
        data: str,
    ) -> CommandResponse:
        """
        Command for debugging MusicBot in real-time.
        It is dangerous and should maybe be removed in later versions...
        """
        codeblock = "```py\n{}\n```"
        result = None

        if data.startswith("```") and data.endswith("```"):
            code = "\n".join(data.lstrip("`").rstrip("`\n").split("\n")[1:])
        else:
            code = data.strip("` \n")

        try:
            run_type = "eval"
            result = eval(code)  # pylint: disable=eval-used
            log.debug("Debug code ran with eval().")
        except Exception:  # pylint: disable=broad-exception-caught
            try:
                run_type = "exec"
                # exec needs a fake locals so we can get `result` from it.
                lscope: Dict[str, Any] = {}
                # exec also needs locals() to be in globals() for access to work.
                gscope = globals().copy()
                gscope.update(locals().copy())
                exec(code, gscope, lscope)  # pylint: disable=exec-used
                log.debug("Debug code ran with exec().")
                result = lscope.get("result", result)
            except Exception as e:
                log.exception("Debug code failed to execute.")
                raise exceptions.CommandError(
                    "Failed to execute debug code:\n%(py_code)s\n"
                    "Exception: ```\n%(ex_name)s:\n%(ex_text)s```",
                    fmt_args={
                        "py_code": codeblock.format(code),
                        "ex_name": type(e).__name__,
                        "ex_text": e,
                    },
                ) from e

        if asyncio.iscoroutine(result):
            result = await result

        return Response(f"**{run_type}() Result:**\n{codeblock.format(result)}")


    @dev_only
    @command_helper(
        usage=["{cmd} < opts | perms | help >"],
        desc=_Dd(
            "Create 'markdown' for options, permissions, or commands from the code.\n"
            "The output is used to update GitHub Pages and is thus unsuitable for normal reference use."
        ),
    )
    async def cmd_makemarkdown(
        self,
        author: discord.Member,
        cfg: str = "opts",
    ) -> CommandResponse:
        """
        Command to generate markdown from various documentation in the code.
        The output is intended to update github pages and is thus unsuitable for normal use.
        """
        valid_opts = ["opts", "perms", "help"]
        if cfg not in valid_opts:
            opts = " ".join([f"`{o}`" for o in valid_opts])
            raise exceptions.CommandError(
                "Sub-command must be one of: %(options)s",
                fmt_args={"options": opts},
            )

        filename = "unknown.md"
        msg_str = ""
        if cfg == "opts":
            filename = "config_options.md"
            msg_str = "Config options described in Markdown:\n"
            config_md = self.config.register.export_markdown()

        if cfg == "perms":
            filename = "config_permissions.md"
            msg_str = "Permissions described in Markdown:\n"
            config_md = self.permissions.register.export_markdown()

        if cfg == "help":
            filename = "commands_help.md"
            msg_str = "All the commands and their usage attached."
            config_md = "### General Commands  \n\n"
            admin_commands = []
            dev_commands = []
            for att in dir(self):
                if att.startswith("cmd_"):
                    cmd = getattr(self, att, None)
                    doc = await self.gen_cmd_help(
                        att.replace("cmd_", ""), None, for_md=True
                    )
                    command_name = att.replace("cmd_", "").lower()
                    cmd_a = hasattr(cmd, "admin_only")
                    cmd_d = hasattr(cmd, "dev_cmd")
                    command_text = f"<details>\n  <summary>{command_name}</summary>\n{doc}\n</details>\n\n"
                    if cmd_a:
                        admin_commands.append(command_text)
                        continue
                    if cmd_d:
                        dev_commands.append(command_text)
                        continue
                    config_md += command_text
            config_md += f"### Owner Commands  \n\n{''.join(admin_commands)}"
            config_md += f"### Dev Commands  \n\n{''.join(dev_commands)}"

        with BytesIO() as fcontent:
            fcontent.write(config_md.encode("utf8"))
            fcontent.seek(0)
            datafile = discord.File(fcontent, filename=filename)

            return Response(msg_str, send_to=author, files=[datafile], force_text=True)


    @dev_only
    @command_helper(desc=_Dd("Makes default INI files."))
    async def cmd_makeini(
        self,
        ssd_: Optional[GuildSpecificData],
        cfg: str = "opts",
    ) -> CommandResponse:
        """Generates an example ini file, used for comparing example_options.ini to documentation in code."""
        valid_opts = ["opts", "perms"]
        if cfg not in valid_opts:
            opts = " ".join([f"`{o}`" for o in valid_opts])
            raise exceptions.CommandError(
                "Sub-command must be one of: %(options)s",
                fmt_args={"options": opts},
            )

        if cfg == "opts":
            self.config.register.write_default_ini(write_path(EXAMPLE_OPTIONS_FILE))

        if cfg == "perms":
            self.permissions.register.write_default_ini(write_path(EXAMPLE_PERMS_FILE))

        return Response(_D("Saved the requested INI file to disk. Go check it", ssd_))

