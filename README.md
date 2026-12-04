# DiffBot

MediaWiki 变更监控与 QQ 群推送机器人，基于 [NcatBot](https://docs.ncatbot.xyz)（OneBot v11 / NapCat）和 MediaWiki Action API。

支持多站点按群订阅、Pillow Diff 图片卡片、聚合与限流防刷屏，以及将 Discord 频道和 Twitter 账号动态转发到 QQ 群。

## 功能

- **多站点订阅**：支持任意标准 MediaWiki Action API 站点（自建站、Miraheze、Fandom 等），可按群独立订阅，支持中英文模板、时区转换和 Bot 账号登录。
- **Diff 图片卡片**：用 Pillow 把词条差异渲染为深色红绿对比卡片，渲染或发送失败时自动回退为纯文本。
- **防刷屏与重试**：单轮变更达到阈值时自动合并摘要，每群独立令牌桶限流，长文本按行分段；首次启动只对齐游标不回填历史；API 返回 429 或 5xx 时指数退避重试。
- **过滤与监视**：支持按命名空间 ID、最小字节变动（`minbytes`）、用户名黑名单过滤，或启用页面白名单只推送指定页面。
- **Discord / Twitter 转发**：通过 Discord REST API 轮询文本/公告频道，通过 [RSSHub](https://docs.rsshub.app/) 订阅 Twitter 时间线并转发到指定 QQ 群。
- **群内热配置**：数据存放在 SQLite（WAL 模式，Schema v3 自动迁移）。YAML 配置文件只用于首次初始化，运行期间的站点增删、开关和过滤都通过 QQ 群指令实时生效并记录审计日志（`audit` 表）。

## 快速开始

### Docker Compose（推荐，Linux）

```bash
git clone https://github.com/DOORS-Chinese-Wiki/Diffbot.git
cd Diffbot
cp config.example.yaml config.yaml
cp .env.example .env
```

编辑 `.env` 填写机器人 QQ 号 `QQ_ACCOUNT`，编辑 `config.yaml` 填写 `bot_uin` 和管理员 QQ `root`，然后启动：

```bash
docker compose up -d --build
docker compose logs -f napcat
```

首次启动会在 NapCat 日志中打印二维码，用手机 QQ 扫码登录。容器以非 root 用户 `bot` 运行，自带心跳健康检查（`python -m diffbot_core.healthcheck`），收到 `SIGTERM` 时会先停止轮询、排空队列再关闭数据库。

### 本地运行（Linux / Windows）

需要 Python 3.12+：

```bash
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows
.venv\Scripts\activate

pip install -r requirements.txt
cp config.example.yaml config.yaml
```

按本地 NapCat 地址修改 `config.yaml` 中的 `ws_uri`（默认一般为 `ws://localhost:3001`）。可先跑离线检查脚本再启动：

```bash
python scripts/verify_zh_en.py
python main.py
```

## 配置

### 宿主配置（`config.yaml`）

配置 NcatBot、NapCat 连接与管理员：

```yaml
bot_uin: '10000'          # 机器人 QQ 号
root: '10001'             # 超级管理员 QQ 号
adapters:
  - type: napcat
    platform: qq
    enabled: true
    config:
      ws_uri: ws://localhost:3001   # NapCat WebSocket 地址
      ws_token: ""                  # 开启了 Token 校验时填写
plugin:
  load_plugin: true                 # 加载 plugins/ 下的插件
```

### 初始种子配置（`plugins/diffbot/config.yaml`）

仅在首次创建数据库时导入，后续修改统一保存在 `data/diffbot.db`：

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
  interval: 60         # 轮询间隔（秒）
  jitter: 5            # 随机抖动（秒）
  batch_limit: 50      # 单次拉取上限
  digest_threshold: 6  # 达到此条数后合并摘要

push:
  throttle_per_minute: 5   # 每群每分钟推送上限
  max_diff_lines: 12       # 卡片最多显示的 diff 行数
  visual: true             # 默认是否发送图片卡片
```

### 环境变量

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `DIFFBOT_CONFIG` | `config/diffbot.yaml` | DiffBot 配置文件路径 |
| `DIFFBOT_DATA_DIR` | `./data` | 数据库与心跳文件目录 |
| `DIFFBOT_ADMINS` | 空 | 额外的全局超级管理员 QQ（英文逗号分隔） |
| `DIFFBOT_DISCORD_TOKEN` | 空 | Discord Bot Token（用于 `/bridge`） |
| `DIFFBOT_RSSHUB_URL` | `https://rsshub.app` | RSSHub 实例地址（用于 Twitter 转发） |
| `DIFFBOT_NO_UVLOOP` | `0` | Linux 下设为 `1` 关闭 uvloop |

## 群指令

所有指令均支持带或不带 `/` 触发。群内订阅了多个站点时，可用 `@站点ID` 或 `--site 站点ID` 指定站点。

### 维基订阅（`/wiki`）

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/wiki list` | 查看本群已订阅站点与站点 ID | 所有人 |
| `/wiki add <URL> [选项]` | 校验 API 后添加站点并开始监控 | 群管理员 |
| `/wiki remove <站点ID>` | 退订站点（不会被种子配置重新恢复） | 群管理员 |
| `/wiki edit <站点ID> [选项]` | 修改站点名称、语言、时区、API 或轮询间隔 | 群管理员 |
| `/wiki enable\|disable <站点ID>` | 开启或暂停本群对该站点的推送 | 群管理员 |
| `/wiki delete <站点ID>` | 全局删除站点及全部订阅、游标与监视记录 | 超级管理员 |

`/wiki add` 与 `/wiki edit` 可选参数：`--lang <zh|en>`、`--name <名称>`、`--api <API_URL>`、`--user <用户名@机器人名:密码>`、`--interval <秒>`、`--digest <阈值>`。

### 页面白名单（`/page`）

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/page list [@站点]` | 查看本群监视页面列表 | 所有人 |
| `/page watch <页面标题> [@站点]` | 加入监视白名单（启用后只推送白名单内页面） | 群管理员 |
| `/page unwatch <页面标题> [@站点]` | 移出监视白名单 | 群管理员 |
| `/page clear [@站点]` | 清空监视白名单，恢复全站过滤规则 | 群管理员 |

### 过滤规则（`/filter`）

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/filter show [@站点]` | 查看当前过滤规则 | 所有人 |
| `/filter ns <0,1,10\|all> [@站点]` | 设置推送的命名空间 ID（`all` 不过滤） | 群管理员 |
| `/filter minbytes <数值> [@站点]` | 设置最小字节变化阈值 | 群管理员 |
| `/filter ignore <用户名> [@站点]` | 忽略指定编辑者（再次执行或加 `-` 前缀解除） | 群管理员 |

### 手动查询

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/diff <条目标题> [版本号] [@站点]` | 查询指定页面的版本差异 | 所有人 |
| `/recent [数量=5] [@站点]` | 查看站点最近更改 | 所有人 |

### Discord / Twitter 转发（`/bridge`）

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/bridge list` | 查看本群绑定的 Discord 与 Twitter 源 | 所有人 |
| `/bridge add <频道ID\|@推特Handle\|URL>` | 绑定并开启自动转发 | 群管理员 |
| `/bridge remove <源ID或Handle>` | 取消本群绑定 | 群管理员 |
| `/bridge enable\|disable <源ID>` | 暂停或恢复本群接收 | 群管理员 |
| `/bridge filter show [--source 源]` | 查看转发过滤规则 | 所有人 |
| `/bridge filter keyword <关键词>` | 设置关键词过滤（`-词` 移除，`all` 清空） | 群管理员 |
| `/bridge filter ignore <作者>` | 屏蔽指定作者（`-作者` 移除） | 群管理员 |
| `/bridge filter bots on\|off` | 是否过滤 Discord 机器人消息 | 群管理员 |
| `/bridge delete <源ID>` | 全局删除该动态源 | 超级管理员 |

### 机器人管理（`/bot`）

| 指令 | 说明 | 权限 |
| :--- | :--- | :--- |
| `/bot status` | 查看运行时间、订阅数和统计信息 | 所有人 |
| `/bot visual on\|off` | 切换图文卡片 / 纯文本推送 | 群管理员 |
| `/bot lang zh\|en` | 切换本群提示语言 | 群管理员 |
| `/bot admin add\|remove <QQ>` | 增删管理员白名单 | 超级管理员 |
| `/bot reload` | 重新读取种子配置并同步调度 | 超级管理员 |
| `/help [指令名]` | 按当前用户权限显示帮助 | 所有人 |

## 推送示例

关闭图文卡片（`/bot visual off`）或图片渲染回退时的纯文本格式：

```text
🚪 [DOORS 中文维基] 📝 页面「十字架」已更新
👤 编辑者: User:Seek
🕐 时间: 2026-10-31 14:20:15 CST
📊 变更: +312 字节
📝 摘要: 补充关于 50 关后柜内使用的机制描述

--- 变更详情 ---
🟩➕ 在特定房型中，持有十字架可直接压制突袭事件。
🟥➖ 旧版本中对部分怪物的效果存在偏差。

🔗 差异对比: https://zh.doorsgame.wiki/w/index.php?diff=11485&oldid=11480
```

## 目录结构

```text
plugins/diffbot/main.py     NcatBot 插件入口（消息分发、权限校验、指令路由）
diffbot_core/               核心逻辑
  ├── commands.py           指令定义、参数解析与帮助生成
  ├── manage.py             站点、订阅、过滤与审计写入
  ├── config.py             配置与数据模型
  ├── mw_api.py             MediaWiki API 异步客户端
  ├── monitor.py            维基轮询与去重路由
  ├── discord_api.py        Discord REST 客户端
  ├── rss_api.py            RSS/Atom 客户端（RSSHub）
  ├── repost.py             外部平台转载调度
  ├── repost_format.py      转载消息格式化
  ├── formatter.py          变更通知格式化
  ├── render.py             Pillow Diff 卡片渲染
  ├── i18n.py               中英文模板
  ├── pusher.py             令牌桶限流队列与发送
  ├── store.py              SQLite 存储与 Schema 迁移
  └── healthcheck.py        健康检查
```

## 开发与测试

```bash
pip install -e ".[dev]"
pytest
```

测试完全离线运行，不需要网络连接或 QQ 登录。

## 许可

本项目采用 [MIT License](LICENSE) 开源。
