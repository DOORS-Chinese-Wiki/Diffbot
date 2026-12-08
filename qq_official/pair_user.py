"""Create a scoped pairing code; requires access to the private bridge DB."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from identity import Identity

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--qq",required=True)
parser.add_argument("--group",action="append",required=True)
args = parser.parse_args()
directory = Path(os.environ.get("QQ_OFFICIAL_DATA","/var/lib/diffbot-qq-official"))
bindings = json.loads((directory/"group-bindings.json").read_text(encoding="utf-8"))
if not args.qq.isdigit() or any(gid not in bindings for gid in args.group):
    raise SystemExit("QQ identity or verified group scope is invalid")
with sqlite3.connect(directory/"ddbot-outbox.db") as db:
    print(Identity(db).create(args.qq,args.group))
