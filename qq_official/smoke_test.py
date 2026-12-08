"""Explicit, opt-in group delivery test. Default execution sends nothing."""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path

import httpx
from qqbot_agent_sdk import MediaUploader, QQApiClient

from sender import OfficialGroupSender


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--group", action="append", help="Test only specified verified legacy group IDs")
    args = parser.parse_args()
    records = json.loads(args.bindings.read_text(encoding="utf-8"))
    if args.group:
        if any(group_id not in records for group_id in args.group):
            raise SystemExit("Requested group is not in the verified bindings")
        records = {group_id: records[group_id] for group_id in args.group}
    bindings = {key: value["group_openid"] for key, value in records.items()}
    if not records or any(not value for value in bindings.values()):
        raise SystemExit("Missing verified group bindings")
    if not args.image.is_file():
        raise SystemExit("Test image does not exist")
    for value in records.values():
        print(f"{'SEND' if args.send else 'DRY RUN'}: {value['name']}: 1 text + 1 image", flush=True)
    if not args.send:
        return
    app_id = os.environ.get("QQ_OFFICIAL_APP_ID", "").strip()
    secret = os.environ.get("QQ_OFFICIAL_APP_SECRET", "").strip()
    if not app_id or not secret:
        raise SystemExit("Official QQ credentials are not configured")
    async def inspect_failure(response):
        if response.status_code >= 400:
            await response.aread()
            try:
                data = response.json()
            except ValueError:
                data = {}
            safe = {"http_status": response.status_code,
                    "code": data.get("code"), "message": data.get("message")}
            print("Official QQ rejected request: " + json.dumps(safe, ensure_ascii=False), flush=True)

    async with httpx.AsyncClient(timeout=60, event_hooks={"response": [inspect_failure]}) as http:
        api = QQApiClient(app_id=app_id, client_secret=secret)
        api.setup(http)
        await api.ensure_token()
        uploader = MediaUploader(api_client=api, http_client=http)
        sender = OfficialGroupSender(api, uploader, bindings)
        for group_id in records:
            await sender(group_id, "👀")
            print(f"Text accepted: {records[group_id]['name']}", flush=True)
            await asyncio.sleep(4)
            await sender(group_id, "", image_path=str(args.image))
            print(f"Image accepted: {records[group_id]['name']}", flush=True)
            await asyncio.sleep(4)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as exc:
        # API exceptions may include request details. Do not echo them.
        raise SystemExit(f"Delivery test stopped ({type(exc).__name__}); inspect status privately") from None
