"""Unit tests for musicbot.dashboard.bot_facade.BotFacade and package exports."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import musicbot.dashboard as dashboard_pkg
from musicbot.dashboard import (
    APIError,
    BotFacade,
    CONFIRMED_ENTRY_CHECK,
    Dashboard,
    DashboardConfig,
    summon_dashboard_url,
)


class BotFacadeTests(unittest.IsolatedAsyncioTestCase):
    def _make_bot(self, *, ready=True, init_ok=True, logout_called=False):
        bot = MagicMock()
        bot.is_ready.return_value = ready
        bot.init_ok = init_ok
        bot.logout_called = logout_called
        bot.config = SimpleNamespace(default_volume=0.15)
        bot.permissions = SimpleNamespace(for_user=MagicMock())
        bot.downloader = MagicMock()
        bot.server_data = {}
        bot.guilds = [SimpleNamespace(id=123)]
        bot.get_guild.return_value = bot.guilds[0]
        bot.get_player_in.return_value = "player-1"
        bot.get_player = AsyncMock(return_value="player-2")
        bot.serialize_queue = AsyncMock(return_value=None)
        bot.safe_send_message = AsyncMock(return_value=None)
        bot.cmd_play = AsyncMock(return_value="ok")
        bot.cmd_skip = AsyncMock(return_value="ok")
        bot.cmd_seek = AsyncMock(return_value="ok")
        bot.cmd_volume = AsyncMock(return_value="ok")
        bot.cmd_repeat = AsyncMock(return_value="ok")
        bot.cmd_remove = AsyncMock(return_value="ok")
        return bot

    def test_package_exports(self):
        self.assertIs(dashboard_pkg.Dashboard, Dashboard)
        self.assertIs(dashboard_pkg.DashboardConfig, DashboardConfig)
        self.assertIs(dashboard_pkg.APIError, APIError)
        self.assertIs(dashboard_pkg.BotFacade, BotFacade)
        self.assertIs(dashboard_pkg.CONFIRMED_ENTRY_CHECK, CONFIRMED_ENTRY_CHECK)
        self.assertTrue(callable(summon_dashboard_url))

    def test_availability_and_properties(self):
        bot = self._make_bot()
        facade = BotFacade(bot)
        self.assertIs(facade.raw, bot)
        self.assertTrue(facade.is_available())
        self.assertIs(facade.config, bot.config)
        self.assertIs(facade.permissions, bot.permissions)
        self.assertIs(facade.downloader, bot.downloader)
        self.assertIs(facade.server_data, bot.server_data)
        self.assertEqual(facade.guilds, bot.guilds)
        self.assertEqual(facade.get_guild(123), bot.guilds[0])
        self.assertEqual(facade.get_player_in(bot.guilds[0]), "player-1")

        bot.logout_called = True
        self.assertFalse(facade.is_available())

    async def test_async_delegations(self):
        bot = self._make_bot()
        facade = BotFacade(bot)
        self.assertEqual(await facade.get_player("ch", create=True), "player-2")
        bot.get_player.assert_awaited_once_with("ch", create=True)
        await facade.serialize_queue("g1")
        bot.serialize_queue.assert_awaited_once_with("g1")
        await facade.cmd_play("p", "ch", "a", [], "song")
        bot.cmd_play.assert_awaited_once()
        await facade.cmd_skip("p", "ch", "a", "m")
        bot.cmd_skip.assert_awaited_once()
