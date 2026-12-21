# Changelog

本檔記錄此專案的重要變更，格式參考 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)。
This file records notable changes, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [2.0.1] - 2026-12-22

### 安全性 / Security

- 收緊預設權限與破壞性指令防護：在 `config/example_permissions.ini` 的 `[Default]` 群組加入 `CommandBlacklist = restart shutdown blockuser blocksong setprefix language clean`，並為文字指令 `!restart`、`!shutdown`、`!blockuser`、`!blocksong` 加上 `@owner_only`。
  Harden default permissions by adding `CommandBlacklist = restart shutdown blockuser blocksong setprefix language clean` to `[Default]` in `config/example_permissions.ini` and decorating `!restart`, `!shutdown`, `!blockuser`, and `!blocksong` with `@owner_only`.
- 補齊 Slash 指令權限閘門：在 `SlashCommands.interaction_check()` 強制執行使用者封鎖名單、`BindToChannels` 與 `IgnoreNonVoice`（擁有者除外），並讓 `/restart` 通過擁有者檢查後才宣告重啟中。
  Enforce the user block list, `BindToChannels`, and `IgnoreNonVoice` in `SlashCommands.interaction_check()` (exempting the owner), and defer `/restart` status announcements until after the owner check passes.
- 強化 Dashboard 與容器安全：Owner 模式驗證 `Host` 標頭（預設允許 `localhost`、`127.0.0.1`、`::1` 與選用 `AllowedHosts`）以防止 DNS rebinding；Caddy 容器改為只傳入 `DASHBOARD_PUBLIC_URL`、不再繼承整份 `.env` 密鑰；公開歌詞 LLM 端點要求 `https://`（僅 loopback 與內網私有位址允許 `http://`）並限制回應上限 256 KiB；`sync_cookies.js` 改為精確比對網域並補上 `tools/package.json`；將 GitHub Actions Docker workflow 的 `packages: write` 限縮至發佈 job；預覽快取加入每人 10 筆上限。
  Harden dashboard and container defaults: validate the `Host` header in owner mode (`localhost`, `127.0.0.1`, `::1`, plus optional `AllowedHosts`) against DNS rebinding; pass only `DASHBOARD_PUBLIC_URL` instead of full `.env` secrets to the Caddy container; require `https://` for public lyrics LLM endpoints (allowing `http://` only for loopback/private networks) with a 256 KiB response cap; match cookie domains exactly in `sync_cookies.js` with `tools/package.json`; scope `packages: write` to the publish job in the Docker workflow; and add a per-user cap (10) on resolve/import preview caches.
- 更新 Python 相依最低版本：在 `requirements.txt` 加入 `aiohttp>=3.13.3`、移除不必要的 `pip` 相依，並維持 `discord.py==2.7.1`、`davey==0.1.7` 與相容之 `pynacl>=1.5.0,<1.6` 釘版；同步於安裝文件補充 `YTDLP_AUTO_UPDATE` 與 LLM 資料傳送說明，並標記過時的 `SessionSecret`／`SessionHours`。
  Raise minimum versions in `requirements.txt` (`aiohttp>=3.13.3`), drop `pip`, and keep `discord.py==2.7.1`, `davey==0.1.7`, and compatible `pynacl>=1.5.0,<1.6` pinned; document `YTDLP_AUTO_UPDATE` persistence/risks and LLM data sharing, and mark unused `SessionSecret`/`SessionHours` as deprecated.

### 修正 / Fixed

- 修正 `/resolve` 產生的播放清單匯入預覽未清除導致的記憶體洩漏、釋放未持有之 `lyrics_offset_locks`、以 `closing()` 確實關閉 `loudnorm_cache` SQLite 連線。
  Fix memory leaks by pruning `/resolve` import previews and unheld `lyrics_offset_locks`, and close `loudnorm_cache` SQLite connections deterministically with `closing()`.
- 修正 `EnableUserBlocklist = no` 在文字、Slash 與 Dashboard 三處未生效的問題，以及 `!blockuser add` 僅在擁有者已被封鎖時才拒絕的邏輯錯誤。
  Honor `EnableUserBlocklist` consistently across text, slash, and dashboard checks, and always reject blocking the bot owner in `!blockuser add`.
- 修正啟動時 Spotify 認證失敗以 `time.sleep(5)` 阻塞事件迴圈的問題（改為 `await asyncio.sleep(5)`）、保存訊號處理 task 參考避免被 GC、修正變數遮蔽與多餘區域變數，並修正行動版語言選單與側邊欄 `z-index` 層級。
  Replace blocking `time.sleep(5)` on Spotify init failure with `await asyncio.sleep(5)`, retain signal-handler task references against GC, clean up shadowed/unused locals and test temp-dir naming, and fix mobile sidebar and language dropdown `z-index` layering.

### 效能 / Performance

- `serialize_queue()` 改於背景執行緒以暫存檔＋`fsync`＋原子 `os.replace()` 寫入 `queue.json`，並在序列化時移除過期或已下載曲目的大型 `formats` 欄位；音訊快取清理改於背景執行緒執行。
  Write `queue.json` atomically off the event loop (temp file + `fsync` + `os.replace()`), strip expired/unneeded `formats` on serialization, and offload audio cache cleanup to a worker thread.
- 優化 Dashboard SSE 與設定檔 I/O：`GuildSettingsStore.read()` 加入 `(st_mtime_ns, st_size)` 快取、`control_capabilities()` 改為單次呼叫 `channel_for()`，並於同一個 tick 內共用 guild 層級的 listeners／activity／history 快照。
  Optimize dashboard SSE and settings I/O by caching `GuildSettingsStore.read()` on `(st_mtime_ns, st_size)`, deduplicating `channel_for()` in `control_capabilities()`, and sharing per-guild listeners/activity/history snapshots within each tick.
- 將網頁控制台與 PWA 版本識別碼同步升版至 `v2.0.1`（`musicbot-dashboard-v2.0.1`）。
  Bump web dashboard and PWA version identifiers to `v2.0.1` (`musicbot-dashboard-v2.0.1`).

## [2.0.0] - 2026-12-09

### 變更 / Changed

- 脫離原上游 Fork 成為獨立專案儲存庫，預設分支由 `dev` 切換為 `main`，並清除歷史二進位檔大幅縮減 Git 儲存庫體積（保留原 MIT 授權與對 `Just-Some-Bots/MusicBot` 的致謝）。
  Detach from the upstream fork into a standalone repository with `main` as the default branch and a clean Git history without legacy binary blobs (preserving the MIT license and attribution to `Just-Some-Bots/MusicBot`).
- 轉為 Docker-first 精簡結構：移除上游 Windows 二進位檔（`bin/ffmpeg.exe`、`bin/ffprobe.exe`）、11 支舊版裸機安裝／更新腳本、上游維護者設定（`CODEOWNERS`、`crowdin.yml` 等）、開發期過程筆記與未納入 CI 的舊輪次測試腳本；保留完整多語系 `i18n/` 與選用 LLM 歌詞抽取功能。
  Streamline to a Docker-first repository layout: remove bundled Windows binaries (`bin/ffmpeg.exe`, `bin/ffprobe.exe`), 11 legacy bare-metal install/update scripts, upstream-only repo configs (`CODEOWNERS`, `crowdin.yml`, etc.), historical scratch docs, and unreferenced legacy test scripts while preserving all `i18n/` locales and opt-in LLM lyrics extraction.
- 將網頁控制台與 PWA 版本識別碼同步升版至 `v2.0.0`（`musicbot-dashboard-v2.0.0`），並將 GitHub Actions CI／Docker 發佈流程對齊 `main` 分支。
  Bump web dashboard and PWA version identifiers to `v2.0.0` (`musicbot-dashboard-v2.0.0`) and align GitHub Actions CI and Docker publication workflows to the `main` branch.

## [1.3.0] - 2026-12-02

### 新增 / Added

- 內建零相依繁轉簡字表（`musicbot/zh_conv.py`，4,105 字對照），在 LRCLIB 搜尋與評分比對時自動執行繁簡回退，大幅提升華語歌曲命中率。
  Add a zero-dependency Traditional-to-Simplified Chinese mapping (`musicbot/zh_conv.py`, 4,105 characters) for automatic fallback queries and scoring against LRCLIB.
- 歌詞抽取支援選用 OpenAI 相容 LLM API（`musicbot/web_dashboard_lyrics_llm.py`）：透過環境變數或 `config/lyrics_llm.env` 設定 `MUSICBOT_LYRICS_LLM_URL`、`MUSICBOT_LYRICS_LLM_MODEL`（與選用 `MUSICBOT_LYRICS_LLM_API_KEY`、`MUSICBOT_LYRICS_LLM_TIMEOUT`）即可優先解析複雜標題、別名與雙語歌手；未設定或呼叫逾時時自動無縫退回既有的規則引擎。
  Add optional OpenAI-compatible LLM-first lyrics metadata extraction (`musicbot/web_dashboard_lyrics_llm.py`) configured via `MUSICBOT_LYRICS_LLM_URL` and `MUSICBOT_LYRICS_LLM_MODEL` (plus optional `MUSICBOT_LYRICS_LLM_API_KEY` / `MUSICBOT_LYRICS_LLM_TIMEOUT` or `config/lyrics_llm.env`), falling back seamlessly to regex heuristics when disabled or unavailable.

### 改善 / Improved

- 強化雙語歌手拆分與歌名清理：支援中英／日中混合歌手名稱拆解、修正 `title == artist` 與分隔符（`|`、`｜`、`-`）顛倒情況，並自動移除 `(國)`、`(粵)`、`[OT : ...]` 等標記；同步將 `MATCH_STRATEGY_VERSION` 升級至 `4`，讓舊快取自動重查。
  Improve bilingual artist splitting, swapped separator / duplicate title-artist handling, and language/OT tag stripping (`(國)`, `(粵)`, `[OT : ...]`); bump `MATCH_STRATEGY_VERSION` to `4` so older `not_found` cache entries re-evaluate automatically.
- 優化 MV 音訊對齊：優先配對 YouTube `Topic` 錄音室音軌再退 `official audio`，時長容差自 2 秒放寬至 5 秒，並支援雙語別名與繁簡比對；當歌詞最後一句距離影片總長超過 35 秒（如 MV 尾段片尾或大段空白）時不再跳過對齊。
  Improve MV audio alignment by preferring YouTube `Topic` studio tracks before `official audio`, widening duration tolerance to 5 seconds, supporting bilingual/Trad-Simp artist aliases, and triggering alignment when the final lyric line ends more than 35 seconds before the video duration.
- 新增 `v1.2.3`/`v1.2.4` 歌詞改善與 LLM 回退單元測試，並將網頁與 PWA 版本識別碼對齊升版至 `v1.3.0`。
  Add regression unit tests for lyrics matching, Trad->Simp fallback, MV alignment, and optional LLM extraction; align web dashboard and PWA version identifiers to `v1.3.0`.

## [1.2.3] - 2026-12-02

### 修正 / Fixed

- 修正語音 WebSocket 異常斷線（close code 1006）觸發 `discord.py` 自動重連時，`_handle_api_disconnect()` 搶先拆除播放器的競態問題：當連線狀態處於主動重連握手（`set_guild_voice_state`～`got_ip_discovery`）時，新增最多 10 秒寬限等待（每 0.25 秒檢查）；重連成功即維持原播放器無縫續播，逾時或被管理員踢出（狀態轉為 `disconnected`）則維持既有保守策略立即存檔退房、不自動重新加入。
  Prevent `_handle_api_disconnect()` from tearing down an active player while `discord.py` is mid-handshake reconnecting after an abnormal voice WebSocket closure (1006). Adds a bounded 10-second grace wait (polled every 0.25s) while the voice connection is in an active handshake state (`set_guild_voice_state` through `got_ip_discovery`), keeping playback alive if reconnect succeeds while still tearing down immediately without auto-rejoin on moderator kicks (`disconnected`) or timeouts.

### 改善 / Improved

- 新增語音重連寬限期單元測試（`tests/test_voice_reconnect_grace.py`），涵蓋握手中恢復、逾時退房、中途落回 `disconnected`、手動離開與管理員踢出等情境。
  Add unit tests (`tests/test_voice_reconnect_grace.py`) covering mid-handshake recovery, timeout teardown, early drop to `disconnected`, manual leave superseding, and moderator kicks.
- 更新 PWA 網頁版本識別碼至 `v1.2.3` 與對應回歸測試。
  Bump the web dashboard and PWA version identifier to `v1.2.3` and update regression tests.

## [1.2.2] - 2026-11-25

### 新增 / Added

- 網頁搜尋選歌支援快速入列（`MUSICBOT_FAST_SEARCH_ENQUEUE=1`）：保留原本的權限與時長檢查，點選合法非直播 YouTube 搜尋結果後立即加入佇列，下載與完整格式擷取改由背景子行程透過既有 `get_ready_future()` 機制銜接播放。
  Add fast enqueue for validated non-live YouTube search previews (`MUSICBOT_FAST_SEARCH_ENQUEUE=1`), preserving permission and duration checks while deferring full extraction and download to background workers via `get_ready_future()`.

### 改善 / Improved

- 補齊 `extract_public_playlist()` 的子行程隔離：啟用 `MUSICBOT_NATIVE_YTDLP_ISOLATION=1` 時，自動電台與公開播放清單擷取不再回落至主行程執行緒，避免主行程 GIL 爭用與 Gen-2 GC 造成語音卡頓。
  Route `extract_public_playlist()` through isolated extraction workers when `MUSICBOT_NATIVE_YTDLP_ISOLATION=1` is enabled, keeping radio/mix parsing off the main audio process.
- 背景工作子行程（原生 `yt-dlp`、網頁擷取池、歌詞對齊）啟動時自動套用較低 CPU（`nice +10`）與閒置 I/O（`ionice -c 3`）優先權，保護語音播放執行緒與 FFmpeg 資源。
  Lower CPU (`nice +10`) and I/O (`ionice -c 3`) priority in background worker processes (native `yt-dlp`, dashboard extraction pool, and lyrics alignment) to protect voice playback.
- 機器人首次啟動初始化完成後執行 `gc.collect()` 與 `gc.freeze()`，將啟動載入的常駐模組物件移出 Gen-2 GC 掃描清單，降低播放期間的 GC 暫停時間。
  Run `gc.collect()` and `gc.freeze()` once after initial startup completes to reduce Gen-2 GC pause duration during voice playback.
- 將前端 `resolution-status` 狀態輪詢間隔由 200ms（初始 100ms）調整為 1000ms（初始 500ms），減少擷取等待期間的多餘 HTTP 請求。
  Reduce frontend `resolution-status` polling frequency from 200ms (100ms initial) to 1000ms (500ms initial).
- 更新 PWA 網頁版本識別碼至 `v1.2.2` 與對應回歸測試。
  Bump the web dashboard and PWA version identifier to `v1.2.2` and update regression tests.

## [1.2.1] - 2026-11-16

### 改善 / Improved

- 歌詞查詢可正確辨識 `【歌手】歌名` 及含日文、英文等多語系的曲名，並避免將 THE FIRST TAKE、Nightcore、Karaoke 等特殊錄音版本誤配成一般版本。
  Improve lyrics matching for bracketed artist prefixes and multilingual titles, while distinguishing live, nightcore, karaoke and other alternate editions.
- 在不同 Discord 伺服器與歌曲間分開保存手動選用的 LRCLIB 歌詞版本與偏移量；切換歌詞版本時重設前一版本的時間校正，不會互相影響。
  Persist manually selected LRCLIB lyric editions and timing offsets per Discord guild and track, resetting stale offsets when editions change.
- 補充音訊對齊失敗及低信心的診斷原因，保留既有匹配門檻，避免把沒有實證的時間偏移當成已成功對齊。
  Expose diagnostic reasons for failed or low-confidence lyric alignment without weakening matching thresholds.

### 修正 / Fixed

- 將 Discord 語音端對端加密相依套件 `davey` 固定在實機驗證有聲的 `0.1.7`，避免浮動相依套件更新至 `0.2.0` 時發生播放端送包、聽眾卻無聲的相容性問題；保留 `discord.py 2.7.1`。
  Pin the Discord DAVE encryption dependency to verified `davey 0.1.7` for compatibility with `discord.py 2.7.1`, avoiding a silent-audio regression from a floating dependency upgrade.
- 修正桌機歌詞時間校正選單位置，讓下拉選單顯示於按鈕正下方；手機版排列不變。
  Place the desktop lyric timing menu directly below its button without changing the mobile layout.


## [1.2.0] - 2026-11-15

### 新增 / Added

- **iPhone 動態島**可顯示 Discord 目前播放的歌曲。當 Safari 阻擋自動啟動，手機版會在頁首提示「啟用動態島」。已啟用、曾手動關閉，或使用桌機時不會出現提示。
  **iPhone Dynamic Island** can show the current Discord track. When Safari blocks autoplay, the phone dashboard offers an enable button at the top. The prompt stays hidden when active, explicitly disabled, or on desktop.
- **語音斷線續播**在開啟 `PersistentQueue` 時會保存目前歌曲、播放進度及待播順序。異常傳輸中斷只在符合條件時有限重連，也可用 `/summon` 手動叫回機器人。
  **Voice recovery** saves the current track, playback position and queue order when `PersistentQueue` is enabled. Automatic retries are limited to qualifying transport interruptions; `/summon` supports manual recovery.
- 播放排程和下載解析提供選用模式。可在 `[Playback]` 設 `PlaybackClockRealign = yes` 避免停頓後密集送包，也可在 POSIX 環境設 `MUSICBOT_NATIVE_YTDLP_ISOLATION=1`，把原生 yt-dlp 解析與下載移到獨立行程。兩項預設關閉。
  Enable `PlaybackClockRealign = yes` to avoid bursts after playback stalls, or set `MUSICBOT_NATIVE_YTDLP_ISOLATION=1` on POSIX to run native yt-dlp extraction and downloads in a separate process. Both are opt-in.

### 修正 / Fixed

- Discord OAuth 每次登入各自保有驗證 Cookie；瀏覽器回呼失效時會回到登入頁讓使用者重試。
  Each Discord OAuth attempt has its own browser cookie. Failed callback validation returns the browser to the sign-in page.
- 手機帳號選單顯示在搜尋欄上方。「下一首」卡片保留，待播清單也從第 01 首列起並計入總數。
  The mobile account menu stays above search. The next-track preview remains visible and the queue lists and counts the first track.

## [1.1.1] - 2026-11-03

### 改善 / Improved

- 桌面版「正在播放」將現有 12 根音波收納至原有欄位，不改封面、歌名與聽眾排版。
  Fit the existing 12 waveform bars into their desktop column without changing the artwork, title or listeners layout.
- 搜尋歌單預覽改為可捲動曲目清單與固定操作列；可匯入時並排顯示目的歌單，手機版維持單一內容捲動區。
  Keep playlist preview actions visible while scrolling tracks, with a destination panel on desktop and one scrolling body on compact devices.
- 「最近播過」與「熱門歌曲」的愛心可直接加入或移出收藏歌曲，其他個人歌單不受影響。
  Toggle Favorites directly from recently played and popular tracks, leaving other personal playlists unchanged.
- 熱門歌曲預設顯示最近 180 天（含今天），保留 7 天、30 天與全部選項；現有資料保留期間為 180 天，因此「全部」目前同樣涵蓋 180 天。
  Default popularity to the past 180 inclusive calendar days, keeping 7-day, 30-day and all options; existing retention also limits all to 180 days.

### 修正 / Fixed

- 修正 Spotify 歌單批量點播時的網頁 yt-dlp 單曲搜尋：對 `ytsearch:` 單筆播放搜尋關閉 `extract_flat`，取得完整 YouTube 影片來源與可播放網址後再執行來源、長度與單曲結構驗證；多結果搜尋與真正歌單仍使用快速扁平解析。
  Fully resolve a single `ytsearch:` video before checking its source, duration and playable URL during Spotify batch queueing. Retain efficient flat extraction for multi-result searches and playlists.
- 修正 Spotify 單曲搜尋回傳的單項播放清單包裝：改由唯一 YouTube 子影片驗證並正規化，允許不同的搜尋包裝欄位，同時阻擋真正的播放清單、巢狀結果與影片 ID 不符的網址；增補九首歌單與安全性回歸測試。
  Accept a validated single YouTube video inside a search-result wrapper even when wrapper metadata differs, while rejecting actual playlists, nested results and mismatched video IDs; add nine-track and security regressions.
- 修正 Spotify 歌單批量加入佇列：直接使用經伺服器端預覽確認的曲名執行單曲搜尋，避免重複 Spotify API 查詢及搜尋前綴疊加；每首仍重新檢查來源權限、黑名單與播放限制。失敗摘要只記錄原因類別，不記錄歌名、網址或使用者資訊。
  Fix Spotify playlist batch queueing by searching with server-previewed song metadata through the native play command, without duplicate Spotify API lookups or search prefixes. Recheck permissions and restrictions on every track; diagnostic summaries contain only failure categories.

## [1.1.0] - 2026-10-31
+
+### 新增 / Added
+
+- 搜尋播放清單可匯入既有或新個人歌單，使用一次性預覽與持久化交易，保留順序、去重與200首限制；頁尾操作說明左側保留原文，右側顯示v1.1.0。
+  Import selected search-playlist tracks into an existing or new personal playlist using one-time previews and durable transactions; show the release version at the right of the identity note.
+- 任一個人歌單的儲存狀態以實心愛心顯示；改善加入提示、桌面音波、手機資訊卡與空佇列控制。新增可選GC實際時序與有界來源事件，尚未觀測實際socket送包。
+  Reflect membership in any personal playlist, refine responsive controls and add optional bounded source/GC timelines without claiming socket-send or listener measurements.
+
+
### 修正 / Fixed

- 新增可選的來源讀取節奏診斷，獨立統計短間隔並在停止及換來源時保留摘要；不改音訊節奏，尚不量測封包送出或收聽端。改善歌詞快取優先查詢、對時信心與桌面清單布局。
  Add optional source-read cadence diagnostics with independent short-interval statistics and summaries for replaced sources, without changing audio pacing or claiming packet-send/listener measurements. Improve cache-first lyrics, alignment confidence and compact desktop playlists.
- 頁面與管理資料改為按需載入，隔離頂部搜尋狀態，修正輪詢逾時後重試、隱藏頁時鐘及全域存歌單流程。歌單磁碟交易移至工作執行緒並保留取消時的鎖定，傳統提取入口增加網址預檢，歌詞清理在節流時保留容量保護，Spotify 多候選保守匹配。
  Load route views on demand, isolate header search, and fix resolution polling retries, hidden-page clocks and global playlist saves. Move playlist transactions off the event loop while retaining locks through cancellation; preflight native extraction URLs, retain lyric cache bounds during throttled pruning, and conservatively rank Spotify candidates.

- 恢復分段導覽與鍵盤快捷鍵入口，補上手機橫向收藏及向量播放控制；桌面和平板通知避開搜尋欄並置於播放列上方。所有播放狀態優先顯示最近播過，再顯示操作紀錄，移除佇列內重複紀錄。全域 CSS 依功能重新命名，並在 CI 執行跨尺寸瀏覽器回歸測試。
  Restore segmented navigation and shortcut help, add landscape favorites and vector controls, and place desktop/tablet notifications above the dock. Show recent history before activity in every playback state without duplicating it inside the queue. Name global styles by feature and run responsive browser regressions in CI.

- 以實際下載與檔案指紋憑證驗證未知大小音檔快取，依登入世代與解析設定短期重用完整單曲資訊；加入手動頂部搜尋、下一首卡片、手機橫向控制與兩款配色。
  Verify unknown-size audio caches with real-transfer completion receipts and reuse complete track metadata within cookie and option boundaries. Add manual header search, an up-next card, touch landscape controls and two palettes.

- 首首歌未命中分析快取時使用即時音量正規化，避免等待全曲掃描；後續分析結果以音檔指紋快取。修正管理頁分區切換、概況更新與跳過提示，整合聽眾與點播者，改善觸控橫放及更新按鈕位置。
  Start an uncached first track with one-pass normalization and cache later measurements by file identity. Fix admin section navigation, health refresh and skip messages, integrate listeners and requester details, and improve touch landscape and update controls.

- 管理頁分組顯示設定與即時音訊健康；切換伺服器清除舊設定與草稿，載入失敗或未變更時停用儲存，自動播放清單優先顯示已有曲目資料。
  Group administration settings and live audio health, clear stale settings and drafts on guild changes, disable saves for unloaded or unchanged settings, and enrich autoplaylists from existing metadata.

- 平板橫直向的側欄依播放列實際高度預留間距，避免兩者重疊。
  Reserve sidebar clearance from the measured playback bar height in tablet portrait and landscape layouts.

- 換歌準備下載或音源時保留下一首的封面與歌名，顯示準備中；停止、失敗或斷線時清除過場提示。
  Keep the next track's cover and title visible while preparing playback, and clear the transition hint on stop, failure or disconnection.

- 事件監聽器統一在所屬事件迴圈執行，非同步單次監聽器不再被遺漏；Opus 格式偵測保留音量、速度與正規化效果，必要時重新編碼，暫停中及連續調整仍保留進度與暫停狀態。
  Dispatch event listeners on their owning loop and await asynchronous once callbacks; preserve volume, speed and normalization with Opus probing by re-encoding filtered audio, retaining position and pause state across repeated adjustments.

- 下載、格式偵測與音源準備期間的停止、跳過和連續調整進度會依最後有效的操作執行；舊任務與音源回呼不再覆蓋新的播放狀態，暫停中調整進度仍保持暫停。
  Respect the latest stop, skip and seek request during download, codec probing and source preparation; prevent stale tasks and audio callbacks from overwriting replacement playback, and preserve paused seeks.

## [1.0.1] - 2026-10-29

### 變更 / Changed

- 網頁控制台「最近播過」的按鈕改成按一下直接加入佇列，不用再經過搜尋預覽。
  Recently played buttons in the web dashboard now add the song to the queue in one click instead of opening a search preview.

### 修正 / Fixed

- 準備下一首時若語音已斷線，播放器會安靜停止並把該首留在佇列最前面，不再留下錯誤紀錄。
  Stop the player quietly when voice disconnects while preparing the next song, keeping it at the front of the queue for reconnection without logging an error.
- 解析結果不再保留用不到的字幕清單，網頁點歌較少需要重新解析，佇列存檔變小。
  Discard unused subtitle lists from extraction results, reducing repeat extraction for web requests and shrinking saved queues.
- 開播前先在背景預讀前幾個音訊封包，減少來源暖機造成的開頭連續補送；最多等候 10 秒，封包不足或逾時時仍會播放已讀取的內容，支援 PCM、Opus、響度正規化及重新開啟來源。
  Buffer the first few audio packets in the background before playback to reduce startup catch-up bursts; wait up to 10 seconds and play any packets already read if the source ends or times out, across PCM, Opus, normalization and source rebuilds.
- Discord 指令與網頁點歌會排在尚未播放的舊式自動播放清單歌曲前面；插到下一首仍優先，目前播放的歌曲不受影響。
  Discord and web requests now precede pending legacy autoplaylist tracks; play-next priority and the currently playing track are preserved.

## [1.0.0] - 2026-10-26

### 新增 / Added

- 第一個正式版本，以 [Just-Some-Bots/MusicBot](https://github.com/Just-Some-Bots/MusicBot) 的 dev 分支為基礎。
  First release, based on the [Just-Some-Bots/MusicBot](https://github.com/Just-Some-Bots/MusicBot) dev branch.
- 網頁控制台：使用 Discord 帳號登入即可查歌、點歌、拖曳排序、跳過和調整播放進度，沿用原有權限群組。
  Web dashboard with Discord login, search, requests, queue reordering, skipping and seeking using the existing permission groups.
- 可安裝成 App（PWA），手機和桌面都能加到主畫面。
  Installable PWA for phone and desktop home screens.
- 個人歌單與收藏，可匯入公開的 Spotify／YouTube 播放清單並重新同步。
  Personal playlists and favorites with public Spotify/YouTube playlist import and resynchronization.
- 歌詞自動對時，也可手動校正時間。
  Automatically synchronized lyrics with manual timing adjustment.
- 電台與推薦：佇列空時自動接歌，成員點歌排在電台歌曲前面。
  Radio and recommendations when the queue is empty, with member requests ahead of radio tracks.
- 四組配色主題：薄荷炭灰、琥珀夜色、深海藍、莓果玫瑰，各有日間與夜間版本，每位成員可自行選擇。
  Four personal color themes with light and dark variants: mint charcoal, amber night, deep ocean blue and berry rose.
- 響度正規化（-16 LUFS），讓每首歌音量接近。
  Loudness normalization at -16 LUFS for consistent track volume.
- Discord 訊息、斜線指令及網頁控制台的繁體中文翻譯，每位成員可自行切換語言。
  Traditional Chinese translations for Discord messages, slash commands and the dashboard, with per-user language selection.
- Docker 首次設定精靈與多架構映像（amd64／arm64），CI 測試通過後自動發佈。
  Docker setup wizard and multi-architecture images (amd64/arm64), published automatically after CI passes.

版本內容依據 [GitHub Release v1.0.0](https://github.com/chy1211/MusicBot/releases/tag/v1.0.0)；安裝方式見 [README](README.md) 與[安裝說明](docs/install.zh-TW.md)。
Release details follow [GitHub Release v1.0.0](https://github.com/chy1211/MusicBot/releases/tag/v1.0.0); see the [README](README.md) and [installation guide](docs/install.zh-TW.md).

- R21 search previews rank existing provider candidates without extra extraction, deduplicate trusted media identities, and show unverified title/version labels; recent-history actions use accessible 44px icons.
- R21 搜尋預覽只排序既有候選、依可信媒體身分去重並標示來源與未驗證的標題版本；最近播過的操作改用可及性圖示。
