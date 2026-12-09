"""Structural regression tests for Milestone B command mixin extraction."""
import unittest

from musicbot.bot import MusicBot


class CommandsStructureTests(unittest.TestCase):
    EXPECTED_MODULES = {
        "cmd_play": "musicbot.commands.playback",
        "cmd_skip": "musicbot.commands.playback",
        "cmd_seek": "musicbot.commands.playback",
        "cmd_volume": "musicbot.commands.playback",
        "cmd_repeat": "musicbot.commands.playback",
        "cmd_search": "musicbot.commands.playback",
        "cmd_queue": "musicbot.commands.queue",
        "cmd_remove": "musicbot.commands.queue",
        "cmd_autoplaylist": "musicbot.commands.queue",
        "cmd_summon": "musicbot.commands.voice",
        "cmd_follow": "musicbot.commands.voice",
        "cmd_disconnect": "musicbot.commands.voice",
        "cmd_config": "musicbot.commands.admin",
        "cmd_setperms": "musicbot.commands.admin",
        "cmd_setcookies": "musicbot.commands.admin",
        "cmd_help": "musicbot.commands.info",
        "cmd_uptime": "musicbot.commands.info",
        "cmd_debug": "musicbot.commands.dev",
        "cmd_objgraph": "musicbot.commands.dev",
    }

    def test_all_59_commands_live_in_commands_package(self):
        cmd_names = sorted(
            name for name in dir(MusicBot)
            if name.startswith("cmd_") and callable(getattr(MusicBot, name))
        )
        self.assertEqual(len(cmd_names), 59)
        for name in cmd_names:
            mod = getattr(MusicBot, name).__module__
            self.assertTrue(
                mod.startswith("musicbot.commands."),
                f"{name} should live in musicbot.commands.*, got {mod}",
            )
        for name, expected_mod in self.EXPECTED_MODULES.items():
            self.assertEqual(getattr(MusicBot, name).__module__, expected_mod)
