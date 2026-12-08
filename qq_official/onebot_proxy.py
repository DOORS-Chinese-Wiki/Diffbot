"""Keep the original DDBOT/NapCat transport alive independently of QQ OpenAPI."""
import asyncio
import json
import logging
import os
import signal
from pathlib import Path

from ddbot_bridge import DDBotBridge
from bindings import load_bindings


async def main():
    directory = Path(os.environ.get("QQ_OFFICIAL_DATA","/var/lib/diffbot-qq-official"))
    bindings = load_bindings(directory)
    bridge = DDBotBridge(None,directory,bindings,recover=False)
    stop = asyncio.Event()
    for signum in (signal.SIGTERM,signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(signum,stop.set)
    await bridge.start(proxy=True,worker=False)
    try:
        await stop.wait()
    finally:
        await bridge.stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())
