"""One-time linking of an official openid to an existing DDBOT QQ identity."""
import hashlib
import json
import secrets
import time


class Identity:
    def __init__(self,db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS pairings(hash TEXT PRIMARY KEY,qq TEXT,groups_json TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS identities(openid TEXT PRIMARY KEY,qq TEXT,groups_json TEXT);
        """)

    def create(self,qq,groups,minutes=30):
        code = secrets.token_hex(8)
        self.db.execute("INSERT INTO pairings VALUES(?,?,?,?)",(hashlib.sha256(code.encode()).hexdigest(),str(qq),json.dumps(groups),time.time()+60*minutes))
        self.db.commit()
        return code

    def claim(self,code,openid,gid):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            digest = hashlib.sha256(code.encode()).hexdigest()
            row = self.db.execute("SELECT qq,groups_json,expires FROM pairings WHERE hash=?",(digest,)).fetchone()
            if not row or row[2]<time.time() or gid not in json.loads(row[1]):
                raise ValueError("Invalid, expired, or out-of-scope pairing code")
            self.db.execute("INSERT OR REPLACE INTO identities VALUES(?,?,?)",(openid,row[0],row[1]))
            self.db.execute("DELETE FROM pairings WHERE hash=?",(digest,))
            self.db.commit()
            return row[0]
        except Exception:
            self.db.rollback();raise

    def lookup(self,openid,gid):
        row = self.db.execute("SELECT qq,groups_json FROM identities WHERE openid=?",(openid,)).fetchone()
        return row[0] if row and gid in json.loads(row[1]) else None
