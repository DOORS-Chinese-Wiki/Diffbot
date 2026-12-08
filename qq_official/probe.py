"""Validate official QQ credentials and gateway without sending messages."""
import asyncio
import os

import httpx
from qqbot_agent_sdk import QQApiClient


async def main():
    app_id = os.environ.get("QQ_OFFICIAL_APP_ID", "").strip()
    secret = os.environ.get("QQ_OFFICIAL_APP_SECRET", "").strip()
    if not app_id or not secret:
        raise SystemExit("Missing QQ_OFFICIAL_APP_ID / QQ_OFFICIAL_APP_SECRET")
    async with httpx.AsyncClient(timeout=30) as http:
        api = QQApiClient(app_id=app_id, client_secret=secret)
        api.setup(http)
        try:
            await api.ensure_token()
            gateway = await api.get_gateway_url()
        except Exception as exc:
            # SDK exceptions may contain request data: never print credentials.
            raise SystemExit(f"Official QQ authentication/gateway failed ({type(exc).__name__})") from None
        if not gateway.startswith("wss://"):
            raise SystemExit("Official QQ gateway did not return a secure WebSocket URL")
        print("Official QQ authentication and gateway lookup OK; no messages sent.")


if __name__ == "__main__":
    asyncio.run(main())
