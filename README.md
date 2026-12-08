# DiffBot

**MediaWiki recent-changes monitor and official QQ group bot**

**English** | [简体中文](README_zh-CN.md)

DiffBot monitors MediaWiki sites and sends edit notifications through Tencent’s official QQ bot API. It supports per-group subscriptions, visual diffs, filters, page watchlists, digest notifications, and Discord/Twitter forwarding. Subscriptions, cursors, permissions, and audit records persist in SQLite.

## Architecture

The default Linux deployment runs three processes:

| Process | Entry point | Responsibility |
| :--- | :--- | :--- |
| Official gateway | `qq_official/listener.py` | SDK authentication, events, uploads, Markdown, and outgoing delivery |
| Local bridge | `qq_official/onebot_proxy.py` | Private message/command ingress, identity bindings, and shared queue |
| Wiki monitor | `main.py` → `qq_official/standalone_diffbot.py` | Polling, forwarding, command handlers, and rendering |

The monitor reuses the NcatBot command class and `diffbot_core`. The default entry point does not start `BotClient` or request QR-code login. The processes share private Unix sockets and state under `QQ_OFFICIAL_DATA`, so they need compatible local accounts and directory permissions.

Official-only group delivery is the default. Verified group-to-OpenID bindings are required; unmapped destinations are rejected. The retained compatibility code does not require NapCat to run.

## Quick Start

Requires **Linux, Python 3.12+**, and an official QQ application with the required messaging permissions.

```bash
git clone https://github.com/DOORS-Chinese-Wiki/Diffbot.git
cd Diffbot
mkdir -p config official-data data
cp plugins/diffbot/config.example.yaml config/diffbot.yaml
cp deploy/qq-official.env.example .env
```

Fill in the official credentials and administrator settings, then configure wiki sites and initial subscriptions in `config/diffbot.yaml`. Keep existing databases when upgrading: YAML seeds a fresh database and does not replace live subscriptions or cursors.

Prepare these private files in `official-data/`, which Docker mounts at `QQ_OFFICIAL_DATA`. The systemd setup below copies them to the shared state directory. Replace the sample group ID and OpenID with values verified from your application’s events:

- `group-bindings.json`: `{"10001":{"group_openid":"YOUR_VERIFIED_GROUP_OPENID","official_only":true}}`
- `group-allowlist.json`: `{"10001":{"allowed":true,"state":"active","official_only":true}}`

Keep credentials, bindings, identities, queues, and databases outside Git and accessible only to the service account.

### Docker Compose

The stack runs the same three services with shared state. After preparing the binding files, grant the container account (UID/GID `10001`) access and start:

```bash
chmod 600 .env
sudo chown -R 10001:10001 official-data data
sudo chmod 700 official-data
docker compose up -d --build
docker compose logs -f
```

### systemd

Install the checkout at `/opt/diffbot`, create a virtual environment, and install dependencies:

```bash
cd /opt/diffbot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Use the configured `.env` and private mapping files prepared above. For a new installation, create the service account, writable directories, and install the files:

```bash
id -u diffbot >/dev/null 2>&1 || sudo useradd --system --user-group --home-dir /opt/diffbot --shell /usr/sbin/nologin diffbot
sudo install -d -m 0700 -o diffbot -g diffbot /opt/diffbot/data /var/lib/diffbot-qq-official
sudo install -m 0600 .env /etc/diffbot-qq-official.env
sudo install -m 0600 -o diffbot -g diffbot official-data/group-bindings.json official-data/group-allowlist.json /var/lib/diffbot-qq-official/
sudo install -m 0644 deploy/diffbot.service deploy/diffbot-qq-official.service deploy/ddbot-onebot-proxy.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ddbot-onebot-proxy.service diffbot-qq-official.service diffbot.service
sudo journalctl -u diffbot -u diffbot-qq-official -u ddbot-onebot-proxy -f
```

The optional Huiji integration attaches to a separately running, manually verified Chromium session through `DIFFBOT_HUIJI_BROWSER_CDP=http://127.0.0.1:9227`. Installing Playwright alone does not start or verify that session.

## Configuration

Use `deploy/qq-official.env.example` for the complete deployment environment.

| Variable | Purpose |
| :--- | :--- |
| `QQ_OFFICIAL_APP_ID`, `QQ_OFFICIAL_APP_SECRET` | Official application credentials |
| `QQ_OFFICIAL_DATA` | Shared private state and sockets; systemd uses `/var/lib/diffbot-qq-official` |
| `QQ_OFFICIAL_DDBOT_BRIDGE=1` | Enable gateway delivery and command handling |
| `QQ_DDBOT_INDEPENDENT=1` | Run the subscription backend without a legacy QQ connection |
| `QQ_DDBOT_ROUTING=official-first` | Use the official queue; group `official_only` policy disables fallback |
| `DIFFBOT_ROOT` | Checkout root; `/opt/diffbot` for systemd |
| `PYTHONPATH` | Root and official modules; `/opt/diffbot:/opt/diffbot/qq_official` for systemd |
| `DIFFBOT_CONFIG` | Wiki configuration, normally `/opt/diffbot/config/diffbot.yaml` |
| `DIFFBOT_DATA_DIR` | Monitor database, heartbeat, and rendered files |
| `DIFFBOT_ADMINS` | Additional administrator QQ IDs, comma-separated |

## Commands

Mention the official bot and send `/help`, `/wiki list`, or `/status`. Wiki commands include `/wiki`, `/page`, `/filter`, `/diff`, `/recent`, `/check`, `/bridge`, and `/bot`; use `/help wiki` or `/help diff` for details.

`/wiki list` and wiki notifications work with these three services alone. DDBOT subscription commands such as `/list`, `/watch`, and `/unwatch` require a separately running DDBOT backend, configured through `QQ_DDBOT_BACKEND` and its existing database at `QQ_DDBOT_DATABASE`. The supplied stack does not start DDBOT; leaving it unconfigured does not prevent wiki monitoring or official delivery.

Management commands require identity binding and the existing administrator permissions. OpenIDs do not automatically inherit group-admin privileges. A maintainer issues a scoped one-time code with `qq_official/pair_user.py --qq <QQ_ID> --group <GROUP_ID>`; the corresponding user claims it through `/绑定 <code>`.

## Tests

Run on Linux:

```bash
pip install -r requirements.txt pytest pytest-asyncio
export PYTHONPATH="$PWD:$PWD/qq_official"
pytest tests
python -m unittest discover -s qq_official -p 'test_*.py'
```

Tests use local fixtures and mock interfaces without sending QQ messages. Unix-socket and POSIX-signal tests cannot run as-is on Windows.

## License

Released under the [MIT License](LICENSE).
