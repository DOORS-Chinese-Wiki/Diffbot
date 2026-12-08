"""Validate Markdown/buttons with exactly the user-approved text and picture."""
import argparse
import asyncio
import json
import logging
import os
import time
from pathlib import Path

import httpx
from qqbot_agent_sdk import QQApiClient

from delivery import APIRejection, Delivery, safe_response


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings",type=Path,required=True)
    parser.add_argument("--image",type=Path,required=True)
    parser.add_argument("--send",action="store_true")
    args = parser.parse_args()
    bindings = json.loads(args.bindings.read_text(encoding="utf-8"))
    if not args.send:
        print(f"DRY RUN: {len(bindings)} groups, Markdown 👀 + approved picture + command buttons")
        return
    async with httpx.AsyncClient(timeout=60,event_hooks={"response":[safe_response]}) as http:
        api = QQApiClient(app_id=os.environ["QQ_OFFICIAL_APP_ID"],client_secret=os.environ["QQ_OFFICIAL_APP_SECRET"])
        api.setup(http)
        directory = Path(os.environ.get("QQ_OFFICIAL_DATA","/var/lib/diffbot-qq-official"))
        delivery = Delivery(api,http,directory,bindings)
        run = str(time.time_ns())
        try:
            for gid,group in bindings.items():
                await delivery.deliver("md-test-"+run+gid,gid,markdown="👀")
                print("Markdown/buttons accepted: "+group["name"],flush=True)
                await delivery.deliver("md-image-"+run+gid,gid,message=[{"type":"image","data":{"file":str(args.image.resolve())}}])
                print("Markdown image/buttons accepted: "+group["name"],flush=True)
        finally:
            delivery.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except APIRejection as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Markdown test failed: "+type(error).__name__) from None
