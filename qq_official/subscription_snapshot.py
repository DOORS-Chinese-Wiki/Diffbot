"""Read persisted subscriptions without opening or writing DDBOT's live database."""
import io
import json
import os
from pathlib import Path

PLATFORMS = {
    'ConcernState': ('bilibili', 'UserInfo'),
    'twitterGroupConcernState': ('twitter', 'TwitterUserInfo'),
    'YoutubeConcernState': ('youtube', 'YoutubeUserInfo'),
    'weiboGroupConcernState': ('weibo', 'WeiboUserInfo'),
    'acfunGroupConcernState': ('acfun', 'AcfunUserInfo'),
    'douyinGroupConcernState': ('douyin', 'DouyinUserInfo'),
}


def records(data):
    """Replay complete RESP commands; never accept a partial/corrupt snapshot."""
    stream = io.BytesIO(data)
    state = {}
    while stream.tell() < len(data):
        header = stream.readline()
        if not header.startswith(b'*') or not header.endswith(b'\r\n'):
            raise ValueError('Invalid database command')
        count = int(header[1:-2])
        if not 1 <= count <= 32:
            raise ValueError('Invalid argument count')
        args = []
        for _ in range(count):
            header = stream.readline()
            if not header.startswith(b'$') or not header.endswith(b'\r\n'):
                raise ValueError('Invalid database argument')
            size = int(header[1:-2])
            if not 0 <= size <= len(data):
                raise ValueError('Invalid argument size')
            value = stream.read(size)
            if len(value) != size or stream.read(2) != b'\r\n':
                raise ValueError('Incomplete database snapshot')
            args.append(value.decode('utf-8'))
        command = args[0].lower()
        if command == 'set' and len(args) >= 3:
            # Expiring records are not needed for subscription or permission state.
            state[args[1]] = args[2] if len(args) == 3 else None
        elif command == 'del' and len(args) == 2:
            state.pop(args[1], None)
        elif command == 'flushdb' and len(args) == 1:
            state.clear()
        else:
            raise ValueError('Unsupported database command')
    return state


def subscription_list(gid, path=None):
    path = path or os.environ.get('QQ_DDBOT_DATABASE', '/opt/ddbot-wsa/.lsp.db')
    gid = str(gid)
    if not gid.isdecimal():
        raise ValueError('Invalid group')
    # A writer may be appending a record. Retry a fresh read, without locking its DB.
    for attempt in range(3):
        try:
            with Path(path).open('rb') as source:
                data = source.read(32 * 1024 * 1024 + 1)
            if len(data) > 32 * 1024 * 1024:
                raise ValueError('Database snapshot too large')
            state = records(data)
            break
        except ValueError:
            if attempt == 2:
                raise
    for key in ('GlobalEnable:list', 'GroupEnable:' + gid + ':list'):
        if key in state and state[key] != 'enable':
            raise ValueError('List command is disabled')
    groups = {}
    for prefix, (platform, info_prefix) in PLATFORMS.items():
        start = prefix + ':' + gid + ':'
        for key, kinds in sorted(state.items()):
            if not key.startswith(start):
                continue
            if kinds is None:
                raise ValueError('Expiring subscription is unsupported')
            if not kinds:
                continue
            uid = key[len(start):]
            info = json.loads(state.get(info_prefix + ':' + uid) or '{}')
            name = info.get('name') or info.get('Name') or uid
            clean = lambda value: ' '.join(str(value).split())
            groups.setdefault(platform, []).append(f'{clean(name)} {clean(uid)} {clean(kinds)}')
    blocks = ['订阅列表']
    for platform, rows in groups.items():
        blocks.append(platform + '订阅：\n' + '\n'.join(rows))
    return '\n\n'.join(blocks + ([] if groups else ['暂无订阅。']))
