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
import signal
import socket
import ssl
import sys
import time
import traceback
import uuid
from collections import defaultdict
from io import BytesIO, StringIO
from typing import TYPE_CHECKING, Any, DefaultDict, Dict, List, Optional, Set, Union

import aiohttp
import certifi
import discord
from discord.ext import commands
import yt_dlp as youtube_dl  # type: ignore[import-untyped]

from . import downloader, exceptions, write_path
from .aliases import Aliases, AliasesDefault
from .autoplaylist import AutoPlaylistManager
from .config import Config, ConfigDefaults
from .constants import (
    DATA_FILE_SERVERS,
    DATA_GUILD_FILE_CUR_SONG,
    DATA_GUILD_FILE_QUEUE,
    DEFAULT_BOT_ICON,
    DEFAULT_BOT_NAME,
    DEFAULT_FOOTER_TEXT,
    DEFAULT_I18N_DIR,
    DEFAULT_I18N_LANG,
    DEFAULT_OWNER_GROUP_NAME,
    DEFAULT_PERMS_GROUP_NAME,
    DEFAULT_PING_HTTP_URI,
    DEFAULT_PING_SLEEP,
    DEFAULT_PING_TARGET,
    DEFAULT_PING_TIMEOUT,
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
    FALLBACK_PING_SLEEP,
    FALLBACK_PING_TIMEOUT,
    MUSICBOT_USER_AGENT_AIOHTTP,
    MUSICBOT_VOICE_MAX_KBITRATE,
)
from .constants import VERSION as BOTVERSION
from .constants import (
    VOICE_CLIENT_MAX_RETRY_CONNECT,
    VOICE_CLIENT_RECONNECT_TIMEOUT,
)
from .constructs import ErrorResponse, GuildSpecificData, MusicBotResponse, Response
from .entry import LocalFilePlaylistEntry, StreamPlaylistEntry, URLPlaylistEntry
from .filecache import AudioFileCache
from .i18n import _D, _L, _Dd
from .logs import muffle_discord_console_log, mute_discord_console_log
from .opus_loader import load_opus_lib
from .permissions import PermissionGroup, Permissions, PermissionsDefaults
from .player import MusicPlayer
from .voice_recovery import (voice_recovery_policy, preserve_voice_queue,
                             start_voice_recovery, wait_for_voice_client_reconnect)
from .playlist import Playlist
from .spotify import Spotify
from .dashboard.core.activity import begin_text, finish as finish_activity
from .utils import (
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


def build_play_response(ssd_, *, number, track, position, playlist=False):
    """Shared native enqueue formatting, without queue or command side effects."""
    template = (
        "Enqueued **%(number)s** songs to be played.\n"
        "Position in queue: %(position)s"
        if playlist else
        "Enqueued `%(track)s` to be played.\n"
        "Position in queue: %(position)s"
    )
    response = Response(_D(template, ssd_) % {
        "number": number, "track": track, "position": position,
    })
    # Observational metadata for one dashboard batch summary. Discord ignores it.
    response.queue_position_text = position
    return response


# optional imports
try:
    import objgraph
except ImportError:
    objgraph = None  # type: ignore[assignment]


if TYPE_CHECKING:
    from collections.abc import Coroutine
    from contextvars import Context as CtxVars

    AsyncTask = asyncio.Task[Any]
else:
    AsyncTask = asyncio.Task

# Type aliases
ExitSignals = Union[None, exceptions.RestartSignal, exceptions.TerminateSignal]
# Channels that MusicBot Can message.
MessageableChannel = Union[
    discord.VoiceChannel,
    discord.StageChannel,
    discord.TextChannel,
    discord.Thread,
    discord.DMChannel,
    discord.GroupChannel,
    discord.PartialMessageable,
]
GuildMessageableChannels = Union[
    discord.TextChannel,
    discord.Thread,
    discord.VoiceChannel,
    discord.StageChannel,
]
# Voice Channels that MusicBot Can connect to.
VoiceableChannel = Union[
    discord.VoiceChannel,
    discord.StageChannel,
]
MessageAuthor = Union[
    discord.User,
    discord.Member,
]
UserMentions = List[Union[discord.Member, discord.User]]
EntryTypes = Union[URLPlaylistEntry, StreamPlaylistEntry, LocalFilePlaylistEntry]
CommandResponse = Union[None, MusicBotResponse, Response, ErrorResponse]

log = logging.getLogger(__name__)

# Set up discord permissions needed by the bot. Used in auth/invite links.
# We could use the bitmask to save lines, but this documents which perms are needed.
# Bitmask:  4365610048
discord_bot_perms = discord.Permissions()
discord_bot_perms.change_nickname = True
discord_bot_perms.view_channel = True
discord_bot_perms.send_messages = True
discord_bot_perms.manage_messages = True
discord_bot_perms.embed_links = True
discord_bot_perms.attach_files = True
discord_bot_perms.read_message_history = True
discord_bot_perms.use_external_emojis = True
discord_bot_perms.add_reactions = True
discord_bot_perms.connect = True
discord_bot_perms.speak = True
discord_bot_perms.request_to_speak = True


# TODO:  add support for local file playback via indexed data.
#  --  Using tinytag to extract meta data from files and index it.


from .services import PLAYBACK_SERVICE, QUEUE_SERVICE, VOICE_SERVICE
from .commands import (
    AdminCommandsMixin,
    DevCommandsMixin,
    InfoCommandsMixin,
    PlaybackCommandsMixin,
    QueueCommandsMixin,
    VoiceCommandsMixin,
)


class MusicBot(
    PlaybackCommandsMixin,
    QueueCommandsMixin,
    VoiceCommandsMixin,
    AdminCommandsMixin,
    InfoCommandsMixin,
    DevCommandsMixin,
    commands.Bot,
):
    def __init__(
        self,
        config_file: Optional[pathlib.Path] = None,
        perms_file: Optional[pathlib.Path] = None,
        aliases_file: Optional[pathlib.Path] = None,
        use_certifi: bool = False,
    ) -> None:
        log.info("Initializing MusicBot %s", BOTVERSION)
        self.playback_service = PLAYBACK_SERVICE
        self.queue_service = QUEUE_SERVICE
        self.voice_service = VOICE_SERVICE
        load_opus_lib()

        if config_file is None:
            self._config_file = ConfigDefaults.options_file
        else:
            self._config_file = config_file

        if perms_file is None:
            self._perms_file = PermissionsDefaults.perms_file
        else:
            self._perms_file = perms_file

        if aliases_file is None:
            aliases_file = AliasesDefault.aliases_file

        self.use_certifi: bool = use_certifi
        self.exit_signal: ExitSignals = None
        self._init_time: float = time.time()
        self._os_signal: Optional[signal.Signals] = None
        self._ping_peer_addr: str = ""
        self._ping_use_http: bool = False
        self.network_outage: bool = False
        self.on_ready_count: int = 0
        self.init_ok: bool = False
        self.logout_called: bool = False
        self.cached_app_info: Optional[discord.AppInfo] = None
        self.last_status: Optional[discord.BaseActivity] = None
        # Optional dashboard, initialized only after Discord/OwnerID is ready.
        self._web_dashboard = None
        self.players: Dict[int, MusicPlayer] = {}
        self.task_pool: Set[AsyncTask] = set()

        try:
            self.config = Config(self._config_file)
        except exceptions.RetryConfigException:
            self.config = Config(self._config_file)

        self.permissions = Permissions(self._perms_file)
        # Set the owner ID in case it wasn't auto...
        self.permissions.set_owner_id(self.config.owner_id)

        if self.config.usealias:
            # get a list of natural command names.
            nat_cmds = [
                x.replace("cmd_", "") for x in dir(self) if x.startswith("cmd_")
            ]
            # load the aliases file.
            self.aliases = Aliases(aliases_file, nat_cmds)

        self.playlist_mgr = AutoPlaylistManager(self)

        self.aiolocks: DefaultDict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.filecache = AudioFileCache(self)
        self.downloader = downloader.Downloader(self)

        # Factory function for server specific data objects.
        def server_factory() -> GuildSpecificData:
            return GuildSpecificData(self)

        # defaultdict lets us on-demand create GuildSpecificData.
        self.server_data: DefaultDict[int, GuildSpecificData] = defaultdict(
            server_factory
        )

        self.spotify: Optional[Spotify] = None
        self.session: Optional[aiohttp.ClientSession] = None

        intents = discord.Intents.all()
        intents.typing = False
        intents.presences = False
        super().__init__(command_prefix="\x00", intents=intents)

    def create_task(
        self,
        coro: "Coroutine[Any, Any, Any]",
        *,
        name: Optional[str] = None,
        ctx: Optional["CtxVars"] = None,
    ) -> None:
        """
        Same as asyncio.create_task() but manages the task reference.
        This prevents garbage collection of tasks until they are finished.
        """
        if not self.loop:
            log.error("Loop is closed, cannot create task for: %r", coro)
            return

        # context was not added until python 3.11
        if sys.version_info >= (3, 11):
            t = self.loop.create_task(coro, name=name, context=ctx)
        else:  # assume 3.9+
            t = self.loop.create_task(coro, name=name)
        self.task_pool.add(t)

        def discard_task(task: AsyncTask) -> None:
            """Clean up the spawned task and handle its exceptions."""
            ex = task.exception()
            if ex:
                if log.getEffectiveLevel() <= logging.DEBUG:
                    log.exception(
                        "Unhandled exception for task:  %r", task, exc_info=ex
                    )
                else:
                    log.error(
                        "Unhandled exception for task:  %(task)r  --  %(raw_error)s",
                        {"task": task, "raw_error": str(ex)},
                    )

            self.task_pool.discard(task)

        t.add_done_callback(discard_task)

    async def setup_hook(self) -> None:
        """async init phase that is called by d.py before login."""
        if self.config.enable_queue_history_global:
            await self.playlist_mgr.global_history.load()

        # TODO: testing is needed to see if this would be required.
        # See also:  https://github.com/aio-libs/aiohttp/discussions/6044
        # aiohttp version must be at least 3.8.0 for the following to potentially work.
        # Python 3.11+ might also be a requirement if CPython does not support start_tls.
        # setattr(asyncio.sslproto._SSLProtocolTransport, "_start_tls_compatible", True)

        self.http.user_agent = MUSICBOT_USER_AGENT_AIOHTTP
        if self.use_certifi:
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            tcp_connector = aiohttp.TCPConnector(ssl_context=ssl_ctx)

            # Patches discord.py HTTPClient.
            self.http.connector = tcp_connector

            self.session = aiohttp.ClientSession(
                headers={"User-Agent": self.http.user_agent},
                connector=tcp_connector,
            )
        else:
            self.session = aiohttp.ClientSession(
                headers={"User-Agent": self.http.user_agent}
            )

        if self.config.spotify_enabled:
            try:
                self.spotify = Spotify(
                    self.config.spotify_clientid,
                    self.config.spotify_clientsecret,
                    aiosession=self.session,
                    loop=self.loop,
                )
                if not await self.spotify.has_token():
                    log.warning("Spotify did not provide us with a token. Disabling.")
                    self.config.spotify_enabled = False
                else:
                    log.info(
                        "Authenticated with Spotify successfully using client ID and secret."
                    )
            except exceptions.SpotifyError as e:
                log.warning(
                    "Could not start Spotify client. Is your client ID and secret correct? Details: %s. Continuing anyway in 5 seconds...",
                    e.message % e.fmt_args,
                )
                self.config.spotify_enabled = False
                await asyncio.sleep(5)  # make sure they see the problem
        else:
            log.warning(
                "Your config does not have Spotify app credentials. Spotify support will not be available."
            )
            self.config.spotify_enabled = False

        log.info("Initialized, now connecting to discord.")
        # this creates an output similar to a progress indicator.
        muffle_discord_console_log()
        self.create_task(self._test_network(), name="MB_PingTest")

        # --- Slash commands (cog only, sync happens in _on_ready_once) ---
        log.debug("Loading slash commands cog.")
        from .slash_commands import SlashCommands
        await self.add_cog(SlashCommands(self))
        log.debug("Slash commands cog added.")

    async def _test_network(self) -> None:
        """
        A self looping method that tests network connectivity.
        This will call to the systems ping command and use its return status.
        """
        if not self.config.enable_network_checker:
            log.debug("Network ping test is disabled via config.")
            return

        if self.logout_called:
            log.noise("Network ping test is closing down.")  # type: ignore[attr-defined]
            return

        # Resolve the given target to speed up pings.
        ping_target = self._ping_peer_addr
        if not self._ping_peer_addr:
            try:
                ai = socket.getaddrinfo(DEFAULT_PING_TARGET, 80)
                self._ping_peer_addr = str(ai[0][4][0])
                ping_target = self._ping_peer_addr
            except OSError:
                log.warning("Could not resolve ping target.")
                ping_target = DEFAULT_PING_TARGET

        # Make a ping test using sys ping command or http request.
        if self._ping_use_http:
            ping_status = await self._test_network_via_http(ping_target)
        else:
            ping_status = await self._test_network_via_ping(ping_target)
            if self._ping_use_http:
                ping_status = await self._test_network_via_http(ping_target)

        # Ping success, network up.
        if ping_status == 0:
            if self.network_outage:
                self.on_network_up()
            self.network_outage = False

        # Ping failed, network down.
        else:
            if not self.network_outage:
                self.on_network_down()
            self.network_outage = True

        # Sleep before next ping.
        try:
            if not self._ping_use_http:
                await asyncio.sleep(DEFAULT_PING_SLEEP)
            else:
                await asyncio.sleep(FALLBACK_PING_SLEEP)
        except asyncio.exceptions.CancelledError:
            log.noise("Network ping test cancelled.")  # type: ignore[attr-defined]
            return

        # set up the next ping task if possible.
        if not self.logout_called:
            self.create_task(self._test_network(), name="MB_PingTest")

    async def _test_network_via_http(self, ping_target: str) -> int:
        """
        This method is used as a fall-back if system ping commands are not available.
        It will make use of current aiohttp session to make a HEAD request for the
        given `ping_target` and a file defined by DEFAULT_PING_HTTP_URI.
        """
        if not self.session:
            log.warning("Network testing via HTTP does not have a session to borrow.")
            # As we cannot test it, assume network is up.
            return 0

        try:
            ping_host = f"http://{ping_target}{DEFAULT_PING_HTTP_URI}"
            async with self.session.head(
                ping_host,
                timeout=FALLBACK_PING_TIMEOUT,  # type: ignore[arg-type,unused-ignore]
            ):
                return 0
        except (aiohttp.ClientError, asyncio.exceptions.TimeoutError, OSError):
            return 1

    async def _test_network_via_ping(self, ping_target: str) -> int:
        """
        This method constructs a ping command to use as a system call.
        If ping cannot be found or is not permitted, the fall-back flag
        will be set by this function, and subsequent ping tests will use
        HTTP ping testing method instead.
        """
        # Make a ping call based on OS.
        if not hasattr(self, "_mb_ping_exe_path"):
            ping_path = shutil.which("ping")
            if not ping_path:
                log.warning("Could not locate `ping` executable in your environment.")
                ping_path = "ping"
            setattr(self, "_mb_ping_exe_path", ping_path)
        else:
            ping_path = getattr(self, "_mb_ping_exe_path", "ping")

        ping_cmd: List[str] = []
        if os.name == "nt":
            # Windows ping -w uses milliseconds.
            t = 1000 * DEFAULT_PING_TIMEOUT
            ping_cmd = [ping_path, "-n", "1", "-w", str(t), ping_target]
        else:
            t = DEFAULT_PING_TIMEOUT
            ping_cmd = [ping_path, "-c", "1", "-w", str(t), ping_target]

        # execute the ping command.
        try:
            p = await asyncio.create_subprocess_exec(
                ping_cmd[0],
                *ping_cmd[1:],
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            ping_status = await p.wait()
        except FileNotFoundError:
            log.error(
                "MusicBot could not locate a `ping` command path.  Will attempt to use HTTP ping instead."
                "\nMusicBot tried the following command:   %s"
                "\nYou should enable ping in your system or container environment for best results."
                "\nAlternatively disable network checking via config.",
                " ".join(ping_cmd),
            )
            self._ping_use_http = True
            return 1
        except PermissionError:
            log.error(
                "MusicBot was denied permission to execute the `ping` command.  Will attempt to use HTTP ping instead."
                "\nMusicBot tried the following command:   %s"
                "\nYou should enable ping in your system or container environment for best results."
                "\nAlternatively disable network checking via config.",
                " ".join(ping_cmd),
            )
            self._ping_use_http = True
            return 1
        except OSError:
            log.error(
                "Your environment may not allow the `ping` system command.  Will attempt to use HTTP ping instead."
                "\nMusicBot tried the following command:   %s"
                "\nYou should enable ping in your system or container environment for best results."
                "\nAlternatively disable network checking via config.",
                " ".join(ping_cmd),
                exc_info=self.config.debug_mode,
            )
            self._ping_use_http = True
            return 1
        return ping_status

    def on_network_up(self) -> None:
        """
        Event called by MusicBot when it detects network returned from outage.
        """
        log.info("MusicBot detected network is available again.")
        for gid, player in self.players.items():
            if player.is_paused and not player.paused_auto:
                if not player.voice_client.is_connected():
                    log.warning(
                        "VoiceClient is not connected, waiting to resume MusicPlayer..."
                    )
                    continue
                log.info(
                    "Resuming playback of player:  (%(guild_id)s) %(player)r",
                    {"guild_id": gid, "player": player},
                )
                player.guild_or_net_unavailable = False
                player.resume()
            player.guild_or_net_unavailable = False

    def on_network_down(self) -> None:
        """
        Event called by MusicBot when it detects network outage.
        """
        log.info("MusicBot detected a network outage.")
        for gid, player in self.players.items():
            if player.is_playing:
                log.info(
                    "Pausing MusicPlayer due to network availability:  (%(guild_id)s) %(player)r",
                    {"guild_id": gid, "player": player},
                )
                player.pause()
            player.guild_or_net_unavailable = True

    def _get_owner_member(
        self, *, server: Optional[discord.Guild] = None, voice: bool = False
    ) -> Optional[discord.Member]:
        """
        Get the discord Member object that has a user ID which matches
        the configured OwnerID.

        :param: server:  The discord Guild in which to expect the member.
        :param: voice:  Require the owner to be in a voice channel.
        """
        owner = discord.utils.find(
            lambda m: m.id == self.config.owner_id and (m.voice if voice else True),
            server.members if server else self.get_all_members(),
        )
        log.noise(  # type: ignore[attr-defined]
            "Looking for owner in guild: %(guild)s (required voice: %(required)s) and got:  %(owner)s",
            {"guild": server, "required": voice, "owner": owner},
        )
        return owner

    async def _auto_join_channels(
        self,
        from_resume: bool = False,
    ) -> None:
        """
        Attempt to join voice channels that have been configured in options.
        Also checks for existing voice sessions and attempts to resume them.
        If self.on_ready_count is 0, it will also run owner auto-summon logic.
        """
        log.info("Checking for channels to auto-join or resume...")
        channel_map: Dict[discord.Guild, VoiceableChannel] = {}

        # Check guilds for a resumable channel, conditionally override with owner summon.
        resuming = False
        for guild in self.guilds:
            auto_join_ch = self.server_data[guild.id].auto_join_channel
            if auto_join_ch:
                channel_map[guild] = auto_join_ch

            if guild.unavailable:
                log.warning(
                    "Guild not available, cannot auto join:  %(id)s/%(name)s",
                    {"id": guild.id, "name": guild.name},
                )
                continue

            # Check for a resumable channel.
            if guild.me.voice and guild.me.voice.channel:
                log.info(
                    "Found resumable voice channel:  %(channel)s  in guild:  %(guild)s",
                    {
                        "channel": guild.me.voice.channel.name,
                        "guild": guild.name,
                    },
                )

                # override an existing auto-join if bot was previously in a different channel.
                if (
                    guild in channel_map
                    and guild.me.voice.channel != channel_map[guild]
                ):
                    log.info(
                        "Will try resuming voice session instead of Auto-Joining channel:  %s",
                        channel_map[guild].name,
                    )
                channel_map[guild] = guild.me.voice.channel
                resuming = True

            # Check for follow-user mode on resume.
            follow_user = self.server_data[guild.id].follow_user
            if from_resume and follow_user:
                if follow_user.voice and follow_user.voice.channel:
                    channel_map[guild] = follow_user.voice.channel

            # Check if we should auto-summon to the owner, but only on startup.
            if self.config.auto_summon and not from_resume:
                owner = self._get_owner_member(server=guild, voice=True)
                if owner and owner.voice and owner.voice.channel:
                    log.info(
                        "Found owner in voice channel:  %s", owner.voice.channel.name
                    )
                    if guild in channel_map:
                        if resuming:
                            log.info(
                                "Ignoring resumable channel, AutoSummon to owner in channel:  %s",
                                owner.voice.channel.name,
                            )
                        else:
                            log.info(
                                "Ignoring Auto-Join channel, AutoSummon to owner in channel:  %s",
                                owner.voice.channel.name,
                            )
                    channel_map[guild] = owner.voice.channel

        for guild, channel in channel_map.items():

            if (
                isinstance(guild.voice_client, discord.VoiceClient)
                and guild.voice_client.is_connected()
            ):
                log.info(
                    "Already connected to channel:  %(channel)s  in guild:  %(guild)s",
                    {"channel": guild.voice_client.channel.name, "guild": guild.name},
                )
                continue

            if channel and isinstance(
                channel, (discord.VoiceChannel, discord.StageChannel)
            ):
                log.info(
                    "Attempting to join channel:  %(channel)s  in guild:  %(guild)s",
                    {"channel": channel.name, "guild": channel.guild},
                )

                player = self.get_player_in(guild)

                if player:
                    log.info("Discarding MusicPlayer and making a new one...")
                    await self.disconnect_voice_client(guild)

                    try:
                        player = await self.get_player(
                            channel,
                            create=True,
                            deserialize=self.config.persistent_queue,
                        )

                        if player.is_stopped and len(player.playlist) > 0:
                            player.play()

                        if self.config.auto_playlist and len(player.playlist) == 0:
                            await self.on_player_finished_playing(player)

                    except (TypeError, exceptions.PermissionsError):
                        continue

                else:
                    log.debug("MusicBot will make a new MusicPlayer now...")
                    try:
                        player = await self.get_player(
                            channel,
                            create=True,
                            deserialize=self.config.persistent_queue,
                        )

                        if player.is_stopped and len(player.playlist) > 0:
                            player.play()

                        if self.config.auto_playlist and len(player.playlist) == 0:
                            await self.on_player_finished_playing(player)

                    except (TypeError, exceptions.PermissionsError):
                        continue

            if channel and not isinstance(
                channel, (discord.VoiceChannel, discord.StageChannel)
            ):
                log.warning(
                    "Not joining %(guild)s/%(channel)s, it isn't a supported voice channel.",
                    {"guild": channel.guild.name, "channel": channel.name},
                )
        log.info("Finished joining configured channels.")

        # Rough estimate for bandwidth use based on Max kbps & number of guilds.
        bw_usage: float = len(self.guilds) * MUSICBOT_VOICE_MAX_KBITRATE
        suffix = "kbps"
        if bw_usage > 1000:
            suffix = "mbps"
            bw_usage /= 1000
        log.info(
            "MusicBot may use up to %(rate).2f %(suffix)s of bandwidth.",
            {"rate": bw_usage, "suffix": suffix},
        )

    async def _check_ignore_non_voice(self, msg: discord.Message) -> bool:
        """Check used by on_message to determine if caller is in a VoiceChannel."""
        if msg.guild and msg.guild.me.voice:
            vc = msg.guild.me.voice.channel
        else:
            vc = None

        # Webhooks can't be voice members. discord.User has no .voice attribute.
        if isinstance(msg.author, discord.User):
            raise exceptions.CommandError(
                "Member is not voice-enabled and cannot use this command.",
            )

        # If we've connected to a voice chat and we're in the same voice channel
        if not vc or (msg.author.voice and vc == msg.author.voice.channel):
            return True

        raise exceptions.PermissionsError(
            "You cannot use this command when not in the voice channel.",
        )

    async def generate_invite_link(
        self,
        *,
        permissions: discord.Permissions = discord_bot_perms,
        guild: discord.Guild = discord.utils.MISSING,
    ) -> str:
        """
        Fetch Application Info from discord and generate an OAuth invite
        URL for MusicBot.
        """
        if not self.cached_app_info:
            log.debug("Getting bot Application Info.")
            self.cached_app_info = await self.application_info()

        return discord.utils.oauth_url(
            self.cached_app_info.id, permissions=permissions, guild=guild
        )

    async def get_voice_client(self, channel: VoiceableChannel) -> discord.VoiceClient:
        """
        Use the given `channel` either return an existing VoiceClient or
        create a new VoiceClient by connecting to the `channel` object.

        :raises: TypeError
            If `channel` is not a discord.VoiceChannel or discord.StageChannel

        :raises: musicbot.exceptions.PermissionsError
            If MusicBot does not have permissions required to join or speak in the `channel`.
        """
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            raise TypeError("[BUG] Channel passed must be a voice channel")

        # Check if MusicBot has required permissions to join in channel.
        chperms = channel.permissions_for(channel.guild.me)
        if not chperms.connect:
            log.error(
                "MusicBot does not have permission to Connect in channel:  %s",
                channel.name,
            )
            raise exceptions.PermissionsError(
                "MusicBot does not have permission to Connect in channel:  `%(name)s`",
                fmt_args={"name": channel.name},
            )
        if not chperms.speak:
            log.error(
                "MusicBot does not have permission to Speak in channel:  %s",
                channel.name,
            )
            raise exceptions.PermissionsError(
                "MusicBot does not have permission to Speak in channel:  `%(name)s`",
                fmt_args={"name": channel.name},
            )

        # check for and return bots VoiceClient if we already have one.
        vc = channel.guild.voice_client
        if vc and isinstance(vc, (discord.VoiceClient, discord.StageChannel)):
            # make sure it is usable
            if vc.is_connected():
                log.voicedebug(  # type: ignore[attr-defined]
                    "Reusing bots VoiceClient from guild:  %s", channel.guild
                )
                return vc
            # or otherwise we kill it and start fresh.
            log.voicedebug(  # type: ignore[attr-defined]
                "Forcing disconnect on stale VoiceClient in guild:  %s", channel.guild
            )
            try:
                await vc.disconnect()
            except (asyncio.exceptions.CancelledError, asyncio.exceptions.TimeoutError):
                if self.config.debug_mode:
                    log.warning("Disconnect failed or was cancelled?")

        # Otherwise we need to connect to the given channel.
        max_timeout = VOICE_CLIENT_RECONNECT_TIMEOUT * VOICE_CLIENT_MAX_RETRY_CONNECT
        for attempt in range(1, (VOICE_CLIENT_MAX_RETRY_CONNECT + 1)):
            timeout = attempt * VOICE_CLIENT_RECONNECT_TIMEOUT
            if timeout > max_timeout:
                log.critical(
                    "MusicBot is unable to connect to the channel right now:  %(channel)s",
                    {"channel": channel},
                )
                raise exceptions.CommandError(
                    "MusicBot could not connect to the channel.\n"
                    "Try again later, or restart the bot if this continues."
                )

            try:
                client: discord.VoiceClient = await channel.connect(
                    timeout=timeout,
                    reconnect=True,
                    self_deaf=self.config.self_deafen,
                )
                log.voicedebug(  # type: ignore[attr-defined]
                    "MusicBot has a VoiceClient now..."
                )
                break
            except asyncio.exceptions.TimeoutError:
                log.warning(
                    "Retrying connection after a timeout error (%(attempt)s) while trying to connect to:  %(channel)s",
                    {"attempt": attempt, "channel": channel},
                )
            except asyncio.exceptions.CancelledError as e:
                log.exception(
                    "MusicBot VoiceClient connection attempt was cancelled. No retry."
                )
                raise exceptions.CommandError(
                    "MusicBot connection to voice was cancelled. This is odd. Maybe restart?"
                ) from e

        # request speaker automatically in stage channels.
        if isinstance(channel, discord.StageChannel):
            try:
                log.info("MusicBot is requesting to speak in channel: %s", channel.name)
                # this has the same effect as edit(suppress=False)
                await channel.guild.me.request_to_speak()
            except discord.Forbidden as e:
                raise exceptions.PermissionsError(
                    "MusicBot does not have permission to speak."
                ) from e
            except (discord.HTTPException, discord.ClientException) as e:
                raise exceptions.MusicbotException(
                    "MusicBot could not request to speak."
                ) from e

        return client

    async def disconnect_voice_client(self, guild: discord.Guild, *, manual: bool = True) -> None:
        """
        Check for a MusicPlayer in the given `guild` and close it's VoiceClient
        gracefully then remove the MusicPlayer instance and reset any timers on
        the guild for player/channel inactivity.
        """

        if manual:
            voice_recovery_policy(self).manual_leave(guild.id)
        if guild.id in self.players:
            log.info("Disconnecting a MusicPlayer in guild:  %s", guild)
            player = self.players.pop(guild.id)

            await self.reset_player_inactivity(player)

            # reset channel inactivity.
            if self.config.leave_inactive_channel:
                event = self.server_data[guild.id].get_event("inactive_vc_timer")
                if event.is_active() and not event.is_set():
                    event.set()

            if player.voice_client:
                log.debug("Disconnecting VoiceClient before we kill the MusicPlayer.")
                try:
                    await player.voice_client.disconnect()
                except (
                    asyncio.exceptions.CancelledError,
                    asyncio.exceptions.TimeoutError,
                ):
                    if self.config.debug_mode:
                        log.warning("The disconnect failed or was cancelled.")

            # ensure the player is dead and gone.
            player.kill()
            del player

        # Double check for voice objects.
        for vc in self.voice_clients:
            if not isinstance(vc, discord.VoiceClient):
                log.debug(
                    "MusicBot has a VoiceProtocol that is not a VoiceClient. Disconnecting anyway..."
                )
                try:
                    await vc.disconnect(force=True)
                except (
                    asyncio.exceptions.CancelledError,
                    asyncio.exceptions.TimeoutError,
                ):
                    if self.config.debug_mode:
                        log.warning("The disconnect failed or was cancelled.")
                continue

            if vc.guild and vc.guild == guild:
                log.debug("Disconnecting a rogue VoiceClient in guild:  %s", guild)
                try:
                    await vc.disconnect()
                except (
                    asyncio.exceptions.CancelledError,
                    asyncio.exceptions.TimeoutError,
                ):
                    if self.config.debug_mode:
                        log.warning("The disconnect failed or was cancelled.")

        await self.update_now_playing_status()

    async def disconnect_all_voice_clients(self) -> None:
        """
        Loop over all references that may have a VoiceClient and ensure they are
        closed and disposed of in the case of MusicPlayer.
        """
        # Disconnect from all guilds.
        for guild in self.guilds:
            await self.disconnect_voice_client(guild)

        # Double check for detached voice clients.
        for vc in self.voice_clients:
            if isinstance(vc, discord.VoiceClient):
                log.warning("Disconnecting a non-guild VoiceClient...")
                try:
                    await vc.disconnect()
                except (
                    asyncio.exceptions.CancelledError,
                    asyncio.exceptions.TimeoutError,
                ):
                    log.warning("The disconnect failed or was cancelled.")
            else:
                log.warning(
                    "MusicBot.voice_clients list contains a non-VoiceClient object?\n"
                    "The object is actually of type:  %s",
                    type(vc),
                )

        # Triple check we don't have rogue players.  This would be a bug.
        player_gids = list(self.players.keys())
        for gid in player_gids:
            player = self.players[gid]
            log.warning(
                "We still have a MusicPlayer ref in guild (%(guild_id)s):  %(player)r",
                {"guild_id": gid, "player": player},
            )
            del self.players[gid]

    def get_player_in(self, guild: discord.Guild) -> Optional[MusicPlayer]:
        """
        Get a MusicPlayer in the given guild, but do not create a new player.
        MusicPlayer returned from this method may not be connected to a voice channel!
        """
        p = self.players.get(guild.id)
        if log.getEffectiveLevel() <= logging.EVERYTHING:  # type: ignore[attr-defined]
            log.voicedebug(  # type: ignore[attr-defined]
                "Guild (%(guild)s) wants a player, optional:  %(player)r",
                {"guild": guild, "player": p},
            )

        if log.getEffectiveLevel() <= logging.VOICEDEBUG:  # type: ignore[attr-defined]
            if p and not p.voice_client:
                log.error(
                    "[BUG] MusicPlayer is missing a VoiceClient somehow.  You should probably restart the bot."
                )
            if p and p.voice_client and not p.voice_client.is_connected():
                # This is normal if the bot is still connecting to voice, or
                # if the player has been pointedly disconnected.
                log.warning("MusicPlayer has a VoiceClient that is not connected.")
                log.noise("MusicPlayer obj:  %r", p)  # type: ignore[attr-defined]
                log.noise("VoiceClient obj:  %r", p.voice_client)  # type: ignore[attr-defined]
        return p

    async def get_player(
        self,
        channel: VoiceableChannel,
        create: bool = False,
        deserialize: bool = False,
    ) -> MusicPlayer:
        """
        Get a MusicPlayer in the given guild, creating or deserializing one if needed.

        :raises:  TypeError
            If given `channel` is not a discord.VoiceChannel or discord.StageChannel
        :raises:  musicbot.exceptions.PermissionsError
            If MusicBot is not permitted to join the given `channel`.
        """
        guild = channel.guild
        policy = getattr(self, '_voice_recovery_policy', None)
        if (create and policy is not None
                and guild.id in policy.pending_restore):
            deserialize = True

        log.voicedebug(  # type: ignore[attr-defined]
            "Getting a MusicPlayer for guild:  %(guild)s  In Channel:  %(channel)s  Create: %(create)s  Deserialize:  %(serial)s",
            {
                "guild": guild,
                "channel": channel,
                "create": create,
                "serial": deserialize,
            },
        )

        async with self.aiolocks[_func_() + ":" + str(guild.id)]:
            if deserialize:
                voice_client = await self.get_voice_client(channel)
                player = await self.deserialize_queue(guild, voice_client)

                if player:
                    log.voicedebug(  # type: ignore[attr-defined]
                        "Created player via deserialization for guild %(guild_id)s with %(number)s entries",
                        {"guild_id": guild.id, "number": len(player.playlist)},
                    )
                    # Since deserializing only happens when the bot starts, I should never need to reconnect
                    initialized = self._init_player(player, guild=guild)
                    if policy and not policy.has_running_job(guild.id):
                        policy.restored(guild.id)
                    return initialized
            if policy and guild.id in policy.pending_restore:
                await voice_client.disconnect()
                raise exceptions.CommandError(
                    "Saved voice queue could not be restored; snapshot preserved."
                )

            if guild.id not in self.players:
                if not create:
                    raise exceptions.CommandError(
                        "The bot is not in a voice channel.\n"
                        "Use the summon command to bring the bot to your voice channel."
                    )

                voice_client = await self.get_voice_client(channel)

                if isinstance(voice_client, discord.VoiceClient):
                    playlist = Playlist(self)
                    player = MusicPlayer(self, voice_client, playlist)
                    self._init_player(player, guild=guild)
                else:
                    raise exceptions.MusicbotException(
                        "Something is wrong, we didn't get the VoiceClient."
                    )

        if policy and guild.id in policy.pending_restore and not policy.has_running_job(guild.id):
            policy.restored(guild.id)
        return self.players[guild.id]

    def _init_player(
        self, player: MusicPlayer, *, guild: Optional[discord.Guild] = None
    ) -> MusicPlayer:
        """
        Connect a brand-new MusicPlayer instance with the MusicBot event
        handler functions, and store the player reference for reuse.

        :returns: The player with it's event connections.
        """
        player = (
            player.on("play", self.on_player_play)
            .on("resume", self.on_player_resume)
            .on("pause", self.on_player_pause)
            .on("stop", self.on_player_stop)
            .on("finished-playing", self.on_player_finished_playing)
            .on("entry-added", self.on_player_entry_added)
            .on("error", self.on_player_error)
        )

        if guild:
            self.players[guild.id] = player

        return player

    async def on_player_play(self, player: MusicPlayer, entry: EntryTypes) -> None:
        """
        Event called by MusicPlayer when playback of an entry is started.
        """
        log.debug("Running on_player_play")
        try:
            from .dashboard.media.radio import radio_for
            await radio_for(self).remember(player.voice_client.channel.guild, entry)
        except Exception as exc:
            log.warning("Radio history observation failed (%s)", type(exc).__name__)
        # Once the last queued track has started, prepare the next radio batch
        # concurrently. Never await a YouTube extraction on the play event.
        try:
            from .dashboard.media.radio import radio_for
            radio_for(self).schedule_prefill(player, entry)
        except Exception as exc:
            log.warning("Radio prefill scheduling failed (%s)", type(exc).__name__)
        # Optional web metadata history observes the actual playback event.
        # It must never interrupt Discord playback if its own serialization fails.
        dashboard = getattr(self, "_web_dashboard", None)
        if dashboard is not None:
            try:
                dashboard.record_play(player.voice_client.channel.guild, entry)
            except Exception as exc:
                log.warning("Dashboard history recording failed (%s)", type(exc).__name__)
        ssd_ = self.server_data[player.voice_client.channel.guild.id]
        await self._handle_guild_auto_pause(player)
        await self.reset_player_inactivity(player)
        await self.update_now_playing_status()
        # manage the cache since we may have downloaded something.
        if isinstance(entry, URLPlaylistEntry):
            await self.filecache.handle_new_cache_entry_async(entry)
        player.skip_state.reset()

        await self.serialize_queue(player.voice_client.channel.guild)

        if self.config.write_current_song:
            await self.write_current_song(player.voice_client.channel.guild, entry)

        if entry.channel and entry.author:
            author_perms = self.permissions.for_user(entry.author)

            if (
                entry.author not in player.voice_client.channel.members
                and author_perms.skip_when_absent
            ):
                newmsg = _D(
                    "Skipping next song `%(title)s` as requester `%(user)s` is not in voice!",
                    ssd_,
                ) % {
                    "title": _D(entry.title, ssd_),
                    "author": entry.author.name,
                }

                # handle history playlist updates.
                guild = player.voice_client.guild
                if (
                    self.config.enable_queue_history_global
                    or self.config.enable_queue_history_guilds
                ):
                    self.server_data[guild.id].current_playing_url = ""

                player.skip()
            elif self.config.now_playing_mentions:
                newmsg = _D(
                    "%(mention)s - your song `%(title)s` is now playing in %(channel)s!",
                    ssd_,
                ) % {
                    "mention": entry.author.mention,
                    "title": _D(entry.title, ssd_),
                    "channel": player.voice_client.channel.name,
                }
            else:
                newmsg = _D(
                    "Now playing in %(channel)s: `%(title)s` added by %(author)s!",
                    ssd_,
                ) % {
                    "channel": player.voice_client.channel.name,
                    "title": _D(entry.title, ssd_),
                    "author": entry.author.name,
                }

        else:
            # no author (and channel), it's an auto playlist entry.
            newmsg = _D(
                "Now playing automatically added entry `%(title)s` in %(channel)s!",
                ssd_,
            ) % {
                "title": _D(entry.title, ssd_),
                "channel": player.voice_client.channel.name,
            }

        # handle history playlist updates.
        guild = player.voice_client.guild
        if (
            self.config.enable_queue_history_global
            or self.config.enable_queue_history_guilds
        ) and not entry.from_auto_playlist:
            log.debug(
                "Setting URL history guild %(guild_id)s == %(url)s",
                {"guild_id": guild.id, "url": entry.url},
            )
            self.server_data[guild.id].current_playing_url = entry.url

        last_np_msg = self.server_data[guild.id].last_np_msg
        np_channel: Optional[MessageableChannel] = None
        if newmsg:
            if self.config.dm_nowplaying and entry.author:
                await self.safe_send_message(entry.author, Response(newmsg))
                return

            if self.config.no_nowplaying_auto and entry.from_auto_playlist:
                return

            if self.config.nowplaying_channels:
                for potential_channel_id in self.config.nowplaying_channels:
                    potential_channel = self.get_channel(potential_channel_id)
                    if isinstance(potential_channel, discord.abc.PrivateChannel):
                        continue

                    if not isinstance(potential_channel, discord.abc.Messageable):
                        continue

                    if potential_channel and potential_channel.guild == guild:
                        np_channel = potential_channel
                        break
            elif self.config.bound_channels:
                for potential_channel_id in self.config.bound_channels:
                    potential_channel = self.get_channel(potential_channel_id)
                    if isinstance(potential_channel, discord.abc.PrivateChannel):
                        continue

                    if not isinstance(potential_channel, discord.abc.Messageable):
                        continue

                    if potential_channel and potential_channel.guild == guild:
                        np_channel = potential_channel
                        break

            if not np_channel and ssd_.last_np_channel:
                np_channel = ssd_.last_np_channel  # type: ignore[assignment]

        auto_delete_np: Union[int, float] = 0
        if self.config.delete_nowplaying:
            auto_delete_np = self.config.delete_delay_short

        content = Response("", delete_after=auto_delete_np)
        if entry.thumbnail_url:
            content.set_image(url=entry.thumbnail_url)
        else:
            log.warning(
                "No thumbnail set for entry with URL: %s",
                entry.url,
            )

        if len(entry.url) <= 1024:
            # TRANSLATORS:  URL field title for embeds.
            content.add_field(name=_D("URL:", ssd_), value=entry.url, inline=False)

        if self.config.now_playing_mentions:
            content.title = None
            content.add_field(name="\n", value=newmsg, inline=True)
        else:
            content.title = newmsg

        # send it in specified channel
        if not np_channel:
            log.debug("no channel to put now playing message into")
            return

        # Don't send the same now-playing message more than once.
        # This prevents repeated messages when players reconnect.
        last_subject = self.server_data[guild.id].last_played_song_subject
        if (
            last_np_msg is not None
            and player.current_entry is not None
            and last_subject
            and last_subject == player.current_entry.url
        ):
            log.debug("ignored now-playing message as it was already posted.")
            return

        if player.current_entry:
            self.server_data[guild.id].last_played_song_subject = (
                player.current_entry.url
            )

        self.server_data[guild.id].last_np_msg = await self.safe_send_message(
            np_channel,
            content,
        )

        # TODO: Check channel voice state?

    async def on_player_resume(
        self,
        player: MusicPlayer,
        entry: EntryTypes,  # pylint: disable=unused-argument
        **_: Any,
    ) -> None:
        """
        Event called by MusicPlayer when the player is resumed from pause.
        """
        log.debug("Running on_player_resume")
        await self.reset_player_inactivity(player)
        await self.update_now_playing_status()

    async def on_player_pause(
        self,
        player: MusicPlayer,
        entry: EntryTypes,  # pylint: disable=unused-argument
        **_: Any,
    ) -> None:
        """
        Event called by MusicPlayer when the player enters paused state.
        """
        log.debug("Running on_player_pause")
        await self.update_now_playing_status()

        # save current entry progress, if it played "enough" to merit saving.
        if player.session_progress > 1:
            await self.serialize_queue(player.voice_client.channel.guild)

        self.create_task(
            self.handle_player_inactivity(player), name="MB_HandleInactivePlayer"
        )

    async def on_player_stop(self, player: MusicPlayer, **_: Any) -> None:
        """
        Event called by MusicPlayer any time the player is stopped.
        Typically after queue is empty or an error stopped playback.
        """
        log.debug("Running on_player_stop")
        await self.update_now_playing_status()
        self.create_task(
            self.handle_player_inactivity(player), name="MB_HandleInactivePlayer"
        )

    async def on_player_finished_playing(self, player: MusicPlayer, **kwargs: Any) -> None:
        # Optional per-guild policy. Default delegates to the unchanged legacy
        # flow; opting in locks the entire radio + legacy fallback transaction.
        service = settings = None
        try:
            from .dashboard.media.radio import radio_for
            service = radio_for(self)
            settings = await service.store.get(player.voice_client.guild)
        except Exception as exc:
            log.warning("Empty-queue policy unavailable (%s)", type(exc).__name__)
        if settings and settings["empty_queue"] == "radio":
            # Reuse the radio lookup launched during the last track rather
            # than starting an overlapping second provider extraction.
            await service.wait_prefill(player)
        if settings and settings["empty_queue"] != "autoplaylist":
            lock = service.locks[player.voice_client.guild.id]
            if lock.locked():
                return  # Coalesce concurrent finished events, including fallback.
            async with lock:
                await MusicBot._on_player_finished_playing(self, player, _idle_settings=settings)
        else:
            await MusicBot._on_player_finished_playing(self, player)

    async def _on_player_finished_playing(self, player: MusicPlayer, _idle_settings=None, **_: Any) -> None:
        """
        Event called by MusicPlayer when playback has finished without error.
        """
        log.debug("Running on_player_finished_playing")
        if not self.loop or (self.loop and self.loop.is_closed()):
            log.debug("Event loop is closed, nothing else to do here.")
            return

        if self.logout_called:
            log.debug("Logout under way, ignoring this event.")
            return

        # handle history playlist updates.
        guild = player.voice_client.guild
        last_played_url = self.server_data[guild.id].current_playing_url
        if self.config.enable_queue_history_global and last_played_url:
            await self.playlist_mgr.global_history.add_track(last_played_url)

        if self.config.enable_queue_history_guilds and last_played_url:
            history = await self.server_data[guild.id].get_played_history()
            if history is not None:
                await history.add_track(last_played_url)
        self.server_data[guild.id].current_playing_url = ""

        if not player.voice_client.is_connected():
            log.debug(
                "VoiceClient says it is not connected, nothing else we can do here."
            )
            return

        if self.config.leave_after_queue_empty:
            guild = player.voice_client.guild
            if len(player.playlist.entries) == 0:
                log.info("Player finished and queue is empty, leaving voice channel...")
                await self.disconnect_voice_client(guild)

        # delete last_np_msg somewhere if we have cached it
        if self.config.delete_nowplaying:
            guild = player.voice_client.guild
            last_np_msg = self.server_data[guild.id].last_np_msg
            if last_np_msg:
                await self.safe_delete_message(last_np_msg)

        # avoid downloading the next entries if the user is absent and we are configured to skip.
        notice_sent = False  # set a flag to avoid message spam.
        while len(player.playlist):
            log.everything(  # type: ignore[attr-defined]
                "Looping over queue to expunge songs with missing author..."
            )

            if not self.loop or (self.loop and self.loop.is_closed()):
                log.debug("Event loop is closed, nothing else to do here.")
                return

            if self.logout_called:
                log.debug("Logout under way, ignoring this event.")
                return

            next_entry = player.playlist.peek()

            if not next_entry:
                break

            channel = next_entry.channel
            author = next_entry.author

            if not channel or not author:
                break

            author_perms = self.permissions.for_user(author)
            if (
                author not in player.voice_client.channel.members
                and author_perms.skip_when_absent
            ):
                if not notice_sent:
                    res = Response(
                        _D(
                            "Skipping songs added by %(user)s as they are not in voice!",
                            self.server_data[guild.id],
                        )
                        % {"user": author.name},
                    )
                    await self.safe_send_message(channel, res)
                    notice_sent = True
                deleted_entry = player.playlist.delete_entry_at_index(0)
                log.noise(  # type: ignore[attr-defined]
                    "Author `%(user)s` absent, skipped (deleted) entry from queue:  %(song)s",
                    {"user": author.name, "song": deleted_entry.title},
                )
            else:
                break

        # The only radio insertion point is the existing empty-queue path.
        allow_autoplay = True
        if _idle_settings is not None and not player.playlist.entries and not player.current_entry:
            try:
                from .dashboard.media.radio import radio_for
                service = radio_for(self)
                allow_autoplay = not await service.fill(player, _idle_settings)
                if (await service.store.get(guild))["empty_queue"] == "off":
                    allow_autoplay = False
            except Exception as exc:
                log.warning("Radio hook failed; using legacy autoplay (%s)", type(exc).__name__)
                allow_autoplay = True

        # manage auto playlist playback.
        if (
            not player.playlist.entries
            and not player.current_entry
            and self.config.auto_playlist
            and allow_autoplay
        ):
            # NOTE:  self.server_data[].autoplaylist will only contain links loaded from the file.
            #  while player.autoplaylist may contain links expanded from playlists.
            #  the only issue is that links from a playlist might fail and fire
            #  remove event, but no link will be removed since none will match.
            if not player.autoplaylist:
                if not self.server_data[guild.id].autoplaylist:
                    log.warning(
                        "No playable songs in the Guild autoplaylist, disabling."
                    )
                    self.config.auto_playlist = False
                else:
                    log.debug(
                        "No content in current autoplaylist. Filling with new music..."
                    )
                    player.autoplaylist = list(
                        self.server_data[player.voice_client.guild.id].autoplaylist
                    )

            while player.autoplaylist:
                log.everything(  # type: ignore[attr-defined]
                    "Looping over player autoplaylist..."
                )

                if not self.loop or (self.loop and self.loop.is_closed()):
                    log.debug("Event loop is closed, nothing else to do here.")
                    return

                if self.logout_called:
                    log.debug("Logout under way, ignoring this event.")
                    return

                if self.config.auto_playlist_random:
                    random.shuffle(player.autoplaylist)
                    song_url = random.choice(player.autoplaylist)
                else:
                    song_url = player.autoplaylist[0]
                player.autoplaylist.remove(song_url)

                # Check if song is blocked.
                if (
                    self.config.song_blocklist_enabled
                    and self.config.song_blocklist.is_blocked(song_url)
                ):
                    if self.config.auto_playlist_remove_on_block:
                        await self.server_data[guild.id].autoplaylist.remove_track(
                            song_url,
                            ex=UserWarning("Found in song block list."),
                            delete_from_ap=True,
                        )
                    continue

                try:
                    info = await self.downloader.extract_info(
                        song_url, download=False, process=True
                    )

                except (
                    youtube_dl.utils.DownloadError,
                    youtube_dl.utils.YoutubeDLError,
                ) as e:
                    log.error(
                        'Error while processing song "%(url)s":  %(raw_error)s',
                        {"url": song_url, "raw_error": e},
                    )

                    await self.server_data[guild.id].autoplaylist.remove_track(
                        song_url, ex=e, delete_from_ap=self.config.remove_ap
                    )
                    continue

                except exceptions.ExtractionError as e:
                    log.error(
                        'Error extracting song "%(url)s": %(raw_error)s',
                        {
                            "url": song_url,
                            "raw_error": _L(e.message) % e.fmt_args,
                        },
                        exc_info=True,
                    )

                    await self.server_data[guild.id].autoplaylist.remove_track(
                        song_url, ex=e, delete_from_ap=self.config.remove_ap
                    )
                    continue

                except exceptions.MusicbotException:
                    log.exception(
                        "MusicBot needs to stop the auto playlist extraction and bail."
                    )
                    return
                except Exception:  # pylint: disable=broad-exception-caught
                    log.exception(
                        "MusicBot got an unhandled exception in player finished event."
                    )
                    break

                if info.has_entries:
                    log.info(
                        "Expanding auto playlist with entries extracted from:  %s",
                        info.url,
                    )
                    entries = info.get_entries_objects()
                    pl_urls: List[str] = []
                    for entry in entries:
                        pl_urls.append(entry.url)

                    player.autoplaylist = pl_urls + player.autoplaylist
                    continue

                try:
                    await player.playlist.add_entry_from_info(
                        info,
                        channel=None,
                        author=None,
                        head=False,
                    )
                except (
                    # TODO: find usages of these and make sure they get translated.
                    exceptions.ExtractionError,
                    exceptions.WrongEntryTypeError,
                ) as e:
                    log.error(
                        "Error adding song from autoplaylist: %s",
                        _L(e.message) % e.fmt_args,
                    )
                    log.debug("Exception data for above error:", exc_info=True)
                    continue
                break
            # end of autoplaylist loop.

            if not self.server_data[guild.id].autoplaylist:
                log.warning("No playable songs in the autoplaylist, disabling.")
                self.config.auto_playlist = False

        else:  # Don't serialize for autoplaylist events
            await self.serialize_queue(guild)

        if not player.is_dead and not player.current_entry and len(player.playlist):
            player.play(_continue=True)

    async def on_player_entry_added(
        self,
        player: MusicPlayer,
        playlist: Playlist,
        entry: EntryTypes,
        defer_serialize: bool = False,
        **_: Any,
    ) -> None:
        """
        Event called by MusicPlayer when an entry is added to the playlist.
        """
        log.debug("Running on_player_entry_added")
        try:
            dashboard = getattr(self, "_web_dashboard", None)
            if dashboard is not None:
                dashboard.note_queue_entry(player.voice_client.channel.guild, entry)
        except Exception as exc:
            log.warning("Dashboard queue observation failed (%s)", type(exc).__name__)

        try:
            dashboard = getattr(self, "_web_dashboard", None)
            if dashboard is not None:
                await dashboard.popularity_store.record(player.voice_client.channel.guild, entry)
        except Exception as exc:
            log.warning("Dashboard popularity observation failed (%s)", type(exc).__name__)

        # if playing auto-playlist track and a user queues a track,
        # if we're configured to do so, auto skip the auto playlist track.
        if (
            self.config.auto_playlist_autoskip
            and player.current_entry
            and player.current_entry.from_auto_playlist
            and playlist.peek() == entry
            and not entry.from_auto_playlist
        ):
            log.debug("Automatically skipping auto-playlist entry for queued entry.")
            player.skip()

        # Only serialize the queue for user-added tracks, unless deferred
        if entry.author and entry.channel and not defer_serialize:
            await self.serialize_queue(player.voice_client.channel.guild)

    async def on_player_error(
        self,
        player: MusicPlayer,
        entry: Optional[EntryTypes],
        ex: Optional[Exception],
        **_: Any,
    ) -> None:
        """
        Event called by MusicPlayer when an entry throws an error.
        """
        # Log the exception according to entry or bare error.
        if entry is not None:
            log.exception(
                "MusicPlayer exception for entry: %r",
                entry,
                exc_info=ex,
            )
        else:
            log.exception(
                "MusicPlayer exception.",
                exc_info=ex,
            )

        # Send a message to the calling channel if we can.
        if entry and entry.channel:
            ssd = self.server_data[player.voice_client.guild.id]
            song = _D(entry.title, ssd) or entry.url
            if isinstance(ex, exceptions.MusicbotException):
                error = _D(ex.message, ssd) % ex.fmt_args
            else:
                error = str(ex)
            res = ErrorResponse(
                _D(
                    "Playback failed for song `%(song)s` due to an error:\n```\n%(error)s```",
                    ssd,
                )
                % {"song": song, "error": error},
                delete_after=self.config.delete_delay_long,
            )
            await self.safe_send_message(entry.channel, res)

        # Radio entries also have no author/channel, but do not belong to the
        # configured autoplaylist. A failed radio song must not remove an
        # unrelated autoplaylist track that happens to use the same URL.
        from .dashboard.media.radio import is_radio
        if entry and entry.from_auto_playlist and not is_radio(entry):
            log.info("Auto playlist track could not be played:  %r", entry)
            guild = player.voice_client.guild
            await self.server_data[guild.id].autoplaylist.remove_track(
                entry.info.input_subject, ex=ex, delete_from_ap=self.config.remove_ap
            )

        # If the party isn't rockin', don't bother knockin on my door.
        if not player.is_dead:
            if len(player.playlist):
                player.play(_continue=True)
            elif self.config.auto_playlist:
                await self.on_player_finished_playing(player)

    async def update_now_playing_status(self, set_offline: bool = False) -> None:
        """Inspects available players and ultimately fire change_presence()"""
        activity = None  # type: Optional[discord.BaseActivity]
        status = discord.Status.online  # type: discord.Status
        # NOTE:  Bots can only set: name, type, state, and url fields of activity.
        # Even though Custom type is available, we cannot use emoji field with bots.
        # So Custom Activity is effectively useless at time of writing.
        # Streaming Activity is a coin toss at best. Usually status changes correctly.
        # However all other details in the client might be wrong or missing.
        # Example:  Youtube url shows "Twitch" in client profile info.

        # if requested, try to set the bot offline.
        if set_offline:
            activity = discord.Activity(
                type=discord.ActivityType.custom,
                state="",
                name="Custom Status",  # seemingly required.
            )
            await self.change_presence(
                status=discord.Status.invisible, activity=activity
            )
            self.last_status = activity
            return

        # We ignore player related status when logout is called.
        if self.logout_called:
            log.debug("Logout under way, ignoring status update event.")
            return

        playing = sum(1 for p in self.players.values() if p.is_playing)
        if self.config.status_include_paused:
            paused = sum(1 for p in self.players.values() if p.is_paused)
            total = len(self.players)
        else:
            paused = 0
            total = playing

        def format_status_msg(player: Optional[MusicPlayer]) -> str:
            msg = self.config.status_message
            msg = msg.replace("{n_playing}", str(playing))
            msg = msg.replace("{n_paused}", str(paused))
            msg = msg.replace("{n_connected}", str(total))
            if player and player.current_entry:
                msg = msg.replace("{p0_title}", player.current_entry.title)
                msg = msg.replace(
                    "{p0_length}",
                    format_song_duration(player.current_entry.duration_td),
                )
                msg = msg.replace("{p0_url}", player.current_entry.url)
            else:
                msg = msg.replace("{p0_title}", "")
                msg = msg.replace("{p0_length}", "")
                msg = msg.replace("{p0_url}", "")
            return msg

        # multiple servers are playing or paused.
        if total > 1:
            if paused > playing:
                status = discord.Status.idle

            text = f"music on {total} servers"
            if self.config.status_message:
                player = None
                for p in self.players.values():
                    if p.is_playing:
                        player = p
                        break
                text = format_status_msg(player)

            activity = discord.Activity(
                type=discord.ActivityType.playing,
                name=text,
            )

        # only 1 server is playing.
        elif playing:
            player = None
            for p in self.players.values():
                if p.is_playing:
                    player = p
                    break
            if player and player.current_entry:
                text = player.current_entry.title.strip()[:128]
                if self.config.status_message:
                    text = format_status_msg(player)

                activity = discord.Activity(
                    type=discord.ActivityType.streaming,
                    url=player.current_entry.url,
                    name=text,
                )

        # only 1 server is paused.
        elif paused:
            player = None
            for p in self.players.values():
                if p.is_paused:
                    player = p
                    break
            if player and player.current_entry:
                text = player.current_entry.title.strip()[:128]
                if self.config.status_message:
                    text = format_status_msg(player)

                status = discord.Status.idle
                activity = discord.Activity(
                    type=discord.ActivityType.custom,
                    state=text,
                    name="Custom Status",  # seemingly required.
                )

        # nothing going on.
        else:
            # Optional override, e.g. a server-specific idle status text.
            text = os.environ.get("MUSICBOT_IDLE_STATUS") or " ~ \U0001f634 ~ "
            if self.config.status_message:
                text = format_status_msg(None)

            status = discord.Status.idle
            activity = discord.CustomActivity(
                type=discord.ActivityType.custom,
                state=text,
                name="Custom Status",  # seems required to make idle status work.
            )

        async with self.aiolocks[_func_()]:
            if activity != self.last_status:
                log.noise(  # type: ignore[attr-defined]
                    "Update bot status:  %(status)s -- %(activity)r",
                    {"status": status, "activity": activity},
                )
                await self.change_presence(status=status, activity=activity)
                self.last_status = activity
                # Discord docs say Game status can only be updated 5 times in 20 seconds.
                # This sleep should maintain the above lock for long enough to space
                # out the status updates in multi-guild setups.
                # If not, we should use the lock to ignore further updates.
                try:
                    await asyncio.sleep(4)
                except asyncio.CancelledError:
                    pass

    async def serialize_queue(self, guild: discord.Guild) -> None:
        """
        Serialize the current queue for a server's player to json.
        """
        if not self.config.persistent_queue:
            return

        player = self.get_player_in(guild)
        if not player:
            return

        path = self.config.data_path.joinpath(str(guild.id), DATA_GUILD_FILE_QUEUE)

        async with self.aiolocks["queue_serialization" + ":" + str(guild.id)]:
            log.debug("Serializing queue for %s", guild.id)

            # Snapshot on the event loop (the queue must not change mid-dump),
            # then write off-loop and atomically: a crash or full disk during
            # the write must never leave a truncated queue.json behind.
            data = player.serialize(sort_keys=True)

            def _write() -> None:
                tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
                try:
                    with open(tmp, "w", encoding="utf8") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, path)
                finally:
                    if tmp.exists():
                        tmp.unlink()

            # Keep the per-guild lock until the writer finishes, even if this
            # task is cancelled, so an older snapshot can never win the replace.
            writer = asyncio.create_task(asyncio.to_thread(_write))
            try:
                await asyncio.shield(writer)
            except asyncio.CancelledError:
                await asyncio.wait({writer})
                raise

    async def deserialize_queue(
        self,
        guild: discord.Guild,
        voice_client: discord.VoiceClient,
        playlist: Optional[Playlist] = None,
    ) -> Optional[MusicPlayer]:
        """
        Deserialize a saved queue for a server into a MusicPlayer.  If no queue is saved, returns None.
        """
        if not self.config.persistent_queue:
            return None

        if playlist is None:
            playlist = Playlist(self)

        path = self.config.data_path.joinpath(str(guild.id), DATA_GUILD_FILE_QUEUE)

        async with self.aiolocks["queue_serialization:" + str(guild.id)]:
            if not path.is_file():
                return None

            log.debug("Deserializing queue for %s", guild.id)

            with open(path, "r", encoding="utf8") as f:
                data = f.read()

        return MusicPlayer.from_json(data, self, voice_client, playlist)

    async def write_current_song(self, guild: discord.Guild, entry: EntryTypes) -> None:
        """
        Writes the current song to file
        """
        player = self.get_player_in(guild)
        if not player:
            return

        path = self.config.data_path.joinpath(str(guild.id), DATA_GUILD_FILE_CUR_SONG)

        async with self.aiolocks["current_song:" + str(guild.id)]:
            log.debug("Writing current song for %s", guild.id)

            with open(path, "w", encoding="utf8") as f:
                f.write(entry.title)

    #######################################################################################################################

    async def safe_send_message(
        self,
        dest: discord.abc.Messageable,
        content: MusicBotResponse,
    ) -> Optional[discord.Message]:
        """
        Safely send a message with given `content` to the message-able
        object in `dest`
        This method should handle all raised exceptions so callers will
        not need to handle them locally.

        :param: dest:     A channel, user, or other discord.abc.Messageable object.
        :param: content:  A MusicBotMessage such as Response or ErrorResponse.

        :returns:  May return a discord.Message object if a message was sent.
        """
        if not isinstance(content, MusicBotResponse):
            log.error(
                "Cannot send non-response object:  %r",
                content,
                exc_info=self.config.debug_mode,
            )
            raise exceptions.MusicbotException(
                "[Dev Bug] Tried sending an invalid response object."
            )

        fallback_channel = content.sent_from
        delete_after = content.delete_after
        reply_to = content.reply_to

        # set the default delete delay to configured short delay.
        if delete_after is None:
            delete_after = self.config.delete_delay_short

        msg = None
        retry_after = 0.0
        send_kws: Dict[str, Any] = {}
        # Web responses opt in; native command response formatting is unchanged.
        if getattr(content, "dashboard_no_mentions", False):
            send_kws["allowed_mentions"] = discord.AllowedMentions.none()

        ch_name = "DM-Channel"
        if hasattr(dest, "name"):
            ch_name = str(dest.name)

        if not self.config.remove_embed_footer:
            footer_text = DEFAULT_FOOTER_TEXT
            if self.config.footer_text:
                footer_text = self.config.footer_text
            content.set_footer(
                text=footer_text,
                icon_url=DEFAULT_BOT_ICON,
            )

        if reply_to and reply_to.channel == dest:
            send_kws["reference"] = reply_to.to_reference(fail_if_not_exists=False)
            send_kws["mention_author"] = self.config.reply_and_mention

        if content.files:
            send_kws["files"] = content.files

        try:
            if (self.config.embeds and not content.force_text) or content.force_embed:
                log.debug("sending embed to: %s", dest)
                msg = await dest.send(embed=content, **send_kws)
            else:
                log.debug("sending text to: %s", dest)
                msg = await dest.send(content.to_markdown(), **send_kws)

        except discord.Forbidden:
            log.error(
                'Cannot send message to "%s", no permission',
                ch_name,
                exc_info=self.config.debug_mode,
            )

        except discord.NotFound:
            log.error(
                'Cannot send message to "%s", invalid or deleted channel',
                ch_name,
                exc_info=self.config.debug_mode,
            )

        except discord.HTTPException as e:
            if len(content) > DISCORD_MSG_CHAR_LIMIT:
                log.error(
                    "Message is over the message size limit (%s)",
                    DISCORD_MSG_CHAR_LIMIT,
                    exc_info=self.config.debug_mode,
                )

            # if `dest` is a user with strict privacy or a bot, direct message can fail.
            elif e.code == 50007 and fallback_channel:
                log.debug(
                    "Could not send private message, sending in fallback channel instead."
                )
                await self.safe_send_message(fallback_channel, content)

            # If we got rate-limited, retry using the retry-after api header.
            elif e.status == 429:
                # Note:  `e.response` could be either type:  aiohttp.ClientResponse  OR  requests.Response
                # thankfully both share a similar enough `response.headers` member CI Dict.
                # See docs on headers here:  https://discord.com/developers/docs/topics/rate-limits
                try:
                    retry_after = 0.0
                    header_val = e.response.headers.get("RETRY-AFTER")
                    if header_val:
                        retry_after = float(header_val)
                except ValueError:
                    retry_after = 0.0
                if retry_after:
                    log.warning(
                        "Rate limited send message, retrying in %s seconds.",
                        retry_after,
                    )
                    try:
                        await asyncio.sleep(retry_after)
                    except asyncio.CancelledError:
                        log.warning("Cancelled message retry for:  %s", content)
                        return msg
                    return await self.safe_send_message(dest, content)

                log.error(
                    "Rate limited send message, but cannot retry!",
                    exc_info=self.config.debug_mode,
                )

            else:
                log.error(
                    "Failed to send message in fallback channel.",
                    exc_info=self.config.debug_mode,
                )

        except aiohttp.client_exceptions.ClientError:
            log.error("Failed to send due to an HTTP error.")

        finally:
            if not retry_after and self.config.delete_messages and msg and delete_after:
                self.create_task(self._wait_delete_msg(msg, delete_after))

        return msg

    async def safe_delete_message(
        self,
        message: discord.Message,
    ) -> None:
        """
        Safely delete the given `message` from discord.
        This method should handle all raised exceptions so callers will
        not need to handle them locally.

        :param: quiet:  Toggle using log.debug or log.warning
        """
        # TODO: this could use a queue and some other handling.

        try:
            await message.delete()

        except discord.Forbidden:
            log.warning(
                'Cannot delete message "%s", no permission', message.clean_content
            )

        except discord.NotFound:
            log.warning(
                'Cannot delete message "%s", message not found',
                message.clean_content,
            )

        except discord.HTTPException as e:
            if e.status == 429:
                # Note:  `e.response` could be either type:  aiohttp.ClientResponse  OR  requests.Response
                # thankfully both share a similar enough `response.headers` member CI Dict.
                # See docs on headers here:  https://discord.com/developers/docs/topics/rate-limits
                try:
                    retry_after = 0.0
                    header_val = e.response.headers.get("RETRY-AFTER")
                    if header_val:
                        retry_after = float(header_val)
                except ValueError:
                    retry_after = 0.0
                if retry_after:
                    log.warning(
                        "Rate limited message delete, retrying in %s seconds.",
                        retry_after,
                    )
                    self.create_task(self._wait_delete_msg(message, retry_after))
                else:
                    log.error("Rate limited message delete, but cannot retry!")

            else:
                log.warning("Failed to delete message")
                log.noise(  # type: ignore[attr-defined]
                    "Got HTTPException trying to delete message: %s", message
                )

        except aiohttp.client_exceptions.ClientError:
            log.error(
                "Failed to send due to an HTTP error.", exc_info=self.config.debug_mode
            )

        return None

    async def safe_edit_message(
        self,
        message: discord.Message,
        new: MusicBotResponse,
        *,
        send_if_fail: bool = False,
    ) -> Optional[discord.Message]:
        """
        Safely update the given `message` with the `new` content.
        This function should handle all raised exceptions so callers
        will not need to handle them locally.

        :param: send_if_fail:  Toggle sending a new message if edit fails.
        :param: quiet:  Use log.debug if quiet otherwise use log.warning

        :returns:  May return a discord.Message object if edit/send did not fail.
        """
        try:
            if isinstance(new, discord.Embed):
                return await message.edit(embed=new)

            return await message.edit(content=new)

        except discord.NotFound:
            log.warning(
                'Cannot edit message "%s", message not found',
                message.clean_content,
            )
            if send_if_fail:
                log.warning("Sending message instead")
                return await self.safe_send_message(message.channel, new)

        except discord.HTTPException as e:
            if e.status == 429:
                # Note:  `e.response` could be either type:  aiohttp.ClientResponse  OR  requests.Response
                # thankfully both share a similar enough `response.headers` member CI Dict.
                # See docs on headers here:  https://discord.com/developers/docs/topics/rate-limits
                try:
                    retry_after = 0.0
                    header_val = e.response.headers.get("RETRY-AFTER")
                    if header_val:
                        retry_after = float(header_val)
                except ValueError:
                    retry_after = 0.0
                if retry_after:
                    log.warning(
                        "Rate limited edit message, retrying in %s seconds.",
                        retry_after,
                    )
                    try:
                        await asyncio.sleep(retry_after)
                    except asyncio.CancelledError:
                        log.warning("Cancelled message edit for:  %s", message)
                        return None
                    return await self.safe_edit_message(
                        message, new, send_if_fail=send_if_fail
                    )
            else:
                log.warning("Failed to edit message")
                log.noise(  # type: ignore[attr-defined]
                    "Got HTTPException trying to edit message %s to: %s", message, new
                )

        except aiohttp.client_exceptions.ClientError:
            log.error(
                "Failed to send due to an HTTP error.", exc_info=self.config.debug_mode
            )

        return None

    async def _wait_delete_msg(
        self, message: discord.Message, after: Union[int, float]
    ) -> None:
        """
        Uses asyncio.sleep to delay a call to safe_delete_message but
        does not check if the bot can delete a message or if it has
        already been deleted before trying to delete it anyway.
        """
        try:
            await asyncio.sleep(after)
        except asyncio.CancelledError:
            log.warning(
                "Cancelled delete for message (ID: %(id)s):  %(content)s",
                {"id": message.id, "content": message.content},
            )
            return

        if not self.is_closed():
            await self.safe_delete_message(message)

    def _setup_windows_signal_handler(self) -> None:
        """
        Windows needs special handling for Ctrl+C signals to play nice with asyncio
        so this method sets up signals with access to bot event loop.
        This enables capturing KeyboardInterrupt and using it to cleanly shut down.
        """
        if os.name != "nt":
            return

        # method used to set the above member.
        def set_windows_signal(sig: int, _frame: Any) -> None:
            self._os_signal = signal.Signals(sig)

        # method used to periodically check for a signal, and process it.
        async def check_windows_signal() -> None:
            while True:

                if self.logout_called:
                    break
                if self._os_signal is None:
                    try:
                        await asyncio.sleep(1)
                    except asyncio.CancelledError:
                        break
                else:
                    await self.on_os_signal(self._os_signal, self.loop)
                    self._os_signal = None

        # register interrupt signal Ctrl+C to be trapped.
        signal.signal(signal.SIGINT, set_windows_signal)
        # and start the signal checking loop.
        task_ref = asyncio.create_task(
            check_windows_signal(), name="MB_WinInteruptChecker"
        )
        setattr(self, "_mb_win_sig_checker_task", task_ref)

    async def on_os_signal(
        self, sig: signal.Signals, _loop: asyncio.AbstractEventLoop
    ) -> None:
        """
        On Unix-like/Linux OS, this method is called automatically on the event
        loop for signals registered in run.py.
        On Windows, this method is called by custom signal handling set up at
        the start of run_musicbot().
        This allows MusicBot to handle external signals and triggering a clean
        shutdown of MusicBot in response to them.

        It essentially just calls logout, and the rest of MusicBot tear-down is
        finished up in `MusicBot.run_musicbot()` instead.

        Signals handled here are registered with the event loop in run.py.
        """
        # This print facilitates putting '^C' on its own line in the terminal.
        print()
        log.warning("Caught a signal from the OS: %s", sig.name)

        try:
            if self and not self.logout_called:
                log.info("Disconnecting and closing down MusicBot...")
                await self.logout()
        except Exception as e:
            log.exception("Exception thrown while handling interrupt signal!")
            raise KeyboardInterrupt() from e

    async def run_musicbot(self) -> None:
        """
        This method is to be used in an event loop to start the MusicBot.
        It handles cleanup of bot session, while the event loop is closed separately.
        """
        # Windows specifically needs some help with signals.
        self._setup_windows_signal_handler()

        # handle start up and teardown.
        try:
            log.info("MusicBot is now doing start up steps...")
            if os.environ.get("DASHBOARD_EARLY_START", "").lower() == "true":
                await self._start_web_dashboard()
            while True:
                try:
                    await self.start(*self.config.auth)
                    break
                except (aiohttp.ClientError, OSError):
                    if os.environ.get("DASHBOARD_EARLY_START", "").lower() != "true":
                        raise
                    log.warning("Cannot reach Discord. Check connectivity and credentials. Retrying in 30 seconds; dashboard remains available.")
                    await asyncio.sleep(30)
            log.info("MusicBot is now doing shutdown steps...")
            if self.exit_signal is None:
                self.exit_signal = exceptions.TerminateSignal()

        except discord.errors.LoginFailure as e:
            log.warning("Start up failed at login.")
            raise exceptions.HelpfulError(
                # fmt: off
                "Failed Discord API Login!\n"
                "\n"
                "Problem:\n"
                "  MusicBot could not log into Discord API.\n"
                "  Your Token may be incorrect or there may be an API outage.\n"
                "\n"
                "Solution:\n"
                "  Make sure you have the correct Token set in your config.\n"
                "  Check API status at the official site: discordstatus.com"
                # fmt: on
            ) from e

        finally:
            await self._stop_web_dashboard()
            # Shut down the thread pool executor.
            log.info("Waiting for download threads to finish up...")
            # We can't kill the threads in ThreadPoolExecutor.  User can Ctrl+C though.
            # We can pass `wait=False` and carry on with "shutdown" but threads
            # will stay until they're done.  We wait to keep it clean...
            tps_args: Dict[str, Any] = {}
            if sys.version_info >= (3, 9):
                tps_args["cancel_futures"] = True
            self.downloader.thread_pool.shutdown(**tps_args)

            # Inspect all waiting tasks and either cancel them or let them finish.
            pending_tasks = []
            for task in asyncio.all_tasks(loop=self.loop):
                # Don't cancel run_musicbot task, we need it to finish cleaning.
                if task == asyncio.current_task():
                    continue

                tname = task.get_name()
                coro = task.get_coro()
                coro_name = "[unknown]"
                if coro and hasattr(coro, "__qualname__"):
                    coro_name = getattr(coro, "__qualname__", "[unknown]")

                if tname.startswith("Signal_SIG") or coro_name.startswith(
                    "Client.close."
                ):
                    log.debug(
                        "Will wait for task:  %(name)s  (%(func)s)",
                        {"name": tname, "func": coro_name},
                    )
                    pending_tasks.append(task)

                else:
                    log.debug(
                        "Will try to cancel task:  %(name)s  (%(func)s)",
                        {"name": tname, "func": coro_name},
                    )
                    task.cancel()
                    pending_tasks.append(task)

            # wait on any pending tasks.
            if pending_tasks:
                log.debug("Awaiting pending tasks...")
                await asyncio.gather(*pending_tasks, return_exceptions=True)
                await asyncio.sleep(0.5)

            # ensure connector is closed.
            if self.http.connector:
                log.debug("Closing HTTP Connector.")
                await self.http.connector.close()
                await asyncio.sleep(0.5)

            # ensure the session is closed.
            if self.session:
                log.debug("Closing aiohttp session.")
                await self.session.close()
                await asyncio.sleep(0.5)

            # if anything set an exit signal, we should raise it here.
            if self.exit_signal:
                raise self.exit_signal

    async def _start_web_dashboard(self) -> None:
        if self._web_dashboard is not None:
            return
        # Keep imports and startup failures outside the bot's failure path.
        try:
            from .dashboard.server import start_dashboard

            self._web_dashboard = await start_dashboard(
                self, write_path(self._config_file).parent / "web_dashboard.ini"
            )
        except Exception:
            log.exception("Could not initialize web dashboard; MusicBot will continue")

    async def _stop_web_dashboard(self) -> None:
        dashboard, self._web_dashboard = self._web_dashboard, None
        if dashboard is not None:
            try:
                await dashboard.close()
            except Exception:
                log.exception("Could not shut down web dashboard cleanly")

    async def close(self) -> None:
        await self._stop_web_dashboard()
        await super().close()

    async def logout(self) -> None:
        """
        Disconnect all voice clients and signal MusicBot to close it's connections to discord.
        """
        log.noise("Logout has been called.")  # type: ignore[attr-defined]
        try:
            await self.update_now_playing_status(set_offline=True)
        except (RuntimeError, ConnectionResetError) as exc:
            # Setting offline is best-effort only on this logout path. Do not
            # let the known closed-transport race abort voice/client cleanup.
            if str(exc).lower() != "cannot write to closing transport":
                raise
            log.debug("Skipping offline presence update on a closing websocket.")

        self.logout_called = True
        await self.disconnect_all_voice_clients()
        return await self.close()

    async def on_error(self, event: str, /, *_args: Any, **_kwargs: Any) -> None:
        _ex_type, ex, _stack = sys.exc_info()

        if isinstance(ex, exceptions.HelpfulError):
            log.error(
                "Exception in %(event)s:\n%(error)s",
                {
                    "event": event,
                    "error": _L(ex.message) % ex.fmt_args,
                },
            )

            await asyncio.sleep(2)  # makes extra sure this gets seen(?)

            await self.logout()

        elif isinstance(ex, (exceptions.RestartSignal, exceptions.TerminateSignal)):
            self.exit_signal = ex
            await self.logout()

        else:
            log.error("Exception in %s", event, exc_info=True)

    async def on_resumed(self) -> None:
        """
        Event called by discord.py when the client resumed an existing session.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_resume
        """
        log.info("MusicBot resumed a session with discord.")
        await self._auto_join_channels(from_resume=True)

    async def on_ready(self) -> None:
        """
        Event called by discord.py typically when MusicBot has finished login.
        May be called multiple times, and may not be the first event dispatched!
        See documentations for specifics:
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_ready
        """
        if self.on_ready_count == 0:
            await self._on_ready_once()
            self.init_ok = True

        await self._on_ready_always()
        self.on_ready_count += 1
        if self.on_ready_count == 1:
            await self._start_web_dashboard()
            import gc as _gc
            if hasattr(_gc, "freeze"):
                _gc.collect()
                _gc.freeze()

        log.debug("Finish on_ready")

    async def _on_ready_once(self) -> None:
        """
        A version of on_ready that will only ever be called once, at first login.
        """
        mute_discord_console_log()
        log.debug("Logged in, now getting MusicBot ready...")

        if not self.user:
            log.critical("ClientUser is somehow none, we gotta bail...")
            self.exit_signal = exceptions.TerminateSignal()
            raise self.exit_signal

        # Start the environment checks. Generate folders/files dependent on Discord data.
        # Also takes care of app-info and auto OwnerID updates.
        await self._on_ready_sanity_checks()

        # Sync slash commands now that application_id is resolved.
        # A transient Discord API failure or rate-limit here should not
        # prevent the rest of startup from completing.
        try:
            synced = await self.tree.sync()
            log.info(
                "Synced %d slash commands globally: %s",
                len(synced),
                [c.name for c in synced],
            )
        except discord.HTTPException:
            log.exception(
                "Failed to sync slash commands. Slash commands may be unavailable "
                "or out of date until the next successful sync."
            )

        log.info(
            "MusicBot:  %(id)s/%(name)s#%(desc)s",
            {
                "id": self.user.id,
                "name": self.user.name,
                "desc": self.user.discriminator,
            },
        )

        owner = self._get_owner_member()
        if owner and self.guilds:
            log.info(
                "Owner:     %(id)s/%(name)s#%(desc)s\n",
                {
                    "id": owner.id,
                    "name": owner.name,
                    "desc": owner.discriminator,
                },
            )

            log.info("Guild List:")
            unavailable_servers = 0
            for s in self.guilds:
                ser = f"{s.name} (unavailable)" if s.unavailable else s.name
                log.info(" - %s", ser)
                if self.config.leavenonowners:
                    if s.unavailable:
                        unavailable_servers += 1
                    else:
                        check = s.get_member(owner.id)
                        if check is None:
                            await s.leave()
                            log.info(
                                "Left %s due to bot owner not found",
                                s.name,
                            )
            if unavailable_servers != 0:
                log.info(
                    "Not proceeding with checks in %s servers due to unavailability",
                    str(unavailable_servers),
                )

        elif self.guilds:
            log.warning(
                "Owner could not be found on any guild (id: %s)\n", self.config.owner_id
            )

            log.info("Guild List:")
            for s in self.guilds:
                ser = f"{s.name} (unavailable)" if s.unavailable else s.name
                log.info(" - %s", ser)

        else:
            log.warning("Owner unknown, bot is not on any guilds.")
            if self.user.bot:
                invite_url = await self.generate_invite_link()
                log.warning(
                    "To make the bot join a guild, paste this link in your browser. \n"
                    "Note: You should be logged into your main account and have \n"
                    "manage server permissions on the guild you want the bot to join.\n"
                    "  %s",
                    invite_url,
                )

        print(flush=True)

        # validate bound channels and log them.
        if self.config.bound_channels:
            # Get bound channels by ID, and validate that we can use them.
            text_chlist: Set[MessageableChannel] = set()
            invalid_ids: Set[int] = set()
            for ch_id in self.config.bound_channels:
                ch = self.get_channel(ch_id)
                if not ch:
                    log.warning("Got None for bound channel with ID:  %d", ch_id)
                    invalid_ids.add(ch_id)
                    continue

                if not isinstance(ch, discord.abc.Messageable):
                    log.warning(
                        "Cannot bind to non Messageable channel with ID:  %d",
                        ch_id,
                    )
                    invalid_ids.add(ch_id)
                    continue

                if not isinstance(ch, (discord.PartialMessageable, discord.DMChannel)):
                    text_chlist.add(ch)

            # Clean up our config data so it can be reliable later.
            self.config.bound_channels.difference_update(invalid_ids)

            # finally, log what we've bound to.
            if text_chlist:
                log.info("Bound to text channels:")
                for valid_ch in text_chlist:
                    guild_name = _L("Private Channel")
                    if isinstance(valid_ch, discord.DMChannel):
                        ch_name = _L("Unknown User DM")
                        if valid_ch.recipient:
                            ch_name = _L("User DM: %(name)s") % {
                                "name": valid_ch.recipient.name
                            }
                    elif isinstance(valid_ch, discord.PartialMessageable):
                        ch_name = _L("Unknown Channel (Partial)")
                    else:
                        ch_name = valid_ch.name or _L("Unnamed Channel: %(id)s") % {
                            "id": valid_ch.id
                        }
                    if valid_ch.guild:
                        guild_name = valid_ch.guild.name
                    log.info(
                        " - %(guild)s/%(channel)s",
                        {"guild": guild_name, "channel": ch_name},
                    )
            else:
                log.info("Not bound to any text channels")
        else:
            log.info("Not bound to any text channels")

        print(flush=True)  # new line in console.

        # validate and display auto-join channels.
        if self.config.autojoin_channels:
            vc_chlist: Set[VoiceableChannel] = set()
            invalids: Set[int] = set()
            for ch_id in self.config.autojoin_channels:
                ch = self.get_channel(ch_id)
                if not ch:
                    log.warning("Got None for auto join channel with ID:  %d", ch_id)
                    invalids.add(ch_id)
                    continue

                if isinstance(ch, discord.abc.PrivateChannel):
                    log.warning(
                        "Cannot auto join a Private/Non-Guild channel with ID:  %d",
                        ch_id,
                    )
                    invalids.add(ch_id)
                    continue

                if not isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
                    log.warning(
                        "Cannot auto join to non-connectable channel with ID:  %d",
                        ch_id,
                    )
                    invalids.add(ch_id)
                    continue

                # Add the channel to vc_chlist for log readout.
                vc_chlist.add(ch)
                # Add the channel to guild-specific auto-join slot.
                self.server_data[ch.guild.id].auto_join_channel = ch

            # Update config data to be reliable later.
            self.config.autojoin_channels.difference_update(invalids)

            # log what we're connecting to.
            if vc_chlist:
                log.info("Auto joining voice channels:")
                for ch in vc_chlist:
                    log.info(
                        " - %(guild)s/%(channel)s",
                        {"guild": ch.guild.name.strip(), "channel": ch.name.strip()},
                    )

            else:
                log.info("Not auto joining any voice channels")

        else:
            log.info("Not auto joining any voice channels")

        # Display and log the config settings.
        if self.config.show_config_at_start:
            self._on_ready_log_configs()

        # we do this after the config stuff because it's a lot easier to notice here
        if self.config.register.ini_missing_options:
            missing_list = "\n".join(
                sorted(str(o) for o in self.config.register.ini_missing_options)
            )
            log.warning(
                # fmt: off
                "Detected missing config options!\n"
                "\n"
                "Problem:\n"
                "  Your config options.ini file is missing some options.\n"
                "  Default settings will be used for these options until you set them.\n"
                "  Here is a list of options (with [section] names) we didn't find:\n"
                "%(missing)s\n"
                "\n"
                "Solution:\n"
                "  Add the new options listed above to your options.ini file.\n"
                "  You can do this with the MusicBot config command or any text editor.\n"
                "  If you recently updated, check example_options.ini for documentation and default values.\n\n",
                # fmt: on
                {"missing": missing_list},
            )

        # Pre-load guild specific data / options.
        # TODO:  probably change this later for better UI/UX.
        if self.config.enable_options_per_guild:
            for guild in self.guilds:
                # Triggers on-demand task to load data from disk.
                self.server_data[guild.id].is_ready()
                # context switch to give scheduled task an execution window.
                await asyncio.sleep(0)

    async def _on_ready_always(self) -> None:
        """
        A version of on_ready that will be called on every event.
        """
        if self.on_ready_count > 0:
            log.debug("Event on_ready has fired %s times", self.on_ready_count)
        self.create_task(self._on_ready_call_later(), name="MB_PostOnReady")

    async def _on_ready_call_later(self) -> None:
        """
        A collection of calls scheduled for execution by _on_ready_once
        """
        await self.update_now_playing_status()
        await self._auto_join_channels()

    async def _on_ready_sanity_checks(self) -> None:
        """
        Run all sanity checks that should be run in/just after on_ready event.
        """
        # Ensure AppInfo is loaded.
        if not self.cached_app_info:
            log.debug("Getting application info.")
            self.cached_app_info = await self.application_info()

        # Ensure folders exist
        await self._on_ready_ensure_env()

        # TODO: Server permissions check
        # TODO: pre-expand playlists in autoplaylist?

        # Ensure configs are valid / auto OwnerID is updated.
        await self._on_ready_validate_configs()

    async def _on_ready_ensure_env(self) -> None:
        """
        Startup check to make sure guild/server specific directories are
        available in the data directory.
        Additionally populate a text file to map guild ID to their names.
        """
        log.debug("Ensuring data folders exist")
        for guild in self.guilds:
            self.config.data_path.joinpath(str(guild.id)).mkdir(exist_ok=True)

        names_path = self.config.data_path.joinpath(DATA_FILE_SERVERS)
        with open(names_path, "w", encoding="utf8") as f:
            for guild in sorted(self.guilds, key=lambda s: int(s.id)):
                f.write(f"{guild.id}: {guild.name}\n")

        self.filecache.delete_old_audiocache(remove_dir=True)

    async def _on_ready_validate_configs(self) -> None:
        """
        Startup check to handle late validation of config and permissions.
        """
        log.debug("Validating config")
        await self.config.async_validate(self)

        log.debug("Validating permissions config")
        await self.permissions.async_validate(self)

    def _on_ready_log_configs(self) -> None:
        """
        Shows information about configs, including missing keys.
        No validation is done in this method, only display/logs.
        """

        def on_or_off(test: bool) -> str:
            return [_L("Disabled"), _L("Enabled")][test]

        print(flush=True)
        log.info("Options:")

        log.info("  Command prefix: %s", self.config.command_prefix)
        log.info(
            "  Command by @mention: %s", on_or_off(self.config.commands_via_mention)
        )
        log.info("  Command aliases: %s", on_or_off(self.config.usealias))
        log.info("  Default volume: %d%%", int(self.config.default_volume * 100))
        log.info(
            "  Skip threshold: %(num)d votes or %(percent).0f%%",
            {
                "num": self.config.skips_required,
                "percent": (self.config.skip_ratio_required * 100),
            },
        )
        log.info("    Legacy skip: %s", on_or_off(self.config.legacy_skip))
        log.info(
            "    Author insta-skip: %s",
            on_or_off(self.config.allow_author_skip),
        )
        log.info(
            "  Now Playing @mentions: %s",
            on_or_off(self.config.now_playing_mentions),
        )
        log.info(
            "  Auto-join Owner's voice channel: %s", on_or_off(self.config.auto_summon)
        )
        log.info(
            "  Auto-Playlist: %(status)s (order: %(order)s)",
            {
                "status": on_or_off(self.config.auto_playlist),
                "order": [_L("sequential"), _L("random")][
                    self.config.auto_playlist_random
                ],
            },
        )
        log.info(
            "    Save per-server queue history: %s",
            on_or_off(self.config.enable_queue_history_guilds),
        )
        log.info(
            "    Save global queue history: %s",
            on_or_off(self.config.enable_queue_history_global),
        )
        log.info(
            "    Remove URLs on extraction error: %s", on_or_off(self.config.remove_ap)
        )
        log.info(
            "    Skip playlist for user requests: %s",
            on_or_off(self.config.auto_playlist_autoskip),
        )
        log.info("  Auto-Pause: %s", on_or_off(self.config.auto_pause))
        log.info(
            "  Delete Messages: %s",
            on_or_off(self.config.delete_messages),
        )
        if self.config.delete_messages:
            log.info(
                "    Delete Invoking: %s",
                on_or_off(self.config.delete_invoking),
            )
            log.info(
                "    Delete Now Playing: %s",
                on_or_off(self.config.delete_nowplaying),
            )
        log.info("  Debug Mode: %s", on_or_off(self.config.debug_mode))
        log.info("  Songs blocklist: %s", on_or_off(self.config.song_blocklist_enabled))
        log.info("  Users blocklist: %s", on_or_off(self.config.user_blocklist_enabled))
        log.info(
            "  Downloaded songs will be %s",
            ["deleted", "saved"][self.config.save_videos],
        )
        if self.config.save_videos and self.config.storage_limit_days:
            log.info("    Delete if unused for %d days", self.config.storage_limit_days)
        if self.config.save_videos and self.config.storage_limit_bytes:
            size = format_size_from_bytes(self.config.storage_limit_bytes)
            log.info("    Delete if cache exceeds %s", size)

        log.info(
            "  Pre-download next track: %s",
            on_or_off(self.config.pre_download_next_song),
        )

        if self.config.status_message:
            log.info("  Status message: %s", self.config.status_message)
        log.info(
            "  Write current song title to file: %s",
            on_or_off(self.config.write_current_song),
        )
        log.info("  Respond with Embeds: %s", on_or_off(self.config.embeds))
        if self.config.embeds:
            if self.config.remove_embed_footer:
                log.info("    Footer Text Disabled")
            else:
                log.info("    Footer Text:  %s", self.config.footer_text)
        log.info(
            "  Spotify integration: %s",
            on_or_off(self.config.spotify_enabled),
        )
        log.info(
            "  Leave servers where Owner is not a member: %s",
            on_or_off(self.config.leavenonowners),
        )
        log.info(
            "  Disconnect from inactive channel: %s",
            on_or_off(self.config.leave_inactive_channel),
        )
        if self.config.leave_inactive_channel:
            log.info(
                "    Timeout: %s seconds",
                self.config.leave_inactive_channel_timeout,
            )
        log.info(
            "  Disconnect at end of queue: %s",
            on_or_off(self.config.leave_after_queue_empty),
        )
        log.info(
            "  Disconnect when player idles: %s",
            "Disabled" if self.config.leave_player_inactive_for == 0 else "Enabled",
        )
        if self.config.leave_player_inactive_for:
            log.info("    Timeout: %d seconds", self.config.leave_player_inactive_for)
        log.info("  Self Deafen: %s", on_or_off(self.config.self_deafen))
        log.info(
            "  Per-server command prefix: %s",
            on_or_off(self.config.enable_options_per_guild),
        )
        log.info("  Search using reactions: %s", on_or_off(not self.config.searchlist))
        log.info("    Results per search: %d", self.config.defaultsearchresults)
        log.info(
            "  Round Robin Queue: %s",
            on_or_off(self.config.round_robin_queue),
        )
        log.info("  Local media files: %s", on_or_off(self.config.enable_local_media))

        log.info(
            "  Network checking ping tests: %s",
            on_or_off(self.config.enable_network_checker),
        )

        if self.config.use_opus_audio and not self.config.use_opus_probe:
            audio_out = "Opus"
        elif self.config.use_opus_probe:
            audio_out = "Copy"
        else:
            audio_out = "PCM"
        log.info("  Audio processed with: %s", audio_out)

        log.info(
            "  Equalize audio level per-track: %s",
            on_or_off(self.config.use_experimental_equalization),
        )

        if self.config.ytdlp_proxy:
            log.info("  HTTP Proxy set to:  %s", self.config.ytdlp_proxy)
        if self.config.ytdlp_user_agent:
            log.info("  User Agent set to:  %s", self.config.ytdlp_user_agent)
        # log.info("  Max Bitrate: %s kbps (per channel)", MUSICBOT_VOICE_MAX_KBITRATE)
        print(flush=True)

    def _get_song_url_or_none(
        self, url: str, player: Optional[MusicPlayer]
    ) -> Optional[str]:
        """Return song url if provided or one is currently playing, else returns None"""
        url_or_none = self.downloader.get_url_or_none(url)
        if url_or_none:
            return url_or_none

        if player and player.current_entry and player.current_entry.url:
            return player.current_entry.url

        return None

    def _do_song_blocklist_check(self, song_subject: str) -> None:
        """
        Check if the `song_subject` is matched in the block list.

        :raises: musicbot.exceptions.CommandError
            The subject is matched by a block list entry.
        """
        if not self.config.song_blocklist_enabled:
            return

        if self.config.song_blocklist.is_blocked(song_subject):
            raise exceptions.CommandError(
                "The requested song `%(subject)s` is blocked by the song block list.",
                fmt_args={"subject": song_subject},
            )

    async def handle_vc_inactivity(self, guild: discord.Guild) -> None:
        """
        Manage a server-specific event timer when MusicBot's voice channel becomes idle,
        if the bot is configured to do so.
        """
        if not guild.voice_client or not guild.voice_client.channel:
            log.warning(
                "Attempted to handle Voice Channel inactivity, but Bot is not in voice..."
            )
            return

        event = self.server_data[guild.id].get_event("inactive_vc_timer")

        if event.is_active():
            log.debug("Channel activity already waiting in guild: %s", guild)
            return
        event.activate()

        event_channel_name = _L("Unknown Channel")
        if hasattr(guild.voice_client.channel, "name"):
            event_channel_name = guild.voice_client.channel.name

        try:
            log.info(
                "Channel activity waiting %(time)d seconds to leave channel: %(channel)s",
                {
                    "time": self.config.leave_inactive_channel_timeout,
                    "channel": event_channel_name,
                },
            )
            await discord.utils.sane_wait_for(
                [event.wait()], timeout=self.config.leave_inactive_channel_timeout
            )
        except asyncio.TimeoutError:
            # could timeout after a disconnect.
            if guild.voice_client and isinstance(
                guild.voice_client.channel, (discord.VoiceChannel, discord.StageChannel)
            ):
                log.info(
                    "Channel activity timer for %s has expired. Disconnecting.",
                    guild.name,
                )
                await self.on_inactivity_timeout_expired(guild.voice_client.channel)
        else:
            log.info(
                "Channel activity timer canceled for: %(channel)s in %(guild)s",
                {
                    "channel": event_channel_name,
                    "guild": guild.name,
                },
            )
        finally:
            event.deactivate()
            event.clear()

    async def handle_player_inactivity(self, player: MusicPlayer) -> None:
        """
        Manage a server-specific event timer when it's MusicPlayer becomes idle,
        if the bot is configured to do so.
        """
        if self.logout_called:
            return

        if not self.config.leave_player_inactive_for:
            return
        channel = player.voice_client.channel
        guild = channel.guild
        event = self.server_data[guild.id].get_event("inactive_player_timer")

        if str(channel.id) in str(self.config.autojoin_channels):
            log.debug(
                "Ignoring player inactivity in auto-joined channel:  %s",
                channel.name,
            )
            return

        if event.is_active():
            log.debug(
                "Player activity timer already waiting in guild: %s",
                guild,
            )
            return
        event.activate()

        try:
            log.info(
                "Player activity timer waiting %(time)d seconds to leave channel: %(channel)s",
                {
                    "time": self.config.leave_player_inactive_for,
                    "channel": channel.name,
                },
            )
            await discord.utils.sane_wait_for(
                [event.wait()], timeout=self.config.leave_player_inactive_for
            )
        except asyncio.TimeoutError:
            if not player.is_playing and player.voice_client.is_connected():
                log.info(
                    "Player activity timer for %s has expired. Disconnecting.",
                    guild.name,
                )
                await self.on_inactivity_timeout_expired(channel)
            else:
                log.info(
                    "Player activity timer canceled for: %(channel)s in %(guild)s",
                    {"channel": channel.name, "guild": guild.name},
                )
        else:
            log.info(
                "Player activity timer canceled for: %(channel)s in %(guild)s",
                {"channel": channel.name, "guild": guild.name},
            )
        finally:
            event.deactivate()
            event.clear()

    async def reset_player_inactivity(self, player: MusicPlayer) -> None:
        """
        Handle reset of the server-specific inactive player timer if it is enabled.
        """
        if not self.config.leave_player_inactive_for:
            return
        guild = player.voice_client.channel.guild
        event = self.server_data[guild.id].get_event("inactive_player_timer")
        if event.is_active() and not event.is_set():
            event.set()
            log.debug("Player activity timer is being reset.")








    async def _do_playlist_checks(
        self,
        player: MusicPlayer,
        author: discord.Member,
        result_info: "downloader.YtdlpResponseDict",
    ) -> bool:
        """
        Check if the given `author` has permissions to play the entries
        in `result_info` or not.

        :returns:  True is allowed to continue.
        :raises:  PermissionsError  if permissions deny the playlist.
        """
        num_songs = result_info.playlist_count or result_info.entry_count
        permissions = self.permissions.for_user(author)

        # TODO: correct the language here, since this could be playlist or search results?
        # I have to do extra checks anyways because you can request an arbitrary number of search results
        if not permissions.allow_playlists and num_songs > 1:
            raise exceptions.PermissionsError(
                "You are not allowed to request playlists"
            )

        if (
            permissions.max_playlist_length
            and num_songs > permissions.max_playlist_length
        ):
            raise exceptions.PermissionsError(
                "Playlist has too many entries (%(songs)s but max is %(max)s)",
                fmt_args={"songs": num_songs, "max": permissions.max_playlist_length},
            )

        # This is a little bit weird when it says (x + 0 > y), I might add the other check back in
        if (
            permissions.max_songs
            and player.playlist.count_for_user(author) + num_songs
            > permissions.max_songs
        ):
            raise exceptions.PermissionsError(
                "The playlist entries will exceed your queue limit.\n"
                "There are %(songs)s in the list, and %(queued)s already in queue.\n"
                "The limit is %(max)s for your group.",
                fmt_args={
                    "songs": num_songs,
                    "queued": player.playlist.count_for_user(author),
                    "max": permissions.max_songs,
                },
            )
        return True

    async def _handle_guild_auto_pause(self, player: MusicPlayer, _lc: int = 0) -> None:
        """
        Check the current voice client channel for members and determine
        if the player should be paused automatically.
        This is distinct from Guild availability pausing, which happens
        when Discord or the network has outages.
        """
        if not self.config.auto_pause:
            if player.paused_auto:
                player.paused_auto = False
            return

        if self.network_outage:
            log.debug("Ignoring auto-pause due to network outage.")
            return

        if not player.voice_client or not player.voice_client.channel:
            log.voicedebug(  # type: ignore[attr-defined]
                "MusicPlayer has no VoiceClient or has no channel data, cannot process auto-pause."
            )
            if player.paused_auto:
                player.paused_auto = False
            return

        channel = player.voice_client.channel
        guild = channel.guild

        lock = self.aiolocks[f"auto_pause:{guild.id}"]
        if lock.locked():
            log.debug("Already processing auto-pause, ignoring this event.")
            return

        async with lock:
            if not player.voice_client.is_connected():
                if self.loop:
                    naptime = 3 * (1 + _lc)
                    log.warning(
                        "%sVoiceClient not connected, waiting %s seconds to handle auto-pause in guild:  %s",
                        "[Bug] " if _lc > 12 else "",
                        naptime,
                        player.voice_client.guild,
                    )
                    try:
                        await asyncio.sleep(naptime)
                    except asyncio.CancelledError:
                        log.debug("Auto-pause waiting was cancelled.")
                        return

                    _lc += 1
                    f_player = self.get_player_in(player.voice_client.guild)
                    if player != f_player:
                        log.info(
                            "A new MusicPlayer is being connected, ignoring old auto-pause event."
                        )
                        return

                    if f_player is not None:
                        self.create_task(
                            self._handle_guild_auto_pause(f_player, _lc=_lc),
                            name="MB_HandleGuildAutoPause",
                        )
                return

        is_empty = is_empty_voice_channel(
            channel, include_bots=self.config.bot_exception_ids
        )
        if is_empty and player.is_playing:
            log.info(
                "Playing in an empty voice channel, running auto pause for guild: %s",
                guild,
            )
            player.pause()
            player.paused_auto = True

        elif not is_empty and player.paused_auto:
            log.info("Previously auto paused player is unpausing for guild: %s", guild)
            player.paused_auto = False
            if player.is_paused:
                player.resume()

    async def _do_cmd_unpause_check(
        self,
        player: Optional[MusicPlayer],
        channel: MessageableChannel,
        author: discord.Member,
        message: Optional[discord.Message],
    ) -> None:
        """
        Checks for paused player and resumes it while sending a notice.

        This function should not be called from _cmd_play().
        """
        if not self.config.auto_unpause_on_play:
            return

        if not player or not player.voice_client or not player.voice_client.channel:
            return

        if not author.voice or not author.voice.channel:
            return

        # TODO: check this
        if player and player.voice_client and player.voice_client.channel:
            pvc = player.voice_client.channel
            avc = author.voice.channel
            perms = self.permissions.for_user(author)
            ssd = None
            if channel.guild:
                ssd = self.server_data[channel.guild.id]
            if pvc != avc and perms.summonplay:
                if message is None:
                    return
                await self.cmd_summon(ssd, author.guild, author, message)
                return

            if pvc != avc and not perms.summonplay:
                return

        if player and player.is_paused:
            player.resume()
            await self.safe_send_message(
                channel,
                Response(
                    _D(
                        "Bot was previously paused, resuming playback now.",
                        self.server_data[player.voice_client.channel.guild.id],
                    )
                ),
            )








    # Not a command :)
    async def _cmd_play_compound_link(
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
        head: bool,
    ) -> None:
        """
        Helper function to check for playlist IDs embedded in video links.
        If a "compound" URL is detected, ask the user if they want the
        associated playlist to be queued as well.
        """
        # TODO: maybe add config to auto yes or no and bypass this.

        async def _prompt_for_playing(
            prompt: str, next_url: str, ignore_vid: str = ""
        ) -> None:
            msg = await self.safe_send_message(
                channel, Response(prompt, delete_after=self.config.delete_delay_long)
            )
            if not msg:
                log.warning(
                    "Could not prompt for playlist playback, no message to add reactions to."
                )
                return

            for r in [EMOJI_CHECK_MARK_BUTTON, EMOJI_CROSS_MARK_BUTTON]:
                await msg.add_reaction(r)

            def _check_react(reaction: discord.Reaction, user: discord.Member) -> bool:
                return msg == reaction.message and author == user

            try:
                reaction, _user = await self.wait_for(
                    "reaction_add", timeout=60, check=_check_react
                )
                if reaction.emoji == EMOJI_CHECK_MARK_BUTTON:
                    await self._cmd_play(
                        message,
                        player,
                        channel,
                        guild,
                        author,
                        permissions,
                        leftover_args,
                        next_url,
                        head,
                        ignore_video_id=ignore_vid,
                    )
                    await self.safe_delete_message(msg)
                elif reaction.emoji == EMOJI_CROSS_MARK_BUTTON:
                    await self.safe_delete_message(msg)
            except asyncio.TimeoutError:
                await self.safe_delete_message(msg)

        # Check for a playlist ID in a youtube watch link, in any of:
        # https://youtu.be/VID?list=PLID
        # https://www.youtube.com/watch?v=VID&list=PLID
        # https://music.youtube.com/watch?v=VID&list=OLAK5uy_ID
        playlist_id, ignore_vid = get_compound_link_ids(song_url)
        if playlist_id:
            pl_url = f"https://www.youtube.com/playlist?list={playlist_id}"
            self.create_task(
                _prompt_for_playing(
                    _D(
                        "This link contains a Playlist ID:\n"
                        "`%(url)s`\n\nDo you want to queue the playlist too?",
                        ssd_,
                    )
                    % {"url": song_url},
                    pl_url,
                    ignore_vid,
                )
            )

    # Not a command. :)
    async def _cmd_play(
        self,
        message: discord.Message,
        player: MusicPlayer,
        channel: GuildMessageableChannels,
        guild: discord.Guild,
        author: discord.Member,
        permissions: PermissionGroup,
        leftover_args: List[str],
        song_url: str,
        head: bool,
        shuffle_entries: bool = False,
        ignore_video_id: str = "",
        skip_playing: bool = False,
    ) -> CommandResponse:
        """
        This function handles actually adding any given URL or song subject to
        the player playlist if extraction was successful and various checks pass.

        :param: head:  Toggle adding the song(s) to the front of the queue, not the end.
        :param: shuffle_entries:  Shuffle entries before adding them to the queue.
        :param: ignore_video_id:  Ignores a video in a playlist if it has this ID.
        :param: skip_playing:  Skip current playback if a new entry is added.
        """
        ssd_ = self.server_data[guild.id]
        await channel.typing()

        if not self.config.enable_local_media and song_url.lower().startswith(
            "file://"
        ):
            raise exceptions.CommandError(
                "Local media playback is not enabled.",
            )

        # Validate song_url is actually a URL, or otherwise a search string.
        valid_song_url = self.downloader.get_url_or_none(song_url)
        if valid_song_url:
            song_url = valid_song_url
            self._do_song_blocklist_check(song_url)

            # Handle if the link has a playlist ID in addition to a video ID.
            await self._cmd_play_compound_link(
                ssd_,
                message,
                player,
                channel,
                guild,
                author,
                permissions,
                leftover_args,
                song_url,
                head,
            )

        # correctly format non-URL input as search or local file input
        # make sure spotify URI input is not treated as search terms.
        if not valid_song_url and not song_url.lower().startswith("spotify:"):
            # treat all arguments as a search string.
            if leftover_args:
                song_url = " ".join([song_url, *leftover_args])
                leftover_args = []  # prevent issues later.

            # format as a search input if not a file:// input
            if song_url and not (
                self.config.enable_local_media
                and song_url.lower().startswith("file://")
            ):
                song_url = f"{self.config.default_search_service}:{song_url}"

            self._do_song_blocklist_check(song_url)

        # Validate spotify links are supported before we try them.
        if "open.spotify.com" in song_url.lower():
            if self.config.spotify_enabled:
                if not Spotify.is_url_supported(song_url):
                    raise exceptions.CommandError(
                        "Spotify URL is invalid or not currently supported."
                    )
            else:
                raise exceptions.CommandError(
                    "Detected a Spotify URL, but Spotify is not enabled."
                )

        # This lock prevent spamming play commands to add entries that exceeds time limit/ maximum song limit
        async with self.aiolocks[_func_() + ":" + str(author.id)]:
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

            # Get processed info from ytdlp
            info = None
            try:
                info = await self.downloader.extract_info(
                    song_url, download=False, process=True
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

            if not info:
                raise exceptions.CommandError(
                    "That video cannot be played. Try using the stream command.",
                )

            # Dashboard selection guard is task-local; native play has no callback.
            from .dashboard.server import CONFIRMED_ENTRY_CHECK
            confirmed_check = CONFIRMED_ENTRY_CHECK.get()
            if confirmed_check is not None:
                permissions = confirmed_check(info)

            # ensure the extractor has been allowed via permissions.
            permissions.can_use_extractor(info.extractor)

            # if the result has "entries" but it's empty, it might be a failed search.
            if "entries" in info and not info.entry_count:
                if check_extractor(info.extractor, "search"):
                    # TOOD: UI, i18n stuff
                    raise exceptions.CommandError(
                        "Search returned no results with %(extractor)s for:  %(url)s",
                        fmt_args={"url": song_url, "extractor": info.extractor},
                    )

            # If the result has usable entries, we assume it is a playlist
            # but with only one entry is may be a search result.
            listlen = 1
            track_title = ""
            if info.has_entries and info.entry_count > 1:
                await self._do_playlist_checks(player, author, info)

                num_songs = info.playlist_count or info.entry_count

                if shuffle_entries:
                    random.shuffle(info["entries"])

                # TODO: I can create an event emitter object instead, add event functions, and every play list might be asyncified
                # Also have a "verify_entry" hook with the entry as an arg and returns the entry if its ok
                start_time = time.time()
                entry_list, position = await player.playlist.import_from_info(
                    info,
                    channel=channel,
                    author=author,
                    head=head,
                    ignore_video_id=ignore_video_id,
                )

                time_taken = time.time() - start_time
                listlen = len(entry_list)

                log.info(
                    "Processed %(number)d of %(total)d songs in %(time).3f seconds at %(time_per).2f s/song",
                    {
                        "number": listlen,
                        "total": num_songs,
                        "time": time_taken,
                        "time_per": time_taken / listlen if listlen else 1,
                    },
                )

                if not entry_list:
                    raise exceptions.CommandError(
                        "No songs were added, all songs were over max duration (%(max)s seconds)",
                        fmt_args={"max": permissions.max_song_length},
                    )

            # If it's an entry
            else:
                # youtube:playlist extractor but it's actually an entry
                # ^ wish I had a URL for this one.
                if info.get("extractor", "").startswith("youtube:playlist"):
                    log.noise(  # type: ignore[attr-defined]
                        "Extracted an entry with 'youtube:playlist' as extractor key"
                    )

                # Check the block list again, with the info this time.
                self._do_song_blocklist_check(info.url)
                self._do_song_blocklist_check(info.title)

                if (
                    permissions.max_song_length
                    and info.duration_td.seconds > permissions.max_song_length
                ):
                    raise exceptions.PermissionsError(
                        "Song duration exceeds limit (%(length)s > %(max)s)",
                        fmt_args={
                            "length": info.duration,
                            "max": permissions.max_song_length,
                        },
                    )

                entry, position = await player.playlist.add_entry_from_info(
                    info, channel=channel, author=author, head=head
                )
                if confirmed_check is not None:
                    confirmed_check.enqueued = True

                track_title = _D(entry.title, ssd_)

            log.debug("Added song(s) at position %s", position)
            if position == 1 and player.is_stopped:
                pos_str = _D("Playing next!", ssd_)
                player.play()

            # shift the playing track to the end of queue and skip current playback.
            elif skip_playing and player.is_playing and player.current_entry:
                player.playlist.entries.append(player.current_entry)

                # handle history playlist updates.
                if (
                    self.config.enable_queue_history_global
                    or self.config.enable_queue_history_guilds
                ):
                    self.server_data[guild.id].current_playing_url = ""

                player.skip()
                pos_str = _D("Playing next!", ssd_)

            else:
                try:
                    time_until = await player.playlist.estimate_time_until(
                        position, player
                    )
                    pos_str = _D(
                        "%(position)s - estimated time until playing: `%(eta)s`",
                        ssd_,
                    ) % {
                        "position": position,
                        "eta": format_song_duration(time_until),
                    }
                except exceptions.InvalidDataError:
                    pos_str = _D(
                        "%(position)s - cannot estimate time until playing.",
                        ssd_,
                    ) % {"position": position}
                    log.warning(
                        "Cannot estimate time until playing for position: %d", position
                    )

        return build_play_response(
            ssd_, number=listlen, track=track_title, position=pos_str,
            playlist=bool(info.has_entries and info.entry_count > 1))


    # TODO: cmd_streamnext maybe













































    async def on_message(self, message: discord.Message) -> None:
        """
        Event called by discord.py when any message is sent to/around the bot.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_message
        """
        await self.wait_until_ready()

        if not message.channel:
            log.debug("Got a message with no channel, somehow:  %s", message)
            return

        if message.channel.guild:
            command_prefix = self.server_data[message.channel.guild.id].command_prefix
        else:
            command_prefix = self.config.command_prefix
        message_content = message.content.strip()
        # if the prefix is an emoji, silently remove the space often auto-inserted after it.
        # this regex will get us close enough to knowing if an unicode emoji is in the prefix...
        emoji_regex = re.compile(r"^(<a?:.+:\d+>|:.+:|[^ -~]+)$")
        if emoji_regex.match(command_prefix):
            message_content = message_content.replace(
                f"{command_prefix} ", command_prefix, 1
            )

        # lastly check if we allow bot mentions for commands.
        self_mention = "<@MusicBot>"  # placeholder
        if self.user:
            self_mention = f"<@{self.user.id}>"
        if not message_content.startswith(command_prefix) and (
            self.config.commands_via_mention
            and not message_content.startswith(self_mention)
        ):
            return

        # ignore self
        if message.author == self.user:
            log.warning("Ignoring command from myself (%s)", message.content)
            return

        # ignore bots
        if (
            message.author.bot
            and message.author.id not in self.config.bot_exception_ids
        ):
            log.warning("Ignoring command from other bot (%s)", message.content)
            return

        # ignore any channel type we can't respond to. Also type checking.
        if (not isinstance(message.channel, discord.abc.GuildChannel)) and (
            not isinstance(message.channel, discord.abc.PrivateChannel)
        ):
            log.warning(
                "Ignoring command from channel of type:  %s", type(message.channel)
            )
            return

        # if via mentions, we treat the mention as a prefix for args extraction.
        if self.config.commands_via_mention and message_content.startswith(
            self_mention
        ):
            # replace the space often included after mentions.
            message_content = message_content.replace(
                f"{self_mention} ", self_mention, 1
            )
            command_prefix = self_mention

        # handle spaces inside of a command prefix.
        # this is only possible through manual edits to the config.
        if " " in command_prefix:
            invalid_prefix = command_prefix
            command_prefix = command_prefix.replace(" ", "_")
            message_content = message_content.replace(invalid_prefix, command_prefix, 1)

        # Extract the command name and args from the message content.
        command, *args = message_content.split(" ")
        command = command[len(command_prefix) :].lower().strip()

        # Check if the incomming command is a "natural" command.
        handler = getattr(self, "cmd_" + command, None)
        if not handler:
            # If no natural command was found, check for aliases when enabled.
            if self.config.usealias:
                # log.debug("Checking for alias with: %s", command)
                command, alias_arg_str = self.aliases.from_alias(command)
                handler = getattr(self, "cmd_" + command, None)
                if not handler:
                    return
                # log.debug("Alias found:  %s %s", command, alias_arg_str)
                # Complex aliases may have args of their own.
                # We assume the user args go after the alias args.
                if alias_arg_str:
                    args = alias_arg_str.split(" ") + args
            # Or ignore aliases, and this non-existent command.
            else:
                return

        # Legacy / Backwards compat, remap alternative sub-command args.
        args = getattr(handler, "remap_subcommands", list)(args)

        # check for private channel usage, only limited commands can be used in DM.
        if isinstance(message.channel, discord.abc.PrivateChannel):
            if not (
                message.author.id == self.config.owner_id
                and getattr(handler, "cmd_in_dm", False)
            ):
                await self.safe_send_message(
                    message.channel,
                    ErrorResponse(
                        _D("You cannot use this bot in private messages.", None)
                    ),
                )
                return

        # Make sure we only listen in guild channels we are bound to.
        # Unless unbound servers are allowed in addition to bound ones.
        if (
            self.config.bound_channels
            and message.guild
            and message.channel.id not in self.config.bound_channels
        ):
            log.debug(
                "MusicBot has bound channel config and caller channel is not in bound channels."
            )
            if self.config.unbound_servers:
                if any(
                    c.id in self.config.bound_channels for c in message.guild.channels
                ):
                    log.debug(
                        "Caller server has a bound channel, caller channel ignored."
                    )
                    return
                log.debug("Caller server has no bound channel, caller allowed.")
            else:
                log.debug(
                    "Unbound channel (%s) in server:  %s",
                    message.channel,
                    message.guild,
                )
                return

        # check for user id or name in blacklist.
        if (
            getattr(self.config, "user_blocklist_enabled", True)
            and self.config.user_blocklist.is_blocked(message.author)
            and message.author.id != self.config.owner_id
        ):
            # TODO:  maybe add a config option to enable telling users they are blocked.
            log.warning(
                "User in block list: %(id)s/%(name)s  tried command: %(command)s",
                {"id": message.author.id, "name": message.author, "comand": command},
            )
            return

        # all command validation checks passed, log a successful message
        log.info(
            "Message from %(id)s/%(name)s: %(message)s",
            {
                "id": message.author.id,
                "name": message.author,
                "message": message_content.replace("\n", "\n... "),
            },
        )

        # Get user's musicbot permissions for use in later checks and commands.
        user_permissions = self.permissions.for_user(message.author)

        # Extract the function signature of the cmd_* command to assign proper values later.
        argspec = inspect.signature(handler)
        params = argspec.parameters.copy()
        response: Optional[MusicBotResponse] = None
        ssd = None
        if message.channel.guild:
            ssd = self.server_data[message.channel.guild.id]

        # Optional observer: capture failures are contained inside the helper.
        activity = None
        try:
            activity = begin_text(self, message, command)
        except Exception as exc:
            log.warning("Dashboard activity capture failed (%s)", type(exc).__name__)
        activity_ok = False
        # Check permissions, assign arguments, and process the command call.
        try:
            # check non-voice permission.
            if (
                user_permissions.ignore_non_voice
                and command in user_permissions.ignore_non_voice
            ):
                await self._check_ignore_non_voice(message)

            # Test for command permissions.
            sub_cmd = args[0] if len(args) else ""
            if (
                message.author.id != self.config.owner_id
                and not user_permissions.can_use_command(command, sub_cmd)
            ):
                raise exceptions.PermissionsError(
                    "This command is not allowed for your permissions group:  %(group)s",
                    fmt_args={"group": user_permissions.name},
                )

            # populate the requested command signature args.
            handler_kwargs: Dict[str, Any] = {}
            if params.pop("message", None):
                handler_kwargs["message"] = message

            if params.pop("channel", None):
                handler_kwargs["channel"] = message.channel

            if params.pop("author", None):
                handler_kwargs["author"] = message.author

            if params.pop("guild", None):
                handler_kwargs["guild"] = message.guild

            # this is the player-required arg, it prompts to be summoned if not already in voice.
            # or otherwise denies use if non-guild voice is used.
            if params.pop("player", None):
                # however, it needs a voice channel to connect to.
                if (
                    isinstance(message.author, discord.Member)
                    and message.guild
                    and message.author.voice
                    and message.author.voice.channel
                ):
                    handler_kwargs["player"] = await self.get_player(
                        message.author.voice.channel, create=user_permissions.summonplay
                    )
                else:
                    # TODO: enable ignore-non-voice commands to work here
                    # by looking for the first available VC if author has none.
                    raise exceptions.CommandError(
                        "This command requires you to be in a Voice channel."
                    )

            # this is the optional-player arg.
            if params.pop("_player", None):
                if message.guild:
                    handler_kwargs["_player"] = self.get_player_in(message.guild)
                else:
                    handler_kwargs["_player"] = None

            if params.pop("permissions", None):
                handler_kwargs["permissions"] = user_permissions

            # this arg only works in guilds.
            if params.pop("user_mentions", None):

                def member_or_user(
                    uid: int,
                ) -> Optional[Union[discord.Member, discord.User]]:
                    if message.guild:
                        m = message.guild.get_member(uid)
                        if m:
                            return m
                    return self.get_user(uid)

                handler_kwargs["user_mentions"] = []
                for um_id in message.raw_mentions:
                    m = member_or_user(um_id)
                    if m is not None:
                        handler_kwargs["user_mentions"].append(m)

            # this arg only works in guilds.
            if params.pop("channel_mentions", None):
                if message.guild:
                    handler_kwargs["channel_mentions"] = list(
                        map(message.guild.get_channel, message.raw_channel_mentions)
                    )
                else:
                    handler_kwargs["channel_mentions"] = []

            if params.pop("voice_channel", None):
                if message.guild:
                    handler_kwargs["voice_channel"] = (
                        message.guild.me.voice.channel
                        if message.guild.me.voice
                        else None
                    )
                else:
                    handler_kwargs["voice_channel"] = None

            if params.pop("ssd_", None):
                handler_kwargs["ssd_"] = ssd

            if params.pop("leftover_args", None):
                handler_kwargs["leftover_args"] = args

            # special case to auto populate "song_url" with attachment url.
            if params.get("song_url", None) and message.attachments and not args:
                params.pop("song_url")
                handler_kwargs["song_url"] = message.attachments[0].url

            for key, param in list(params.items()):
                # parse (*args) as a list of args
                if param.kind == param.VAR_POSITIONAL:
                    handler_kwargs[key] = args
                    params.pop(key)
                    continue

                # parse (*, args) as args rejoined as a string
                # multiple of these arguments will have the same value
                if param.kind == param.KEYWORD_ONLY and param.default == param.empty:
                    handler_kwargs[key] = " ".join(args)
                    params.pop(key)
                    continue

                # Ignore keyword args with default values when the command had no arguments
                if not args and param.default is not param.empty:
                    params.pop(key)
                    continue

                # Assign given values to positional arguments
                if args:
                    arg_value = args.pop(0)
                    handler_kwargs[key] = arg_value
                    params.pop(key)

            # Invalid usage, return docstring
            if params:
                log.debug(
                    "Invalid command usage, missing values for params: %(params)r",
                    {"params": params},
                )
                response = await self.cmd_help(
                    ssd, message, message.channel.guild, command
                )
                if response:
                    response.reply_to = message
                    await self.safe_send_message(message.channel, response)
                return

            response = await handler(**handler_kwargs)
            activity_ok = not isinstance(response, ErrorResponse)
            if response and isinstance(response, MusicBotResponse):
                # Set a default response title if none is set.
                if not response.title:
                    response.title = _D("**Command:** %(name)s", ssd) % {
                        "name": command
                    }

                # Determine if the response goes to a calling channel or a DM.
                send_kwargs: Dict[str, Any] = {}
                send_to = message.channel
                if response.send_to:
                    send_to = response.send_to
                    response.sent_from = message.channel

                # always reply to the caller, no reason not to.
                response.reply_to = message

                await self.safe_send_message(send_to, response, **send_kwargs)

        except (
            exceptions.CommandError,
            exceptions.HelpfulError,
            exceptions.ExtractionError,
            exceptions.MusicbotException,
        ) as e:
            log.error(
                "Error in %(command)s: %(err_name)s: %(err_text)s",
                {
                    "command": command,
                    "err_name": e.__class__.__name__,
                    "err_text": _L(e.message) % e.fmt_args,
                },
                exc_info=True,
            )
            er = ErrorResponse(
                _D(e.message, ssd) % e.fmt_args,
                codeblock="text",
                title="Error",
                reply_to=message,
            )
            await self.safe_send_message(message.channel, er)

        # raise custom signals for shutdown and restart.
        except exceptions.Signal:
            raise

        # Catch everything else to keep bugs from bringing down the bot...
        except Exception:  # pylint: disable=broad-exception-caught
            log.error(
                "Exception while handling command: %(command)s",
                {"command": command},
                exc_info=self.config.debug_mode,
            )
            if self.config.debug_mode:
                er = ErrorResponse(
                    traceback.format_exc(),
                    codeblock="text",
                    title=_D("Exception Error", ssd),
                    reply_to=message,
                )
                await self.safe_send_message(message.channel, er)

        finally:
            try:
                finish_activity(activity, activity_ok)
            except Exception as exc:
                log.warning("Dashboard activity recording failed (%s)", type(exc).__name__)
            if self.config.delete_invoking:
                self.create_task(
                    self._wait_delete_msg(message, self.config.delete_delay_short)
                )

    async def gen_cmd_help(
        self, cmd_name: str, guild: Optional[discord.Guild], for_md: bool = False
    ) -> str:
        """
        Generates help for the given command from documentation in code.

        :param: cmd_name:  The command to get help for.
        :param: guild:  Guild where the call comes from.
        :param: for_md:  If true, output as "markdown" for Github Pages.
        """
        cmd = getattr(self, f"cmd_{cmd_name}", None)
        if not cmd:
            log.debug("Cannot generate help for missing command:  %s", cmd_name)
            return ""

        if not hasattr(cmd, "help_usage") or not hasattr(cmd, "help_desc"):
            log.critical("Missing help data for command:  %s", cmd_name)

        cmd_usage = getattr(cmd, "help_usage", [])
        cmd_desc = getattr(cmd, "help_desc", "")
        emoji_prefix = False
        ssd = None
        if guild:
            ssd = self.server_data[guild.id]
            prefix_l = ssd.command_prefix
        else:
            prefix_l = self.config.command_prefix
        # Its OK to skip unicode emoji here, they render correctly inside of code boxes.
        emoji_regex = re.compile(r"^(<a?:.+:\d+>|:.+:)$")
        prefix_note = ""
        if emoji_regex.match(prefix_l):
            emoji_prefix = True
            prefix_note = _D(
                "**Example with prefix:**\n%(prefix)s`%(command)s ...`\n",
                ssd,
            ) % {"prefix": prefix_l, "command": cmd_name}

        desc = _D(cmd_desc, ssd) or _D("No description given.\n", ssd)
        if desc[-1] != "\n":
            desc += "\n"
        usage = _D("No usage given.", ssd)
        if cmd_usage and isinstance(cmd_usage, list):
            cases = []
            for case in cmd_usage:
                if "\n" in case:
                    bits = case.split("\n", maxsplit=1)
                    example = bits[0]
                    text = ""
                    if len(bits) > 1 and bits[1]:
                        text = "\n"
                        text += _D(bits[1], ssd)
                    cases.append(f"{example}{text}")
                else:
                    cases.append(case)
            usage = "\n".join(cases)
            if emoji_prefix:
                usage = usage.replace("{prefix}", "")
            else:
                usage = usage.replace("{prefix}", prefix_l)

        if for_md:
            usage = usage.replace(prefix_l, "")
            # usage = usage.replace("\n", "<br>\n")
            desc = desc.replace("\n", "<br>\n")
            return (
                "<strong>Example usage:</strong><br>  \n"
                "{%% highlight text %%}\n"
                "%(usage)s\n"
                "{%% endhighlight %%}\n"
                "<strong>Description:</strong><br>  \n"
                "%(desc)s"
            ) % {"usage": usage, "desc": desc}

        return _D(
            "**Example usage:**\n"
            "```%(usage)s```\n"
            "%(prefix_note)s"
            "**Description:**\n"
            "%(desc)s",
            ssd,
        ) % {"usage": usage, "prefix_note": prefix_note, "desc": desc}

    async def gen_cmd_list(
        self, message: discord.Message, list_all_cmds: bool = False
    ) -> List[str]:
        """
        Return a list of valid command names, without prefix, for the given message author.
        Commands marked with @dev_cmd are never included.

        Param `list_all_cmds` set True will list commands regardless of permission restrictions.
        """
        commands = []
        for att in dir(self):
            # This will always return at least cmd_help, since they needed perms to run this command
            if att.startswith("cmd_") and not hasattr(getattr(self, att), "dev_cmd"):
                user_permissions = self.permissions.for_user(message.author)
                command_name = att.replace("cmd_", "").lower()
                whitelist = user_permissions.command_whitelist
                blacklist = user_permissions.command_blacklist
                if list_all_cmds:
                    commands.append(command_name)

                elif blacklist and command_name in blacklist:
                    pass

                elif whitelist and command_name not in whitelist:
                    pass

                else:
                    commands.append(command_name)
        return commands

    async def on_inactivity_timeout_expired(
        self, voice_channel: VoiceableChannel
    ) -> None:
        """
        A generic event called by MusicBot when configured channel or player
        activity timers reach their end.
        """
        guild = voice_channel.guild

        if isinstance(voice_channel, (discord.VoiceChannel, discord.StageChannel)):
            ssd = self.server_data[guild.id]
            last_np_msg = ssd.last_np_msg
            if last_np_msg is not None and last_np_msg.channel:
                channel = last_np_msg.channel
                r = Response(
                    _D("Leaving voice channel %(channel)s due to inactivity.", ssd)
                    % {"channel": voice_channel.name},
                )
                await self.safe_send_message(channel, r)

            log.info(
                "Leaving voice channel %s in %s due to inactivity.",
                voice_channel.name,
                voice_channel.guild,
            )
            await self.disconnect_voice_client(guild)

    async def on_connect(self) -> None:
        """Event called by discord.py when the Client has connected to the API."""
        if self.init_ok:
            log.info("MusicBot has become connected.")

    async def on_disconnect(self) -> None:
        """Event called by discord.py any time bot is disconnected, or fails to connect."""
        log.info("MusicBot has become disconnected.")
        voice_recovery_policy(self).gateway_lost()

    async def on_socket_event_type(self, event_type: str) -> None:
        """Event called by discord.py on any socket event."""
        log.everything(  # type: ignore[attr-defined]
            "Got a Socket Event:  %s", event_type
        )

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        """
        Event called by discord.py when a VoiceClient changes state in any way.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_voice_state_update
        """
        if not self.init_ok:
            if self.config.debug_mode:
                log.warning(
                    "VoiceState updated before on_ready finished"
                )  # TODO: remove after coverage testing
            return  # Ignore stuff before ready

        guild = member.guild
        follow_user = self.server_data[guild.id].follow_user

        if self.config.leave_inactive_channel and not follow_user:
            event = self.server_data[guild.id].get_event("inactive_vc_timer")

            if before.channel and self.user in before.channel.members:
                if str(before.channel.id) in str(self.config.autojoin_channels):
                    log.info(
                        "Ignoring %s in %s as it is a bound voice channel.",
                        before.channel.name,
                        before.channel.guild,
                    )

                elif is_empty_voice_channel(
                    before.channel, include_bots=self.config.bot_exception_ids
                ):
                    log.info(
                        "%s has been detected as empty. Handling timeouts.",
                        before.channel.name,
                    )
                    self.create_task(
                        self.handle_vc_inactivity(guild), name="MB_HandleInactiveVC"
                    )
            elif after.channel and member != self.user:
                if self.user in after.channel.members:
                    if event.is_active():
                        # Added to not spam the console with the message for every person that joins
                        log.info(
                            "A user joined %s, cancelling timer.",
                            after.channel.name,
                        )
                    event.set()

            if (
                member == self.user and before.channel and after.channel
            ):  # bot got moved from channel to channel
                # if not any(not user.bot for user in after.channel.members):
                if is_empty_voice_channel(
                    after.channel, include_bots=self.config.bot_exception_ids
                ):
                    log.info(
                        "The bot got moved and the voice channel %s is empty. Handling timeouts.",
                        after.channel.name,
                    )
                    self.create_task(
                        self.handle_vc_inactivity(guild), name="MB_HandleInactiveVC"
                    )
                else:
                    if event.is_active():
                        log.info(
                            "The bot got moved and the voice channel %s is not empty.",
                            after.channel.name,
                        )
                        event.set()

        # Voice state updates for bot itself.
        if member == self.user:
            # check if bot was disconnected from a voice channel
            if not after.channel and before.channel and not self.network_outage:
                if await self._handle_api_disconnect(before):
                    return

            # if the bot was moved to a stage channel, request speaker.
            # similarly, make the bot request speaker when suppressed.
            if (
                after.channel != before.channel
                and after.suppress
                and isinstance(after.channel, discord.StageChannel)
            ) or (
                after.channel == before.channel
                and after.suppress
                and before.suppress
                and after.requested_to_speak_at is None
                and isinstance(after.channel, discord.StageChannel)
            ):
                try:
                    log.info(
                        "MusicBot is requesting to speak in channel: %s",
                        after.channel.name,
                    )
                    # this has the same effect as edit(suppress=False)
                    await after.channel.guild.me.request_to_speak()
                except discord.Forbidden:
                    log.exception("MusicBot does not have permission to speak.")
                except (discord.HTTPException, discord.ClientException):
                    log.exception("MusicBot could not request to speak.")

        if before.channel:
            player = self.get_player_in(before.channel.guild)
            if player and not follow_user:
                await self._handle_guild_auto_pause(player)
        if after.channel:
            player = self.get_player_in(after.channel.guild)
            if player and not follow_user:
                await self._handle_guild_auto_pause(player)

        if follow_user and member.id == follow_user.id:
            # follow-user has left the server voice channels.
            if after.channel is None:
                log.debug("No longer following user %s", member)
                self.server_data[member.guild.id].follow_user = None
                if player and not self.server_data[member.guild.id].auto_join_channel:
                    await self._handle_guild_auto_pause(player)
                if player and self.server_data[member.guild.id].auto_join_channel:
                    if (
                        player.voice_client.channel
                        != self.server_data[member.guild.id].auto_join_channel
                    ):
                        # move_to does not support setting deafen flags nor keep
                        # the flags set from initial connection.
                        # await player.voice_client.move_to(
                        #     self.server_data[member.guild.id].auto_join_channel
                        # )
                        await member.guild.change_voice_state(
                            channel=self.server_data[member.guild.id].auto_join_channel,
                            self_deaf=self.config.self_deafen,
                        )

            # follow-user has moved to a new channel.
            elif before.channel != after.channel and player:
                log.debug(
                    "Following user `%(user)s` to channel:  %(channel)s",
                    {"user": member, "channel": after.channel},
                )
                if player.is_playing:
                    player.pause()
                # using move_to does not respect the self-deafen flags from connect
                # nor does it allow us to set them...
                # await player.voice_client.move_to(after.channel)
                await member.guild.change_voice_state(
                    channel=after.channel,
                    self_deaf=self.config.self_deafen,
                )
                if player.is_paused:
                    player.resume()

    async def _handle_api_disconnect(self, before: discord.VoiceState) -> bool:
        """Keep the current track and queue safe on unexpected voice exits.

        Code 1000 and channel=None are ambiguous and never authorize
        automatic rejoining. Only recent gateway loss plus 1006 does.
        """
        if not before.channel:
            return False

        guild = self.get_guild(before.channel.guild.id)
        if guild is None or guild.id not in self.players:
            return False

        voice = guild.voice_client if isinstance(
            guild.voice_client, discord.VoiceClient) else None
        if voice is not None and voice.is_connected():
            return False

        policy = voice_recovery_policy(self)
        if not policy.begin_handling(guild.id):
            return True
        try:
            if await wait_for_voice_client_reconnect(guild, policy):
                if not policy.context(guild.id)["explicit_manual"]:
                    log.info(
                        "voice_disconnect_superseded_by_reconnect guild_id=%s channel_id=%s",
                        guild.id, before.channel.id,
                    )
                return True

            voice = guild.voice_client if isinstance(
                guild.voice_client, discord.VoiceClient) else None
            if voice is not None and voice.is_connected():
                return False
            connection = getattr(voice, "_connection", None)
            ws = getattr(connection, "ws", None)
            close_code = getattr(ws, "_close_code", None)
            state = getattr(connection, "state", None)

            try:
                saved = await preserve_voice_queue(self, guild)
            except Exception as exc:
                saved = False
                log.warning("voice queue snapshot failed: guild_id=%s type=%s",
                            guild.id, type(exc).__name__)

            # Explicit user disconnect may have arrived while the disk write
            # was in flight. Never recreate a retry after that newer action.
            context = policy.context(guild.id)
            if context["explicit_manual"]:
                return True

            incident = policy.begin_incident(
                guild.id, before.channel.id, voice_close_code=close_code,
                queue_saved=saved,
            )
            context.update({
                "guild_id": guild.id, "channel_id": before.channel.id,
                "voice_close_code": close_code,
                "voice_state": getattr(state, "name", None),
                "queue_saved": saved,
                "auto_rejoin": bool(incident and incident.auto_allowed),
            })
            log.info("voice_disconnect_context %s", json.dumps(context, sort_keys=True))
            # Snapshot is durable before existing kill() clears the playlist.
            await self.disconnect_voice_client(guild, manual=False)
            if (incident is not None and incident.auto_allowed
                    and not self.network_outage and not self.logout_called):
                start_voice_recovery(self, policy, incident, log)
            return True
        finally:
            policy.end_handling(guild.id)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """
        Event called by discord.py when the bot joins a new guild.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_join
        """
        log.info("Bot has been added to guild: %s", guild.name)

        # Leave guilds if the owner is not a member and configured to do so.
        if self.config.leavenonowners:
            # Get the owner so we can notify them of the leave via DM.
            owner = self._get_owner_member()
            if owner:
                # check for the owner in the guild.
                check = guild.get_member(owner.id)
                if check is None:
                    await guild.leave()
                    log.info(
                        "Left guild '%s' due to bot owner not found.",
                        guild.name,
                    )
                    await self.safe_send_message(
                        owner,
                        Response(
                            _D(
                                "Left `%(guild)s` due to bot owner not being found in it.",
                                None,
                            ),
                            fmt_args={"guild": guild.name},
                        ),
                    )

        log.debug("Creating data folder for guild %s", guild.id)
        self.config.data_path.joinpath(str(guild.id)).mkdir(exist_ok=True)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        """
        Event called by discord.py when the bot is removed from a guild or a guild is deleted.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_remove
        """
        log.info("Bot has been removed from guild: %s", guild.name)
        log.debug("Updated guild list:")
        for s in self.guilds:
            log.debug(" - %s", s.name)

        if guild.id in self.players:
            self.players.pop(guild.id).kill()

    async def on_guild_available(self, guild: discord.Guild) -> None:
        """
        Event called by discord.py when a guild becomes available.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_available
        """
        if not self.init_ok:
            return  # Ignore pre-ready events

        log.info('Guild "%s" has become available.', guild.name)

        player = self.get_player_in(guild)

        if player and player.is_paused and player.guild_or_net_unavailable:
            log.debug(
                'Resuming player in "%s" due to availability.',
                guild.name,
            )
            player.guild_or_net_unavailable = False
            player.resume()

        if player:
            player.guild_or_net_unavailable = False

    async def on_guild_unavailable(self, guild: discord.Guild) -> None:
        """
        Event called by discord.py when Discord API says a guild is unavailable.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_unavailable
        """
        if not self.init_ok:
            return  # Ignore pre-ready events.

        log.info('Guild "%s" has become unavailable.', guild.name)

        player = self.get_player_in(guild)

        if player and player.is_playing:
            log.debug(
                'Pausing player in "%s" due to unavailability.',
                guild.name,
            )
            player.pause()

        if player:
            player.guild_or_net_unavailable = True

    async def on_guild_update(
        self, before: discord.Guild, after: discord.Guild
    ) -> None:
        """
        Event called by discord.py when guild properties are updated.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_update
        """
        if log.getEffectiveLevel() <= logging.EVERYTHING:  # type: ignore[attr-defined]
            log.info("Guild update for:  %s", before)
            for name in set(getattr(before, "__slotnames__")):
                a_val = getattr(after, name, None)
                b_val = getattr(before, name, None)
                if b_val != a_val:
                    log.everything(  # type: ignore[attr-defined]
                        "Guild attribute %(attr)s is now: %(new)s  -- Was: %(old)s",
                        {"attr": name, "new": a_val, "old": b_val},
                    )

    async def on_guild_channel_update(
        self, before: GuildMessageableChannels, after: GuildMessageableChannels
    ) -> None:
        """
        Event called by discord.py when a guild channel is updated.
        https://discordpy.readthedocs.io/en/stable/api.html#discord.on_guild_channel_update
        """
        # This allows us to log when certain channel properties are changed.
        # Mostly for information sake at current.
        changes = ""
        if before.name != after.name:
            changes += f" name = {after.name}"
        if isinstance(
            before, (discord.VoiceChannel, discord.StageChannel)
        ) and isinstance(after, (discord.VoiceChannel, discord.StageChannel)):
            # Splitting hairs, but we could pause playback here until voice update later.
            if before.rtc_region != after.rtc_region:
                changes += f" voice-region = {after.rtc_region}"
            if before.bitrate != after.bitrate:
                changes += f" bitrate = {after.bitrate}"

                # if we have a player playing we should update bitrate.
                player = self.get_player_in(after.guild)
                if player and player.is_playing and player.current_entry:
                    # Set current playback progress and restart playback.
                    entry = player.current_entry
                    if isinstance(entry, (URLPlaylistEntry, LocalFilePlaylistEntry)):
                        entry.set_start_time(player.progress)
                    player.playlist.insert_entry_at_index(0, entry)

                    # handle history playlist updates.
                    if (
                        self.config.enable_queue_history_global
                        or self.config.enable_queue_history_guilds
                    ):
                        self.server_data[after.guild.id].current_playing_url = ""

                    player.skip()

            if before.user_limit != after.user_limit:
                changes += f" user-limit = {after.user_limit}"
        # The chat delay is not currently respected by MusicBot. Is this a problem?
        if before.slowmode_delay != after.slowmode_delay:
            changes += f" slowmode = {after.slowmode_delay}"

        if changes:
            log.info(
                "Channel update for:  %(channel)s  --  %(changes)s",
                {"channel": before, "changes": changes},
            )
