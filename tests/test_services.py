"""Unit tests for musicbot.services (PlaybackService, QueueService, VoiceService)."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from musicbot import exceptions
from musicbot.services import PlaybackService, QueueService, VoiceService


class FakePlaylist:
    def __init__(self, items):
        self.entries = list(items)

    def shuffle(self):
        self.entries.reverse()

    def delete_entry_at_index(self, idx):
        return self.entries.pop(idx)

    def insert_entry_at_index(self, idx, entry):
        self.entries.insert(idx, entry)

    def clear(self):
        self.entries.clear()


class ServicesTests(unittest.TestCase):
    def _player(self, entries=("a", "b", "c")):
        return SimpleNamespace(
            is_playing=True,
            is_paused=False,
            is_stopped=False,
            volume=0.5,
            repeatsong=False,
            loopqueue=False,
            current_entry=SimpleNamespace(title="now"),
            playlist=FakePlaylist(entries),
            pause=MagicMock(),
            resume=MagicMock(),
            play=MagicMock(),
            skip=MagicMock(),
            progress=10.0,
            voice_client=SimpleNamespace(channel=SimpleNamespace(id=99, name="Voice")),
        )

    def test_repeat_off_clears_both_flags_when_both_active(self):
        svc = PlaybackService()
        player = self._player()
        player.repeatsong = True
        player.loopqueue = True
        res = svc.apply_repeat_option(player, "off")
        self.assertEqual(res.action, "cleared_both")
        self.assertFalse(player.repeatsong)
        self.assertFalse(player.loopqueue)

    def test_repeat_toggle_cycle_and_errors(self):
        svc = PlaybackService()
        player = self._player()
        self.assertEqual(svc.apply_repeat_option(player, "").action, "toggle_song_on")
        self.assertTrue(player.repeatsong)
        self.assertEqual(svc.apply_repeat_option(player, "").action, "loop_all_on")
        self.assertFalse(player.repeatsong)
        self.assertTrue(player.loopqueue)
        self.assertEqual(svc.apply_repeat_option(player, "").action, "loop_all_off")
        self.assertFalse(player.loopqueue)
        with self.assertRaises(exceptions.CommandError):
            svc.apply_repeat_option(player, "off")
        with self.assertRaises(exceptions.CommandError):
            svc.apply_repeat_option(player, "invalid")

    def test_pause_resume_and_volume(self):
        svc = PlaybackService()
        player = self._player()
        self.assertTrue(svc.pause(player))
        player.pause.assert_called_once()
        player.is_playing = False
        self.assertFalse(svc.pause(player))

        player.is_paused = True
        self.assertEqual(svc.resume(player), "resumed")
        player.resume.assert_called_once()

        cfg = SimpleNamespace(use_opus_audio=False, use_opus_probe=False,
                              enable_queue_history_global=False, enable_queue_history_guilds=False)
        chg = svc.set_volume(player, "+10", config=cfg)
        self.assertEqual((chg.old_percent, chg.new_percent), (50, 60))
        self.assertAlmostEqual(player.volume, 0.6)
        with self.assertRaises(exceptions.CommandError):
            svc.set_volume(player, "150", config=cfg)

    def test_queue_service_move_shuffle_clear(self):
        svc = QueueService()
        player = self._player(["t1", "t2", "t3"])
        res = svc.move(player, 2, 0)
        self.assertEqual(res.entry, "t3")
        self.assertEqual(player.playlist.entries, ["t3", "t1", "t2"])
        with self.assertRaises(exceptions.CommandError):
            svc.move(player, 0, 5)
        self.assertEqual(svc.shuffle(player), 3)
        self.assertEqual(svc.clear(player), 3)
        self.assertEqual(player.playlist.entries, [])

    def test_voice_service_membership(self):
        svc = VoiceService()
        player = self._player()
        member_in = SimpleNamespace(voice=SimpleNamespace(channel=player.voice_client.channel))
        member_out = SimpleNamespace(voice=SimpleNamespace(channel=SimpleNamespace(id=1)))
        self.assertTrue(svc.is_member_in_bot_voice(player, member_in))
        self.assertFalse(svc.is_member_in_bot_voice(player, member_out))
