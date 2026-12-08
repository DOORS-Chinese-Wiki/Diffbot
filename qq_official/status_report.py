"""Read current service and group delivery state without changing subscriptions."""
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOCAL = timezone(timedelta(hours=8))


def read_status(directory, db, gid, wiki_db=None, now=None):
    if wiki_db is None:
        import os
        wiki_db = Path(os.environ.get('DIFFBOT_DATA_DIR', '/opt/diffbot/data')) / 'diffbot.db'
    now = time.time() if now is None else now
    root = Path(directory)
    result = {'connected':False}
    try:
        state = json.loads((root/'status.json').read_text())
        result['connected'] = bool(state.get('connected') and state.get('ddbot_bridge') and
            max(state.get('last_heartbeat_ack',0),state.get('connected_at',0)) > now-45)
        if state.get('started_at'):
            result['uptime'] = max(0,int(now-state['started_at']))
    except (OSError,ValueError,TypeError):
        pass
    day = datetime.fromtimestamp(now,LOCAL).strftime('%Y-%m-%d')
    start = datetime.fromtimestamp(now,LOCAL).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    result['queued'] = db.execute("SELECT COUNT(*) FROM jobs WHERE gid=? AND state IN ('queued','sending')",(str(gid),)).fetchone()[0]
    row = db.execute("SELECT MAX(created) FROM jobs WHERE gid=? AND state='sent'",(str(gid),)).fetchone()
    result['last_push'] = datetime.fromtimestamp(row[0],LOCAL).strftime('%m-%d %H:%M:%S') if row[0] else None
    try:
        with closing(sqlite3.connect((root/'delivery.db').resolve().as_uri()+'?mode=ro',uri=True)) as delivery:
            result['sent'] = delivery.execute("SELECT COUNT(*) FROM parts WHERE gid=? AND day=? AND state='sent'",(str(gid),day)).fetchone()[0]
    except sqlite3.Error:
        pass
    result['failed'] = db.execute("SELECT COUNT(*) FROM jobs WHERE gid=? AND created>=? AND state IN ('failed','uncertain','napcat-failed')",(str(gid),start)).fetchone()[0]
    try:
        with closing(sqlite3.connect(Path(wiki_db).resolve().as_uri()+'?mode=ro',uri=True)) as wiki:
            rows = wiki.execute('SELECT s.enabled,COUNT(*) FROM subscriptions x JOIN sites s ON s.id=x.site_id WHERE x.group_id=? AND x.active=1 GROUP BY s.enabled',(str(gid),)).fetchall()
            counts = dict(rows)
            result['wikis'] = (counts.get(1,0),counts.get(0,0))
    except sqlite3.Error:
        pass
    return result
