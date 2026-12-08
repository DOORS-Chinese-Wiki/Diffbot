"""Official-first routing with fallback only when no official send is uncertain."""
import asyncio
import json
import logging
import sqlite3
import time
from contextlib import closing

LOG = logging.getLogger("official-routing")


class OfficialFirst:
    def __init__(self, bridge):
        self.bridge = bridge
        bridge.db.execute("CREATE TABLE IF NOT EXISTS official_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT UNIQUE, gid TEXT)")
        bridge.db.commit()

    def available(self):
        try:
            state = json.loads((self.bridge.directory / "status.json").read_text())
            return bool(state.get("connected") and state.get("ddbot_bridge") and
                        max(state.get("last_heartbeat_ack", 0), state.get("connected_at", 0)) > time.time() - 45)
        except (OSError, ValueError, TypeError):
            return False

    def safe_to_fallback(self, job):
        path = self.bridge.directory / "delivery.db"
        if not path.exists():
            return True
        with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='parts'").fetchone():
                return True
            return db.execute("SELECT COUNT(*) FROM parts WHERE job=? AND state IN ('sending','sent','uncertain')", (job,)).fetchone()[0] == 0

    async def dispatch(self, action, backend, napcat, pending, timeout=100):
        gid = str(action["params"]["group_id"])
        official_only = self.bridge.bindings.get(gid, {}).get("official_only") is True
        async def unavailable():
            await backend.send_json({"status":"failed", "retcode":1501, "data":None,
                "message":"Official sender unavailable", "echo":action.get("echo")})
        if not self.available():
            if official_only:
                await unavailable()
                return
            LOG.warning("Official sender unavailable; routing group=%s to NapCat", gid)
            await napcat.send_json(action)
            return
        job = self.bridge.enqueue(gid, action["params"].get("message", []))
        deadline = time.monotonic() + timeout
        while True:
            state, error = self.bridge.db.execute("SELECT state,error FROM jobs WHERE id=?", (job,)).fetchone()
            if state == "sent":
                self.bridge.db.execute("INSERT OR IGNORE INTO official_messages(job,gid) VALUES(?,?)", (job,gid))
                self.bridge.db.commit()
                key = self.bridge.db.execute("SELECT id FROM official_messages WHERE job=?", (job,)).fetchone()[0]
                await backend.send_json({"status":"ok", "retcode":0, "data":{"message_id":-100000000-key}, "echo":action.get("echo")})
                LOG.info("Official primary delivered; group=%s job=%s", gid, job)
                return
            if state == "failed":
                if official_only and self.safe_to_fallback(job):
                    await unavailable()
                    return
                if self.safe_to_fallback(job):
                    self.bridge.db.execute("UPDATE jobs SET state='fallback-sending' WHERE id=? AND state='failed'", (job,))
                    self.bridge.db.commit()
                    pending[str(action.get("echo"))] = job
                    await napcat.send_json(action)
                    LOG.warning("Official rejected before delivery; NapCat fallback group=%s job=%s code=%s", gid,job,error)
                    return
                state = "uncertain"
            expired = time.monotonic() >= deadline
            if state == "queued" and (expired or not self.available()):
                if official_only:
                    changed = self.bridge.db.execute("UPDATE jobs SET state='failed',error='official worker unavailable before send' WHERE id=? AND state='queued'", (job,)).rowcount
                    self.bridge.db.commit()
                    if changed:
                        await unavailable()
                        return
                    continue
                changed = self.bridge.db.execute("UPDATE jobs SET state='fallback-sending',error='official worker unavailable before send' WHERE id=? AND state='queued'", (job,)).rowcount
                self.bridge.db.commit()
                if changed:
                    pending[str(action.get("echo"))] = job
                    await napcat.send_json(action)
                    return
            elif state == "uncertain" or expired:
                # A sent part or an in-flight request can already be visible in QQ.
                # Do not turn an unknown outcome into a second visible message.
                await backend.send_json({"status":"failed", "retcode":1500, "data":None,
                    "message":"Official delivery outcome requires review; duplicate fallback suppressed", "echo":action.get("echo")})
                LOG.error("Official outcome requires review; group=%s job=%s state=%s",gid,job,state)
                return
            await asyncio.sleep(0.1)

    def fallback_result(self, job, event):
        success = event.get("status") == "ok" and event.get("retcode",0) == 0
        self.bridge.db.execute("UPDATE jobs SET state=?,body=CASE WHEN ? THEN '[]' ELSE body END WHERE id=?",
            ("napcat-sent" if success else "napcat-failed", int(success),job))
        self.bridge.db.commit()
