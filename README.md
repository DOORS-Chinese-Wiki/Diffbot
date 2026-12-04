<div align="center">

# DiffBot

**MediaWiki recent-changes monitor and QQ group notification bot**

**English** | [简体中文](README_zh-CN.md)

[![License](https://img.shields.io/badge/License-MIT-B96C00?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-2F1B15?style=flat-square)](#quick-start)
[![Docker](https://img.shields.io/badge/Docker-Ready-5C3A21?style=flat-square)](#quick-start)

[Features](#features) · [Quick Start](#quick-start) · [Configuration](#configuration) · [Commands](#commands) · [License](#license)

</div>

<br>

## Features

Built on [NcatBot](https://docs.ncatbot.xyz) (OneBot v11 / NapCat) and the MediaWiki Action API:

- **Multi-site subscriptions**: Monitor any MediaWiki Action API site (self-hosted, Miraheze, Fandom, etc.) per QQ group, with bilingual templates, timezone conversion, and Bot credentials support.
- **Visual diff cards**: Render diff highlights as dark-theme images via Pillow, with automatic plain-text fallback if rendering or sending fails.
- **Flood control & retries**: Auto-digest bursts, per-group token-bucket throttling, line-aware splitting, cursor-only cold starts (no historical replay), and exponential backoff on 429/5xx.
- **Filtering & watchlists**: Filter by namespace ID, minimum byte delta (`minbytes`), ignored users, or restrict alerts to a page watchlist.
- **Discord / Twitter bridge**: Poll Discord channels via REST API and Twitter timelines via [RSSHub](https://docs.rsshub.app/) and forward updates to QQ groups.
- **Live group configuration**: Persisted in SQLite (WAL mode, Schema v3 auto-migration). YAML files only seed the initial database; runtime changes take effect immediately via chat commands and are logged in `audit`.

## Quick Start

### Docker Compose (Recommended, Linux)

```bash
git clone https://github.com/DOORS-Chinese-Wiki/Diffbot.git
cd Diffbot
cp config.example.yaml config.yaml
cp .env.example .env
```

Set `QQ_ACCOUNT` in `.env`, set `bot_uin` and admin `root` in `config.yaml`, then start the stack and scan the NapCat login QR code:

```bash
docker compose up -d --build
docker compose logs -f napcat
```

The container runs as non-root user `bot`, includes a heartbeat healthcheck (`python -m diffbot_core.healthcheck`), and drains pending queues cleanly on `SIGTERM`.

### Local Run (Linux / Windows)

Requires **Python 3.12+**:

```bash
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows:       .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

Update `ws_uri` in `config.yaml` (usually `ws://localhost:3001`), verify offline, and start:

```bash
python scripts/verify_zh_en.py
python main.py
```

## Configuration

| Environment Variable | Default | Description |
| :--- | :--- | :--- |
| `DIFFBOT_CONFIG` | `config/diffbot.yaml` | Custom DiffBot config path |
| `DIFFBOT_DATA_DIR` | `./data` | Directory for `diffbot.db` and heartbeat file |
| `DIFFBOT_ADMINS` | Empty | Extra global super-admin QQ numbers (comma-separated) |
| `DIFFBOT_DISCORD_TOKEN` | Empty | Discord Bot Token (for `/bridge`) |
| `DIFFBOT_RSSHUB_URL` | `https://rsshub.app` | RSSHub instance URL (for Twitter bridge) |
| `DIFFBOT_NO_UVLOOP` | `0` | Set to `1` on Linux to disable `uvloop` |

<details>
<summary>YAML configuration examples (`config.yaml` & `plugins/diffbot/config.yaml`)</summary>

### Host Config (`config.yaml`)

```yaml
bot_uin: '10000'
root: '10001'
adapters:
  - type: napcat
    platform: qq
    enabled: true
    config:
      ws_uri: ws://localhost:3001
      ws_token: ""
plugin:
  load_plugin: true
```

### Seed Config (`plugins/diffbot/config.yaml`)

Used only on first database creation; subsequent changes live in `data/diffbot.db`:

```yaml
sites:
  doors_zh:
    name: DOORS 中文维基
    language: zh
    api_url: https://zh.doorsgame.wiki/w/api.php
    base_url: https://zh.doorsgame.wiki
    timezone: Asia/Shanghai
    icon: 🚪
    enabled: true

poll:
  interval: 60
  jitter: 5
  batch_limit: 50
  digest_threshold: 6

push:
  throttle_per_minute: 5
  max_diff_lines: 12
  visual: true
```

</details>

## Commands

All commands work with or without a leading `/`. In groups with multiple sites, target a specific one with `@site_id` or `--site site_id`.

<details>
<summary>Full group command reference (`/wiki`, `/page`, `/filter`, `/diff`, `/bridge`, `/bot`)</summary>

### Wiki Subscriptions (`/wiki`)

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/wiki list` | List subscribed sites and site IDs | Everyone |
| `/wiki add <URL> [options]` | Validate API, add site, and start monitoring | Group admin |
| `/wiki remove <site_id>` | Unsubscribe this group from a site | Group admin |
| `/wiki edit <site_id> [options]` | Edit name, language, timezone, API URL, or interval | Group admin |
| `/wiki enable\|disable <site_id>` | Pause or resume alerts for a site in this group | Group admin |
| `/wiki delete <site_id>` | Permanently delete a site and all its records | Super admin |

Options for `/wiki add` and `/wiki edit`: `--lang <zh|en>`, `--name <name>`, `--api <API_URL>`, `--user <user@bot:pass>`, `--interval <sec>`, `--digest <threshold>`.

### Page Watchlist (`/page`)

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/page list [@site]` | List watched pages for this group | Everyone |
| `/page watch <title> [@site]` | Add page to watchlist (alerts only watched pages when non-empty) | Group admin |
| `/page unwatch <title> [@site]` | Remove page from watchlist | Group admin |
| `/page clear [@site]` | Clear watchlist and resume site-wide rules | Group admin |

### Filter Rules (`/filter`)

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/filter show [@site]` | Show active filter rules | Everyone |
| `/filter ns <0,1,10\|all> [@site]` | Set allowed namespace IDs (`all` disables filtering) | Group admin |
| `/filter minbytes <n> [@site]` | Set minimum absolute byte change | Group admin |
| `/filter ignore <user> [@site]` | Ignore editor (repeat or prefix `-` to remove) | Group admin |

### Manual Queries

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/diff <title> [rev] [@site]` | Fetch diff for a page | Everyone |
| `/recent [count=5] [@site]` | Show recent changes for a site | Everyone |

### Discord / Twitter Bridge (`/bridge`)

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/bridge list` | List bound Discord and Twitter sources | Everyone |
| `/bridge add <channel_id\|@handle\|URL>` | Bind source and start forwarding | Group admin |
| `/bridge remove <source>` | Unbind source from this group | Group admin |
| `/bridge enable\|disable <source_id>` | Pause or resume forwarding for this group | Group admin |
| `/bridge filter show [--source src]` | Show bridge filters | Everyone |
| `/bridge filter keyword <word>` | Set keyword filter (`-word` removes, `all` clears) | Group admin |
| `/bridge filter ignore <author>` | Ignore author (`-author` removes) | Group admin |
| `/bridge filter bots on\|off` | Filter Discord bot messages | Group admin |
| `/bridge delete <source_id>` | Permanently delete a source globally | Super admin |

### Bot Management (`/bot`)

| Command | Description | Permission |
| :--- | :--- | :--- |
| `/bot status` | Show uptime, subscriptions, and counters | Everyone |
| `/bot visual on\|off` | Toggle image cards vs. plain text | Group admin |
| `/bot lang zh\|en` | Switch bot reply language for this group | Group admin |
| `/bot admin add\|remove <QQ>` | Add or remove privileged admins | Super admin |
| `/bot reload` | Reload seed config and sync scheduler | Super admin |
| `/help [command]` | Show permission-aware help | Everyone |

</details>

<details>
<summary>Repository structure & offline tests</summary>

```text
plugins/diffbot/main.py     NcatBot plugin entry point
diffbot_core/               Core modules (commands, manage, config, mw_api, monitor,
                            discord_api, rss_api, repost, formatter, render, i18n,
                            pusher, store, healthcheck)
```

```bash
pip install -e ".[dev]"
pytest
```

All tests run offline without network access or QQ credentials.

</details>

## License

Released under the [MIT License](LICENSE).
