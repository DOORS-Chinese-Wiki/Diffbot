"""Review the DOORS Wiki group admission question via the official QQ API."""
import asyncio
import hashlib
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlencode

GROUP = os.environ.get('QQ_JOIN_REVIEW_GROUP', '').strip()
QUESTION = os.environ.get('QQ_JOIN_REVIEW_QUESTION', '你的维基账号名称')
WIKI_API = os.environ.get('QQ_JOIN_REVIEW_WIKI_API', 'https://zh.doorsgame.wiki/w/api.php').strip()
LOG = logging.getLogger(__name__)


def username(request):
    if request.get('apply_source') != 'self_apply' or request.get('bot') is not False or request.get('risk_tips'):
        return None
    verify = request.get('verify_info')
    if not isinstance(verify, dict) or verify.get('method') != 'admin_review_qa':
        return None
    answers = verify.get('review_qa_list')
    if not isinstance(answers, list) or len(answers) != 1 or not isinstance(answers[0], dict):
        return None
    question, answer = answers[0].get('question'), answers[0].get('answer')
    if question != QUESTION or not isinstance(answer, str):
        return None
    answer = answer.strip()
    if not answer or len(answer.encode('utf-8')) > 255 or any(c in answer for c in '|\r\n\t\x00'):
        return None
    return answer


async def wiki_exists(http, name):
    response = await http.get(WIKI_API, params={
        'action': 'query', 'list': 'users', 'ususers': name, 'format': 'json', 'formatversion': 2,
    }, headers={'User-Agent': 'DOORSWiki/1.0 (https://zh.doorsgame.wiki; group admission)'}, timeout=10)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get('query', {}).get('users') if isinstance(payload, dict) and 'error' not in payload else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError('Unexpected MediaWiki users response')
    row = rows[0]
    if not isinstance(row.get('name'), str):
        raise ValueError('MediaWiki omitted username')
    if row.get('missing') is True or row.get('invalid') is True:
        return False
    if type(row.get('userid')) is int and row['userid'] > 0:
        return True
    raise ValueError('MediaWiki omitted account status')


class AdminNotice:
    def __init__(self, api, directory, recipient, group_openid):
        self.api = api
        self.path = Path(directory) / 'join-review-notices.db'
        self.recipient = recipient if re.fullmatch(r'[A-Fa-f0-9]{32}', recipient or '') else None
        self.base = '/v2/groups/' + quote(group_openid, safe='') + '/approval_join_request/'

    async def __call__(self, request_id, member, *, risk=False, apply_at=None):
        if not self.recipient:
            return False
        identity = f'{member}:{apply_at}' if apply_at else request_id
        key = hashlib.sha256(f'{GROUP}:{identity}:{self.recipient}'.encode()).hexdigest()
        token = secrets.token_hex(16)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS review_cards (
                key TEXT PRIMARY KEY, token TEXT UNIQUE, recipient TEXT NOT NULL,
                member TEXT NOT NULL, request_id TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL)''')
            if not any(column[1] == 'apply_at' for column in db.execute('PRAGMA table_info(review_cards)')):
                db.execute('ALTER TABLE review_cards ADD COLUMN apply_at TEXT')
            db.execute("UPDATE review_cards SET member='', request_id='' WHERE expires <= ? AND request_id != ''", (time.time(),))
            new = db.execute("INSERT OR IGNORE INTO review_cards VALUES (?, ?, ?, ?, ?, ?, 'sending', ?)",
                             (key, token, self.recipient, member, request_id, time.time() + 86400, apply_at)).rowcount
            db.commit()
            if not new:
                return False
            buttons = [{
                'id': op,
                'render_data': {'label': label, 'style': 0},
                'action': {'type': 1, 'data': f'wiki-join:{token}:{op}',
                           'permission': {'type': 0, 'specify_user_ids': [self.recipient]},
                           'modal': {'content': f'确认{label}？'}},
            } for op, label in [('approve', '同意入群'), ('decline', '拒绝申请')]]
            detail = 'QQ 风险提示：请人工核对。' if risk else '未查到申请人填写的维基账号。'
            result = await self.api.request('POST', f'/v2/users/{self.recipient}/messages', {
                'msg_type': 2,
                'markdown': {'content': '### 入群申请待审\n\nDOORS 中文维基交流群\n\n' + detail},
                'keyboard': {'content': {'rows': [{'buttons': buttons}]}},
            })
            if not isinstance(result, dict) or not isinstance(result.get('id'), str) or not result['id']:
                return False
            db.execute("UPDATE review_cards SET state='ready' WHERE key = ?", (key,))
            db.commit()
        return True

    async def interaction(self, event):
        if not isinstance(event, dict):
            return
        data = event.get('data')
        resolved = data.get('resolved') if isinstance(data, dict) else None
        value = resolved.get('button_data') if isinstance(resolved, dict) else None
        if event.get('type') != 11 or not isinstance(value, str) or not value.startswith('wiki-join:'):
            return
        interaction_id = event.get('id')
        if not isinstance(interaction_id, str) or not interaction_id:
            return
        code = 1
        try:
            async with asyncio.timeout(2):
                code = await self.decide(event, value)
        except Exception as exc:
            LOG.warning('Join review decision not confirmed: %s', type(exc).__name__)
        try:
            await self.api.request('PUT', '/interactions/' + quote(interaction_id, safe=''), {'code': code})
        except Exception as exc:
            LOG.warning('Join review interaction acknowledgement failed: %s', type(exc).__name__)

    async def decide(self, event, value):
        if not self.recipient or event.get('scene') != 'c2c' or event.get('user_openid') != self.recipient:
            return 4
        match = re.fullmatch(r'wiki-join:([0-9a-f]{32}):(approve|decline)', value)
        if not match or not self.path.is_file():
            return 1
        token, op = match.groups()
        if event['data']['resolved'].get('button_id') != op:
            return 1
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT member, request_id, expires, state, apply_at FROM review_cards WHERE token=? AND recipient=?',
                             (token, self.recipient)).fetchone()
            if not row or row[2] <= time.time():
                return 1
            member, request_id, _, state, apply_at = row
            if state != 'ready':
                return 3 if state == 'done' else 1
            if apply_at:
                request_id = await self.current_request_id(member, apply_at)
                if not request_id:
                    return 1
            claimed = db.execute("UPDATE review_cards SET state='processing' WHERE token=? AND state='ready'", (token,)).rowcount
            db.commit()
            if not claimed:
                return 2
            body = {'op': op, 'join_request_id': request_id}
            if op == 'decline':
                body['reject_reason'] = '入群申请未通过。请核对维基用户名后重新申请。'
            await self.api.request('POST', self.base + quote(member, safe=''), body)
            db.execute("UPDATE review_cards SET state='done', member='', request_id='' WHERE token=?", (token,))
            db.commit()
        return 0

    async def current_request_id(self, member, apply_at):
        endpoint = self.base.removesuffix('/approval_join_request/') + '/join_request_list?'
        query = {'limit': 50}
        for _ in range(2):
            page = await self.api.request('GET', endpoint + urlencode(query))
            for request in page.get('list', []):
                if request.get('member_openid') == member and request.get('apply_at') == apply_at:
                    return request.get('join_request_id')
            cursor = page.get('next_cursor')
            if not cursor or cursor == query.get('cursor'):
                break
            query['cursor'] = cursor
        return None


async def review_once(api, http, bindings, *, apply=False, notify_admin=None):
    group = bindings.get(GROUP, {}).get('group_openid')
    if not group:
        raise ValueError('Admission group is not bound')
    base = '/v2/groups/' + quote(group, safe='')
    cursor = ''
    cursors = set()
    seen = set()
    candidates = []
    totals = dict(approve=0, notified=0, manual=0, errors=0)
    for _ in range(5):
        query = {'limit': 20}
        if cursor:
            query['cursor'] = cursor
        page = await api.request('GET', base + '/join_request_list?' + urlencode(query))
        if not isinstance(page, dict) or not isinstance(page.get('list'), list):
            raise ValueError('Unexpected QQ admission list')
        for request in page['list']:
            if not isinstance(request, dict):
                continue
            req, member = request.get('join_request_id'), request.get('member_openid')
            if not isinstance(req, str) or not req or not isinstance(member, str) or not member or req in seen:
                continue
            seen.add(req)
            if request.get('apply_source') == 'self_apply' and request.get('bot') is False and request.get('risk_tips'):
                candidates.append((req, member, None, request.get('apply_at')))
                continue
            name = username(request)
            if name is None:
                totals['manual'] += 1
                continue
            candidates.append((req, member, name, request.get('apply_at')))
        cursor = page.get('next_cursor')
        if not isinstance(cursor, str) or not cursor or cursor in cursors:
            break
        cursors.add(cursor)
    for req, member, name, apply_at in candidates[:20]:
        try:
            if name is None:
                totals['manual'] += 1
                if apply and notify_admin is not None and await notify_admin(req, member, risk=True, apply_at=apply_at):
                    totals['notified'] += 1
                continue
            exists = await wiki_exists(http, name)
            if not exists:
                if apply and notify_admin is not None and await notify_admin(req, member, apply_at=apply_at):
                    totals['notified'] += 1
                totals['manual'] += 1
                continue
            if apply:
                body = {'op': 'approve', 'join_request_id': req}
                await api.request('POST', base + '/approval_join_request/' + quote(member, safe=''), body)
            totals['approve'] += 1
        except Exception as exc:
            totals['errors'] += 1
            LOG.warning('Join review left pending: %s', type(exc).__name__)
    return totals


async def poll_reviews(api, http, bindings, notify_admin):
    while True:
        try:
            totals = await review_once(api, http, bindings, apply=True, notify_admin=notify_admin)
            if totals['approve'] or totals['notified'] or totals['errors']:
                LOG.info('Join review: %s', totals)
        except Exception as exc:
            LOG.warning('Join review poll failed: %s', type(exc).__name__)
        await asyncio.sleep(60)
