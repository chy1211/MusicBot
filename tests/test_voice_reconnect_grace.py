import asyncio
import unittest
from enum import Enum
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from musicbot.bot import MusicBot
from musicbot.voice_recovery import VoiceRecoveryPolicy, wait_for_voice_client_reconnect


class _FakeFlowState(Enum):
    disconnected = 0
    set_guild_voice_state = 1
    connected = 8


class _FakeVoiceClient(discord.VoiceClient):
    def __init__(self, state_name="disconnected", connected=False, close_code=1000):
        self._connected = connected
        self._connection = SimpleNamespace(
            state=_FakeFlowState[state_name],
            ws=SimpleNamespace(_close_code=close_code),
        )

    def is_connected(self):
        return self._connected


class VoiceReconnectGraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_recovers_mid_handshake(self):
        policy = VoiceRecoveryPolicy()
        vc = _FakeVoiceClient("set_guild_voice_state", connected=False)
        guild = SimpleNamespace(id=101, voice_client=vc)

        async def _finish():
            await asyncio.sleep(0.03)
            vc._connection.state = _FakeFlowState.connected
            vc._connected = True

        t = asyncio.create_task(_finish())
        try:
            res = await wait_for_voice_client_reconnect(guild, policy, grace_seconds=0.5, poll_seconds=0.01)
        finally:
            await t
        self.assertTrue(res)

    async def test_wait_immediate_false_when_disconnected(self):
        policy = VoiceRecoveryPolicy()
        vc = _FakeVoiceClient("disconnected", connected=False)
        guild = SimpleNamespace(id=102, voice_client=vc)
        t0 = asyncio.get_running_loop().time()
        res = await wait_for_voice_client_reconnect(guild, policy, grace_seconds=2.0, poll_seconds=0.05)
        self.assertFalse(res)
        self.assertLess(asyncio.get_running_loop().time() - t0, 0.2)

    async def test_wait_early_exit_when_handshake_drops(self):
        policy = VoiceRecoveryPolicy()
        vc = _FakeVoiceClient("set_guild_voice_state", connected=False)
        guild = SimpleNamespace(id=103, voice_client=vc)

        async def _drop():
            await asyncio.sleep(0.03)
            vc._connection.state = _FakeFlowState.disconnected

        t = asyncio.create_task(_drop())
        t0 = asyncio.get_running_loop().time()
        try:
            res = await wait_for_voice_client_reconnect(guild, policy, grace_seconds=2.0, poll_seconds=0.01)
        finally:
            await t
        self.assertFalse(res)
        self.assertLess(asyncio.get_running_loop().time() - t0, 0.3)

    async def test_wait_timeout_returns_false(self):
        policy = VoiceRecoveryPolicy()
        vc = _FakeVoiceClient("set_guild_voice_state", connected=False)
        guild = SimpleNamespace(id=104, voice_client=vc)
        res = await wait_for_voice_client_reconnect(guild, policy, grace_seconds=0.05, poll_seconds=0.01)
        self.assertFalse(res)

    async def test_wait_manual_leave_supersedes(self):
        policy = VoiceRecoveryPolicy()
        vc = _FakeVoiceClient("set_guild_voice_state", connected=False)
        guild = SimpleNamespace(id=105, voice_client=vc)

        async def _leave():
            await asyncio.sleep(0.02)
            policy.manual_leave(105)

        t = asyncio.create_task(_leave())
        try:
            res = await wait_for_voice_client_reconnect(guild, policy, grace_seconds=1.0, poll_seconds=0.01)
        finally:
            await t
        self.assertTrue(res)

    async def test_handle_api_disconnect_skips_teardown_on_reconnect(self):
        vc = _FakeVoiceClient("set_guild_voice_state", connected=False)
        guild = SimpleNamespace(id=201, voice_client=vc)
        before = SimpleNamespace(channel=SimpleNamespace(id=301, guild=guild))
        bot = SimpleNamespace(
            players={201: object()}, network_outage=False, logout_called=False,
            get_guild=lambda gid: guild if gid == 201 else None,
            disconnect_voice_client=AsyncMock(),
        )
        with patch("musicbot.bot.wait_for_voice_client_reconnect", new=AsyncMock(return_value=True)), \
             patch("musicbot.bot.preserve_voice_queue", new=AsyncMock(return_value=True)) as ms:
            handled = await MusicBot._handle_api_disconnect(bot, before)
        self.assertTrue(handled)
        bot.disconnect_voice_client.assert_not_awaited()
        ms.assert_not_awaited()

    async def test_handle_api_disconnect_tears_down_on_kick(self):
        vc = _FakeVoiceClient("disconnected", connected=False, close_code=1000)
        guild = SimpleNamespace(id=202, voice_client=vc)
        before = SimpleNamespace(channel=SimpleNamespace(id=302, guild=guild))
        bot = SimpleNamespace(
            players={202: object()}, network_outage=False, logout_called=False,
            get_guild=lambda gid: guild if gid == 202 else None,
            disconnect_voice_client=AsyncMock(),
        )
        with patch("musicbot.bot.preserve_voice_queue", new=AsyncMock(return_value=True)) as ms, \
             patch("musicbot.bot.start_voice_recovery") as mr:
            handled = await MusicBot._handle_api_disconnect(bot, before)
        self.assertTrue(handled)
        ms.assert_awaited_once()
        bot.disconnect_voice_client.assert_awaited_once_with(guild, manual=False)
        mr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
