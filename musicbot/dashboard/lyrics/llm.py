"""Optional LLM-first song metadata extractor for LRCLIB lyrics lookup."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit
import aiohttp

DEFAULT_ENV_FILE = "/musicbot/config/lyrics_llm.env"
DEFAULT_MODEL = ""
DEFAULT_TIMEOUT = 18.0
CACHE_LIMIT = 256
# A max_tokens=220 completion is a few KiB; never buffer an unbounded body.
MAX_RESPONSE_BYTES = 256 * 1024

_SYSTEM_PROMPT = (
    "You extract clean song metadata from YouTube or music titles for LRCLIB lyrics search. "
    "Return ONLY a valid JSON object with keys: "
    '"title" (core song title without MV/Official/Live/feat/language tags like (國)/(粵)/[OT:...]), '
    '"artist" (primary artist name), '
    '"alt_titles" (array of up to 2 alternative/original/English/Simplified titles), '
    '"alt_artists" (array of up to 2 alternative/bilingual artist names). '
    "No markdown fences, no explanation."
)

_env_cache = {"path": None, "mtime": None, "values": {}}
_result_cache: OrderedDict[tuple[str, str, str], dict | None] = OrderedDict()


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        if k:
            values[k] = v
    return values


def _load_config() -> dict[str, object]:
    env_path = Path(os.environ.get("MUSICBOT_LYRICS_LLM_ENV_FILE", DEFAULT_ENV_FILE))
    file_vals: dict[str, str] = {}
    try:
        st = env_path.stat()
        mtime = st.st_mtime
        if _env_cache["path"] == str(env_path) and _env_cache["mtime"] == mtime:
            file_vals = _env_cache["values"]
        else:
            file_vals = _parse_env_file(env_path)
            _env_cache["path"] = str(env_path)
            _env_cache["mtime"] = mtime
            _env_cache["values"] = file_vals
    except OSError:
        _env_cache["path"] = str(env_path)
        _env_cache["mtime"] = None
        _env_cache["values"] = {}

    def _get(name: str, default: str = "") -> str:
        val = file_vals.get(name)
        if val is not None and val != "":
            return val
        return os.environ.get(name, default).strip()

    url = _get("MUSICBOT_LYRICS_LLM_URL")
    model = _get("MUSICBOT_LYRICS_LLM_MODEL", DEFAULT_MODEL)
    api_key = _get("MUSICBOT_LYRICS_LLM_API_KEY")
    try:
        timeout = float(_get("MUSICBOT_LYRICS_LLM_TIMEOUT", str(DEFAULT_TIMEOUT)))
        if timeout <= 0 or timeout > 30:
            timeout = DEFAULT_TIMEOUT
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    return {"url": url, "model": model, "api_key": api_key, "timeout": timeout}


def _is_allowed_llm_url(url: str) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if scheme == "https":
        return True
    if scheme != "http":
        return False
    if host == "localhost" or host.endswith((".local", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def lyrics_llm_enabled() -> bool:
    cfg = _load_config()
    return bool(_is_allowed_llm_url(str(cfg["url"])) and cfg["model"])


def clear_llm_cache() -> None:
    _result_cache.clear()
    _env_cache["mtime"] = None


def _extract_json_object(text: str) -> dict | None:
    cleaned = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S | re.I).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S | re.I).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _clean_str_list(items, limit: int = 3) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            val = item.strip()[:160]
            if val and val not in out:
                out.append(val)
        if len(out) >= limit:
            break
    return out


async def extract_metadata_with_llm(raw_title: str, raw_artist: str = "") -> dict | None:
    cfg = _load_config()
    url = str(cfg["url"])
    model = str(cfg["model"])
    if not _is_allowed_llm_url(url) or not model:
        return None
    api_key = str(cfg["api_key"])
    timeout = float(cfg["timeout"])

    raw_title = str(raw_title or "").strip()[:300]
    raw_artist = str(raw_artist or "").strip()[:160]
    if not raw_title:
        return None

    cache_key = (raw_title, raw_artist, model)
    if cache_key in _result_cache:
        _result_cache.move_to_end(cache_key)
        return _result_cache[cache_key]

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 220,
        "enable_thinking": False,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"Title: {raw_title}\nArtist/Channel: {raw_artist}"},
        ],
    }

    parsed: dict | None = None
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
            trust_env=False,
        ) as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    return None
                body = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        return None
                data = json.loads(bytes(body))
        choices = data.get("choices") if isinstance(data, dict) else None
        if isinstance(choices, list) and choices:
            msg = choices[0].get("message") if isinstance(choices[0], dict) else None
            content = msg.get("content") if isinstance(msg, dict) else ""
            obj = _extract_json_object(content)
            if obj:
                title = str(obj.get("title") or "").strip()[:200]
                artist = str(obj.get("artist") or "").strip()[:160]
                if title:
                    parsed = {
                        "title": title,
                        "artist": artist,
                        "alt_titles": _clean_str_list(obj.get("alt_titles"), 3),
                        "alt_artists": _clean_str_list(obj.get("alt_artists"), 3),
                    }
    except (asyncio.TimeoutError, aiohttp.ClientError, ValueError, TypeError, KeyError, OSError):
        return None

    if parsed is not None:
        _result_cache[cache_key] = parsed
        _result_cache.move_to_end(cache_key)
        while len(_result_cache) > CACHE_LIMIT:
            _result_cache.popitem(last=False)
    return parsed
