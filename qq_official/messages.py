"""Short, user-facing messages, independent of the transport in use."""

BIND_OK = "绑定成功。"
BIND_INVALID = "绑定码无效或已过期，请重新获取。"
BIND_REQUIRED = "请先绑定账号，再管理订阅。"
TEMPORARILY_UNAVAILABLE = "暂时无法处理，请稍后再试。"
HELP = """## 使用帮助

- 查看订阅：/list
- 添加订阅：/watch
- 取消订阅：/unwatch
- 订阅设置：/config
- 查看状态：/status

维基相关：
- 查看站点订阅：/wiki list
- 查看最近编辑：/recent
- 查询页面差异：/diff 页面名
- 查看图文差异：/check
- 查看详细用法：/help wiki

管理订阅前，请先用 /绑定 绑定码 绑定账号。"""


def service_status(connected):
    if isinstance(connected,bool):
        return "## 服务状态\n\n" + ("消息服务正常。" if connected else "消息连接已断开。")
    data = connected
    lines = ['## 服务状态','', '消息连接：'+('正常' if data['connected'] else '已断开')]
    if 'uptime' in data:
        minutes = data['uptime']//60
        days,hours = divmod(minutes//60,24)
        lines.append('本次运行：'+(f'{days}天 ' if days else '')+f'{hours}小时 {minutes%60}分钟')
    if 'wikis' in data:
        enabled,paused = data['wikis']
        lines.append(f'本群维基订阅：{enabled}个启用'+(f'，{paused}个暂停' if paused else ''))
    lines.append('本群今日发送：'+(str(data['sent'])+'条' if 'sent' in data else '暂无记录'))
    lines.append(f"待发送：{data['queued']}条")
    lines.append(f"今日失败或待核实：{data['failed']}条")
    lines.append('最近推送：'+(data['last_push'] or '暂无记录'))
    return '\n'.join(lines)
