import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiohttp import web
from aiohttp.test_utils import TestServer

from musicbot.web_dashboard_lyrics import LyricsClient, MATCH_STRATEGY_VERSION, clean_metadata
from musicbot.web_dashboard_lyrics_llm import clear_llm_cache, extract_metadata_with_llm
from musicbot.web_dashboard_lyrics_alignment import AlignmentService, official_candidate
from musicbot.web_dashboard_lyrics_store import LyricsStore


class LyricsV124Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear_llm_cache()

    def test_strategy_version_and_lang_ot_strip(self):
        self.assertEqual(MATCH_STRATEGY_VERSION, 4)
        title, artist = clean_metadata("陳奕迅 Eason Chan《十年(國) [OT : 明年今日]》Official MV", "陳奕迅")
        self.assertEqual(title, "十年")
        self.assertIn("陳奕迅", artist)

    async def test_llm_first_extraction_and_think_strip(self):
        calls = []
        async def llm_handler(request):
            body = await request.json()
            calls.append((body.get("model"), request.headers.get("Authorization")))
            content = "<think>strip OT and lang tag</think>\n```json\n" + json.dumps({
                "title": "十年",
                "artist": "陳奕迅",
                "alt_titles": ["Ten Years"],
                "alt_artists": ["Eason Chan", "陈奕迅"],
            }, ensure_ascii=False) + "\n```"
            return web.json_response({"choices": [{"message": {"content": content}}]})

        async def lrclib_handler(request):
            if request.query.get("track_name") == "十年":
                return web.json_response([{
                    "id": 999,
                    "trackName": "十年",
                    "artistName": "陈奕迅",
                    "duration": 205,
                    "syncedLyrics": "[00:10.00] 如果那兩個字沒有顫抖",
                }])
            return web.json_response([])

        app = web.Application()
        app.router.add_post("/v1/chat/completions", llm_handler)
        app.router.add_get("/api/search", lrclib_handler)
        app.router.add_get("/api/get", lrclib_handler)

        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / "lyrics_llm.env"
            async with TestServer(app) as server:
                url = str(server.make_url("/v1/chat/completions"))
                env_file.write_text(
                    f"MUSICBOT_LYRICS_LLM_URL={url}\n"
                    "MUSICBOT_LYRICS_LLM_MODEL=gpt-4o-mini\n"
                    "MUSICBOT_LYRICS_LLM_API_KEY=test-key-123\n",
                    encoding="utf-8",
                )
                with patch.dict(os.environ, {"MUSICBOT_LYRICS_LLM_ENV_FILE": str(env_file)}, clear=False), \
                     patch("musicbot.web_dashboard_lyrics.LRCLIB_ROOT", str(server.make_url("/api"))):
                    client = LyricsClient()
                    client.MIN_INTERVAL = 0
                    res = await client.lookup("陳奕迅 Eason Chan《十年(國) [OT : 明年今日]》Official MV", "滾石唱片", 205)
                    self.assertEqual(res["status"], "synced")
                    self.assertEqual(res["title"], "十年")
                    self.assertEqual(calls, [("gpt-4o-mini", "Bearer test-key-123")])

    async def test_llm_failure_falls_back_gracefully(self):
        async def fail_handler(request):
            return web.Response(status=500, text="error")
        app = web.Application()
        app.router.add_post("/v1/chat/completions", fail_handler)
        async with TestServer(app) as server:
            with patch.dict(os.environ, {
                "MUSICBOT_LYRICS_LLM_ENV_FILE": "/nonexistent/lyrics_llm.env",
                "MUSICBOT_LYRICS_LLM_URL": str(server.make_url("/v1/chat/completions")),
                "MUSICBOT_LYRICS_LLM_MODEL": "gpt-4o-mini",
            }, clear=False):
                out = await extract_metadata_with_llm("美秀集團 - 愛情的大壞蛋", "美秀集團")
                self.assertIsNone(out)

    async def test_mv_alignment_triggers_on_large_trailing_gap_and_matches_topic(self):
        rows = [{
            "channel": "美秀集團 - Topic",
            "title": "愛情的大壞蛋",
            "duration": 188,
            "webpage_url": "https://www.youtube.com/watch?v=12345678901",
        }]
        picked = official_candidate(rows, "愛情的大壞蛋", "美秀集團", 252.0, last_lyric_time=182.42)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["duration"], 188)

        with tempfile.TemporaryDirectory() as td:
            store = LyricsStore(td)
            svc = AlignmentService(store)
            await store.put("mRma6NkHwWU", {"offset": 0.0, "source": "duration_assumed", "confidence": 0.25}, 3600, "analysis")
            entry = SimpleNamespace(url="https://www.youtube.com/watch?v=mRma6NkHwWU", duration=252.0, filename="")
            lyrics = {
                "title": "愛情的大壞蛋",
                "artist": "美秀集團",
                "duration": 252.0,
                "lines": [{"time": 11.97, "text": "a"}, {"time": 182.42, "text": "b"}],
            }
            bot = SimpleNamespace(downloader=None, config=SimpleNamespace(audio_cache_path=td))
            with patch.object(svc, "job", new=AsyncMock()):
                res = await svc.request(bot, entry, lyrics)
                self.assertEqual(res["source"], "uncertain")
                self.assertTrue(res["pending"])
                await svc.close()
