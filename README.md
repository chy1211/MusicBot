# MusicBot＋網頁控制台 · MusicBot + Web Dashboard

[![CI](https://github.com/chy1211/MusicBot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/chy1211/MusicBot/actions/workflows/ci.yml)
[![Docker images](https://github.com/chy1211/MusicBot/actions/workflows/docker.yml/badge.svg?branch=main)](https://github.com/chy1211/MusicBot/actions/workflows/docker.yml)
[![Image](https://img.shields.io/badge/ghcr.io-chy1211%2Fmusicbot-blue)](https://github.com/chy1211/MusicBot/pkgs/container/musicbot)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

點擊下方語言展開或收合 · Click a language to expand or collapse

<details open>
<summary><h2>繁體中文</h2></summary>

這是一個基於經典 [Just-Some-Bots MusicBot](https://github.com/Just-Some-Bots/MusicBot) 改造的專案。我們為它加上了現代化的**網頁控制台**，讓 Discord 伺服器裡的每個人都能直接用電腦瀏覽器或手機輕鬆點歌。透過 Docker，只需要幾分鐘就能快速架設完成。

伺服器成員只要用自己的 Discord 帳號登入網頁，就能找歌、排歌、拖曳調整順序或控制播放，**再也不用背一堆文字指令**。同時，機器人在 Discord 裡的傳統指令玩法也完全保留，網頁端更直接沿用了原本的權限群組與限制設定，無痛接軌。

![桌機畫面：播放介面與待播佇列](docs/images/dashboard-desktop.png)

![桌機畫面：搜尋歌曲與選擇結果](docs/images/dashboard-desktop-search.png)

![桌機畫面：匯入個人歌單](docs/images/dashboard-desktop-playlist.png)

## 特色功能

**多人同步一起聽**
- **即時播放控制列**：拉動進度條、暫停、切歌、循環播放、調整音量，所有人的畫面都會即時同步。
- **直覺點歌**：貼上網址或輸入歌名，可以先預覽再加入待播清單，或是直接「插播」到下一首。
- **清單管理**：待播清單支援拖曳排序、搜尋、隨機打亂；手滑刪錯歌也能一鍵復原。
- **點歌通知**：有人從網頁點歌時，機器人會在 Discord 的音樂頻道發送通知，大家都能看到是誰點的歌。

**歌單與音樂探索**
- **匯入外部歌單**：支援匯入公開的 Spotify、YouTube／YouTube Music 歌單與合輯，還能自己勾選要加入哪幾首。
- **個人化收藏**：每位成員都擁有自己獨立的私房歌單與最愛收藏。
- **電台模式與排行榜**：提供伺服器熱門點播、最近播放紀錄，以及待播清單播完後「自動接歌」的電台模式（成員主動點的歌，優先度永遠高於電台推薦）。

**動態歌詞**
- **即時同步歌詞**：串接 [LRCLIB](https://lrclib.net) 歌詞庫，個人可自由開關（預設關閉），並內建零相依繁轉簡自動回退查詢，大幅提升華語歌曲命中率。
- **時間軸校正**：遇到 MV 前奏或片尾過長導致歌詞對不上時，系統會嘗試自動校正；任何人也都能手動微調或一鍵對時。
- **選用 LLM 標題解析**：可選填 OpenAI 相容 API（透過環境變數或 `config/lyrics_llm.env`，預設關閉），優先清理複雜 MV 標題與雙語歌手名稱；未設定或逾時時自動退回純規則模式。

**手機優化與系統管理**
- **類 App 與動態島體驗**：支援 PWA「加入主畫面」與單手操作介面，並支援 iPhone 動態島／鎖定畫面媒體播放控制。
- **主題與語系**：支援深色／淺色主題與繁體中文／英文介面，每個人都能自由切換並自動記憶偏好。
- **安全登入機制**：登入狀態保留 30 天並儲存於伺服器端，支援一鍵登出所有裝置。
- **管理員後台**：擁有者專屬頁面，可管理權限、自動播放清單，並檢視系統維護狀態。
- **伺服器獨立設定**：可針對不同伺服器個別設定「是否需要投票切歌」（關閉時，有權限的人按一下就直接切歌）以及網頁點歌通知的備用頻道。
- **連線與熱更新保護**：內建語音斷線自動重連寬限與恢復保護，更新 YouTube Cookie 時亦不需重啟機器人，音樂播放不中斷。

<p align="center">
  <img src="docs/images/dashboard-mobile-overview.jpg" alt="手機播放與控制介面" width="32%" />
  <img src="docs/images/dashboard-mobile-search.jpg" alt="手機搜尋歌曲與選擇結果" width="32%" />
  <img src="docs/images/dashboard-mobile-playlist.jpg" alt="手機歌單預覽與批量加入" width="32%" />
</p>

## 快速安裝（Docker）

你需要一台 Linux 主機（支援 amd64 或 arm64 架構，包含 64 位元樹莓派），並預先裝好 Docker 與 Compose v2.20 以上版本；或者也可以直接使用 Docker Desktop。

```sh
mkdir musicbot && cd musicbot
curl -fsSLO https://raw.githubusercontent.com/chy1211/MusicBot/main/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/chy1211/MusicBot/main/.env.example -o .env
```

請前往 [Discord Developer Portal (開發者後台)](https://discord.com/developers/applications) 取得以下五個參數，並填入 `.env` 檔案中：

| 環境變數 | 取得方式與說明 |
| --- | --- |
| `DISCORD_BOT_TOKEN` | 進入你的應用程式 > **Bot** > 點擊 Reset Token。請務必同時開啟 **Server Members** 與 **Message Content** 這兩個 Intent 權限。 |
| `DISCORD_CLIENT_ID`／`DISCORD_CLIENT_SECRET` | 進入你的應用程式 > **OAuth2** 頁面即可找到。 |
| `OWNER_ID` | 你自己的 Discord 使用者 ID（在 Discord 設定開啟「開發者模式」> 對自己的頭像按右鍵 > 複製使用者 ID）。 |
| `DASHBOARD_PUBLIC_URL` | 本機測試可填 `http://localhost:8080`，正式上線請填寫你的 HTTPS 網址；同時記得到後台的 **OAuth2 > Redirects** 新增 `<你的網址>/auth/callback`。 |

如果想讓介面預設為繁體中文，且時間顯示為台灣時區，可以在 `.env` 加上：

```sh
DEFAULT_LANGUAGE=zh-TW
TIME_ZONE=Asia/Taipei
```

接著啟動服務：

```sh
docker compose up -d
```

打開瀏覽器進入控制台網址，用 Discord 帳號登入。接著進到語音頻道輸入 `/summon` 把機器人叫進來就可以開始用了！（如果你的控制台網址是 HTTPS，機器人進語音頻道時也會貼心地在聊天室附上點歌網址）。

更完整的架設教學請參考 **[docs/install.zh-TW.md](docs/install.zh-TW.md)**，裡面有邀請機器人、使用內建 Caddy 設定 HTTPS、掛載 Cookie 以及常見問題排解的詳細說明。

### 更新方式

```sh
docker compose pull && docker compose up -d
```

所有的設定檔、歌單與登入狀態都會保存在掛載出來的 `config/` 與 `data/` 資料夾中，更新後資料不會消失。此外，我們的 Docker 映像檔（Image）每週都會自動打包最新版的 yt-dlp。

## 注意事項

- **YouTube 防機器人驗證**：Docker Compose 內建了 [bgutil PO token 服務](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)，能協助繞過 YouTube 的阻擋，但無法保證 100% 成功。若遇到「Sign in to confirm you're not a bot」錯誤，請參考安裝說明中的 Cookie 設定章節。
- **連線安全性**：網頁控制台預設僅監聽本機的 `127.0.0.1`。如果要公開分享給其他人使用，請務必掛上 HTTPS（可使用內建的 Caddy 反向代理）。請妥善保管 `.env`、`config/` 與 `data/` 資料夾，切勿外流。
- **網頁端點歌限制**：為了安全起見，網頁端只接受特定平台的網址（如 YouTube、YouTube Music、Spotify、SoundCloud、Bandcamp 等 yt-dlp 原生支援的服務）以及關鍵字搜尋。一般網頁、直連音檔網址、純 IP 或內網位址都會被系統擋下；每次解析也有時間與流量上限（可於 `web_dashboard.ini` 的 `ResolveTimeoutSeconds` 等參數調整）。
- **Discord 指令安全性**：文字指令 `!play <網址>` 維持了原版行為，這代表它允許機器人去抓取任意網址（包含主機所在的內網位址）。如果你的機器人會開放給不認識的人使用，建議到 `config/permissions.ini` 將該群組 `Extractors` 裡的 `generic` 移除，或是只把指令點歌權限交給信任的成員。
- **傳統指令支援**：Discord 內的指令與原版 MusicBot 完全相同，並額外支援了斜線指令（Slash Commands），詳情請見[原版指令列表](https://just-some-bots.github.io/MusicBot/using/commands/)與 [`config/example_options.ini`](config/example_options.ini)。
- **不想用 Docker 嗎？** 本專案以 Docker 部署為主（Docker-first，已移除舊版裸機安裝腳本）。若想手動於本機執行，需自備 Python 3.12、Node 22+（於 `frontend/` 執行 `npm ci && npm run build` 編譯網頁前端）、ffmpeg 與 Deno，設定完成後直接執行 `python3 run.py`，詳見 [docs/web-dashboard.md](docs/web-dashboard.md)。

## 專案現況

詳細的版本更新紀錄請見 [CHANGELOG](CHANGELOG.md)。

這是一個**非官方**的獨立衍生專案，與 Just-Some-Bots 官方無關。自 `v2.0.0` 起已脫離原 Fork（舊 Fork 封存於 [chy1211/MusicBot-legacy](https://github.com/chy1211/MusicBot-legacy)）獨立維護，目前由個人利用業餘時間持續更新，會盡力處理問題但不保證即時回覆。

本專案以經典 MusicBot 核心為基礎，持續演進並新增以下內容：

- 採用 Python 3.12 與 Deno 環境（支援新版 yt-dlp 穩定解析 YouTube）
- 支援 Discord 斜線指令（Slash Commands）與語音重連保護
- 現代化 Vue 3 網頁控制台、PWA／動態島體驗、同步歌詞與選用 LLM 標題解析
- Docker-first 多架構（amd64／arm64）一鍵部署配置與完整繁體中文在地化

## 致謝與授權

本專案衍生自 [Just-Some-Bots/MusicBot](https://github.com/Just-Some-Bots/MusicBot)，Discord 機器人核心架構奠基於原作者與歷代開源貢獻者的付出，特此致謝。網頁控制台、Docker-first 打包架構、歌詞系統與繁中翻譯則為本專案獨立開發與維護。

本專案沿用原版的 [MIT 授權條款](LICENSE)。

如果使用上遇到任何 Bug，或是有新功能的點子，都非常歡迎開 Issue 討論或直接發 Pull Request！

</details>

<details>
<summary><h2>English</h2></summary>

The classic [Just-Some-Bots MusicBot](https://github.com/Just-Some-Bots/MusicBot), plus a web dashboard that everyone in your Discord server can use from a browser or phone. Install it with Docker in a few minutes.

Members sign in with their Discord account, then search, queue, reorder and control playback without typing commands. The bot still works exactly as before in Discord, and the dashboard follows the same permission groups and limits.

![Dashboard on desktop: player and queue](docs/images/dashboard-desktop.png)

![Dashboard search and song selection](docs/images/dashboard-desktop-search.png)

![Dashboard playlist import dialog](docs/images/dashboard-desktop-playlist.png)

## Features

**Listening together**
- Live now-playing bar with seek, pause, skip, repeat and volume, synced to everyone in real time
- Paste a link or type a song name, preview the result, then add it to the queue or play it next
- Drag to reorder the queue, search it, shuffle it, undo a removal
- Discord notifications in your music channel when someone queues from the web

**Playlists and discovery**
- Import public Spotify and YouTube / YouTube Music playlists and mixes, choosing which tracks to add
- Personal playlists and favorites for each member
- Server "popular requests", recent plays, and a radio mode that keeps the music going when the queue runs out; songs members request always play before the radio picks

**Lyrics**
- Optional synced lyrics (off by default for each person) from [LRCLIB](https://lrclib.net), with built-in zero-dependency Traditional-to-Simplified Chinese fallback for better CJK match rates
- Automatic timing for music videos with long intros or outros, plus manual nudge and "sync now" controls for any member
- Optional OpenAI-compatible LLM title/artist extraction (configured via environment variables or `config/lyrics_llm.env`, disabled by default) to clean noisy MV titles and bilingual artist names, falling back automatically to rule-based matching

**Built for phones and teams**
- Installable as a phone app (PWA) with a one-handed layout, plus iPhone Dynamic Island and lock-screen media controls
- Light/dark themes and English/Traditional Chinese UI, with per-person preferences remembered automatically
- Stay signed in for 30 days; sessions are stored server-side and can be signed out everywhere
- Owner pages for permissions, the autoplaylist and read-only maintenance status
- Per-server settings: turn vote-to-skip off (anyone with skip permission skips instantly) and pick a fallback channel for web request notifications
- Voice disconnect recovery and mid-handshake reconnect grace protection, plus hot-reloading YouTube cookies without restarting playback

<p align="center">
  <img src="docs/images/dashboard-mobile-overview.jpg" alt="Mobile playback controls" width="32%" />
  <img src="docs/images/dashboard-mobile-search.jpg" alt="Mobile search and song selection" width="32%" />
  <img src="docs/images/dashboard-mobile-playlist.jpg" alt="Mobile playlist preview and batch queueing" width="32%" />
</p>

## Quick start (Docker)

You need a Linux machine (amd64 or arm64, including Raspberry Pi 64-bit) with Docker and Compose v2.20+, or Docker Desktop.

```sh
mkdir musicbot && cd musicbot
curl -fsSLO https://raw.githubusercontent.com/chy1211/MusicBot/main/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/chy1211/MusicBot/main/.env.example -o .env
```

Fill in `.env` with five values from the [Discord Developer Portal](https://discord.com/developers/applications):

| Variable | Where to find it |
| --- | --- |
| `DISCORD_BOT_TOKEN` | Your app > **Bot** > Reset Token (also enable **Server Members** and **Message Content** intents) |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` | Your app > **OAuth2** |
| `OWNER_ID` | Your own Discord user ID (Developer Mode > right-click your profile > Copy User ID) |
| `DASHBOARD_PUBLIC_URL` | `http://localhost:8080` to try it locally, or your HTTPS domain. Add `<this URL>/auth/callback` under **OAuth2 > Redirects** |

Then start it:

```sh
docker compose up -d
```

Open the dashboard URL, sign in with Discord, join a voice channel and run `/summon`. With an HTTPS dashboard URL, the bot also posts the link in the chat when it joins.

The full guide, including inviting the bot, HTTPS with the bundled Caddy profile, cookies and troubleshooting, is in **[docs/install.md](docs/install.md)**.

### Upgrading

```sh
docker compose pull && docker compose up -d
```

Your settings, playlists and login sessions live in the mounted `config/` and `data/` folders and survive upgrades. Images are rebuilt every week with the current yt-dlp.

## Good to know

- **YouTube bot checks.** The Compose file includes the [bgutil PO token provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider), which helps with YouTube's checks but cannot guarantee every request gets through. If you see "Sign in to confirm you're not a bot", see the cookies section of the install guide.
- **Security.** The dashboard listens on `127.0.0.1` only by default. Put it behind HTTPS (Caddy is included as an option) before sharing it. Keep `.env`, `config/` and `data/` private.
- **The dashboard only accepts known services.** Links from services with a dedicated yt-dlp extractor (YouTube, YouTube Music, Spotify, SoundCloud, Bandcamp and others) and plain searches work. Generic websites, direct media URLs, IP addresses and private addresses are rejected, and each lookup has time and size limits (`ResolveTimeoutSeconds` and related keys in `web_dashboard.ini`).
- **Discord commands keep upstream behavior.** `!play <url>` can still make the bot fetch any URL, including addresses on its own network. If people you don't know can use the bot, remove `generic` from `Extractors` for their group in `config/permissions.ini` (this blocks playback, though the bot may still fetch the URL once), or only give queue permissions to people you trust.
- **Discord commands** are unchanged from upstream MusicBot, plus slash commands. See the [upstream command list](https://just-some-bots.github.io/MusicBot/using/commands/) and [`config/example_options.ini`](config/example_options.ini).
- **Not using Docker?** This project is Docker-first (legacy bare-metal install scripts were removed in `v2.0.0`). To run it manually, install Python 3.12, Node 22+ (build the frontend via `cd frontend && npm ci && npm run build`), ffmpeg and Deno, then launch with `python3 run.py`. See [docs/web-dashboard.md](docs/web-dashboard.md).

## Project status

See [CHANGELOG](CHANGELOG.md) for release changes.

This is an **unofficial**, independently maintained project derived from Just-Some-Bots/MusicBot. Starting from `v2.0.0`, it transitioned into a standalone repository (the previous fork is archived at [chy1211/MusicBot-legacy](https://github.com/chy1211/MusicBot-legacy)). It is maintained by one person in their spare time on a best-effort basis, with no guaranteed response time.

Building on the classic MusicBot core, this project adds and maintains:

- Python 3.12 and Deno for reliable YouTube extraction with current yt-dlp
- Discord slash commands and voice reconnect recovery
- A Vue 3 web dashboard, PWA/Dynamic Island support, synced lyrics and optional LLM title extraction
- Docker-first multi-arch (amd64/arm64) packaging and Traditional Chinese localization

## Credits and license

This project is derived from [Just-Some-Bots/MusicBot](https://github.com/Just-Some-Bots/MusicBot), which provides the original Discord bot core. Many thanks to its authors and contributors. The web dashboard, Docker-first packaging, lyrics features and Traditional Chinese localization are developed and maintained here.

Released under the [MIT License](LICENSE), the same license as upstream.

Issues and pull requests are welcome.

</details>
