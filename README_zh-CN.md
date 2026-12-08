# DiffBot

**MediaWiki 变更监控与 QQ 官方群机器人**

[English](README.md) | **简体中文**

DiffBot 通过 MediaWiki Action API 监控维基变更，使用腾讯官方 QQ 机器人接口推送消息。支持按群订阅、差异图片、过滤规则、页面监视、聚合摘要，以及 Discord/Twitter 动态转发。订阅、游标、权限和审计记录保存在 SQLite 中。

## 运行结构

默认部署在 Linux 上运行三个进程：

| 进程 | 入口 | 职责 |
| :--- | :--- | :--- |
| 官方网关 | `qq_official/listener.py` | SDK 鉴权、接收事件、上传图片、发送 Markdown 和消费发送队列 |
| 本地连接服务 | `qq_official/onebot_proxy.py` | 私密消息与指令入口、身份绑定、共享队列 |
| 维基监控 | `main.py` → `qq_official/standalone_diffbot.py` | 维基轮询、动态转发、指令处理和通知渲染 |

监控进程继续复用 NcatBot 指令类和 `diffbot_core` 核心。默认入口不启动 `BotClient`，也不要求扫码登录。三个进程通过 `QQ_OFFICIAL_DATA` 下的私密 Unix socket 和状态文件协作，需要相容的本地账号和目录权限。

默认仅通过官方接口投递群消息。目标群必须有经过验证的群号与 OpenID 映射，未映射的目标会被拒绝。保留的兼容代码不要求运行 NapCat。

## 快速开始

需要 **Linux、Python 3.12+**，以及已具备相应消息权限的 QQ 官方机器人应用。

```bash
git clone https://github.com/DOORS-Chinese-Wiki/Diffbot.git
cd Diffbot
mkdir -p config official-data data
cp plugins/diffbot/config.example.yaml config/diffbot.yaml
cp deploy/qq-official.env.example .env
```

填写官方凭据和管理员设置，在 `config/diffbot.yaml` 中配置维基站点及初始订阅。升级时保留已有数据库：YAML 用于初始化新库，不会替换现有订阅和游标。

启动前，在 `official-data/` 中准备以下私密文件，Docker 会将其挂载到 `QQ_OFFICIAL_DATA`。下方 systemd 步骤会将文件复制到共享状态目录。示例群号和 OpenID 均需替换成从该应用真实事件中核实的值：

- `group-bindings.json`：`{"10001":{"group_openid":"YOUR_VERIFIED_GROUP_OPENID","official_only":true}}`
- `group-allowlist.json`：`{"10001":{"allowed":true,"state":"active","official_only":true}}`

应用凭据、群映射、身份记录、队列和数据库不应提交到 Git，读取权限只开放给服务账号。

### Docker Compose

Compose 同样运行三个服务并共享状态。准备好映射文件后，将目录权限交给容器账号（UID/GID 均为 `10001`）再启动：

```bash
chmod 600 .env
sudo chown -R 10001:10001 official-data data
sudo chmod 700 official-data
docker compose up -d --build
docker compose logs -f
```

### systemd

将仓库放在 `/opt/diffbot`，创建虚拟环境并安装依赖：

```bash
cd /opt/diffbot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

使用上方已经配置的 `.env` 和私密映射文件。首次安装时创建服务账号、可写目录并安装配置：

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

可选的灰机接口通过 `DIFFBOT_HUIJI_BROWSER_CDP=http://127.0.0.1:9227` 连接独立运行且已经人工验证的 Chromium 会话；安装 Playwright 本身不会启动或验证该会话。

## 配置

完整部署变量见 `deploy/qq-official.env.example`。

| 环境变量 | 用途 |
| :--- | :--- |
| `QQ_OFFICIAL_APP_ID`、`QQ_OFFICIAL_APP_SECRET` | QQ 官方应用凭据 |
| `QQ_OFFICIAL_DATA` | 共享私密状态和 socket；systemd 使用 `/var/lib/diffbot-qq-official` |
| `QQ_OFFICIAL_DDBOT_BRIDGE=1` | 启用官方网关的投递与指令处理 |
| `QQ_DDBOT_INDEPENDENT=1` | 让订阅后端独立运行，不等待旧 QQ 连接 |
| `QQ_DDBOT_ROUTING=official-first` | 使用官方队列；每群的 `official_only` 策略禁止回退 |
| `DIFFBOT_ROOT` | 仓库根目录；systemd 使用 `/opt/diffbot` |
| `PYTHONPATH` | 仓库根目录和官方模块；systemd 使用 `/opt/diffbot:/opt/diffbot/qq_official` |
| `DIFFBOT_CONFIG` | 维基配置，通常为 `/opt/diffbot/config/diffbot.yaml` |
| `DIFFBOT_DATA_DIR` | 监控数据库、心跳和渲染文件目录 |
| `DIFFBOT_ADMINS` | 额外的全局管理员 QQ 号，以英文逗号分隔 |

## 群指令

在群中 @ 官方机器人发送 `/help`、`/wiki list` 或 `/status`。维基指令包括 `/wiki`、`/page`、`/filter`、`/diff`、`/recent`、`/check`、`/bridge` 和 `/bot`，具体用法可查看 `/help wiki`、`/help diff`。

`/wiki list` 和维基通知只需上述三个服务。DDBOT 的 `/list`、`/watch`、`/unwatch` 等订阅指令需要另行运行 DDBOT，通过 `QQ_DDBOT_BACKEND` 配置后端地址，并在 `QQ_DDBOT_DATABASE` 提供其现有数据库。所附部署不会启动 DDBOT；未配置它不影响维基监控和官方投递。

管理指令需要先绑定身份，并通过既有管理员配置判定权限。官方 OpenID 不会自动取得群管理员权限。维护者可用 `qq_official/pair_user.py --qq <QQ号> --group <群号>` 生成限定群范围的一次性绑定码，再由对应用户发送 `/绑定 <绑定码>` 完成绑定。

## 测试

在 Linux 上运行：

```bash
pip install -r requirements.txt pytest pytest-asyncio
export PYTHONPATH="$PWD:$PWD/qq_official"
pytest tests
python -m unittest discover -s qq_official -p 'test_*.py'
```

测试使用本地样本和模拟接口，不需要向 QQ 群发送消息。Unix socket 和 POSIX 信号相关测试不能直接在 Windows 上运行。

## 许可

本项目采用 [MIT License](LICENSE) 开源。
