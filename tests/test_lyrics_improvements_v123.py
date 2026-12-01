import unittest
from unittest.mock import patch

from musicbot.zh_conv import to_simplified
from musicbot.web_dashboard_lyrics import LyricsClient, metadata, MATCH_STRATEGY_VERSION
from musicbot.web_dashboard_lyrics_alignment import official_candidate, similar


class LyricsImprovementsTests(unittest.IsolatedAsyncioTestCase):
    def test_trad_to_simp_conversion(self):
        self.assertEqual(to_simplified("愛的陷阱"), "爱的陷阱")
        self.assertEqual(to_simplified("溫室雜草"), "温室杂草")
        self.assertEqual(to_simplified("椅子樂團"), "椅子乐团")

    def test_bilingual_artist_splitting_and_title_guard(self):
        m1 = metadata("好樂團 GoodBand - 遊蕩的人 (Official Music Video)", "好樂團 GoodBand")
        self.assertEqual(m1["title"], "遊蕩的人")
        self.assertIn("好樂團", m1["artists"])
        self.assertIn("GoodBand", m1["artists"])

        m2 = metadata("溫蒂漫步 Wendy Wander - 我想和你一起 I Want To Be With You", "Wendy Wander溫蒂漫步")
        self.assertEqual(m2["title"], "我想和你一起")
        self.assertIn("溫蒂漫步", m2["artists"])
        self.assertIn("Wendy Wander", m2["artists"])

        m3 = metadata("deca joins | 浴室 Bathroom", "deca joins")
        self.assertEqual(m3["title"], "浴室")
        self.assertEqual(m3["artist"], "deca joins")

        m4 = metadata("海豚刑警 - 當ㄋ沉睡ㄉ時候告訴婐ㄋ夢到ㄌ婐", "イルカポリス 海豚刑警")
        self.assertEqual(m4["title"], "當ㄋ沉睡ㄉ時候告訴婐ㄋ夢到ㄌ婐")
        self.assertIn("海豚刑警", m4["artists"])

    def test_choose_matches_simplified_lrclib_for_traditional_query(self):
        candidates = [{
            "id": 99999,
            "trackName": "爱的陷阱",
            "artistName": "温蒂漫步",
            "duration": 240.0,
            "syncedLyrics": "[00:10.00] 掉进爱的陷阱\n[00:15.00] 无法自拔\n[00:20.00] 夜晚很长",
        }]
        chosen = LyricsClient._choose(candidates, "愛的陷阱", "溫蒂漫步", 240.0)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["id"], 99999)

    async def test_lookup_uses_simplified_fallback_when_traditional_empty(self):
        client = LyricsClient()
        calls = []

        async def fake_request(session, path, params):
            calls.append((path, dict(params)))
            if params.get("track_name") == "爱的陷阱":
                return [{
                    "id": 12345,
                    "trackName": "爱的陷阱",
                    "artistName": "温蒂漫步",
                    "duration": 240.0,
                    "syncedLyrics": "[00:10.00] 掉进爱的陷阱\n[00:15.00] 无法自拔",
                }]
            return []

        with patch.object(client, "_request", side_effect=fake_request):
            res = await client.lookup("愛的陷阱", "溫蒂漫步", 240.0)
        self.assertEqual(res["status"], "synced")
        self.assertEqual(res["lrclib_record_id"], 12345)
        self.assertEqual(res["match_strategy_version"], MATCH_STRATEGY_VERSION)
        self.assertTrue(any(p.get("track_name") == "爱的陷阱" for _, p in calls))

    def test_alignment_official_candidate_bilingual_topic_and_tolerance(self):
        rows = [{
            "channel": "溫蒂漫步 - Topic",
            "title": "我想和你一起",
            "duration": 253.0,
            "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        }]
        row = official_candidate(rows, "我想和你一起", "溫蒂漫步 Wendy Wander", 249.0)
        self.assertIsNotNone(row)
        self.assertEqual(row["channel"], "溫蒂漫步 - Topic")
        self.assertGreaterEqual(similar("溫室雜草", "温室杂草"), 0.99)
