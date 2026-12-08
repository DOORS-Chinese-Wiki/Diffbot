"""Start the existing monitor/plugin without BotClient or a NapCat login."""
import asyncio
import importlib.util
import logging
import os
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

from aiohttp import ClientSession, ClientTimeout, UnixConnector


class LegacyQQ:
    def __init__(self, directory):
        self.directory = Path(directory)

    async def send(self, gid, message):
        connector = UnixConnector(path=str(self.directory/'ddbot-proxy.sock'))
        async with ClientSession(connector=connector, timeout=ClientTimeout(total=30)) as client:
            async with client.post('http://localhost/legacy-action', json={
                    'action':'send_group_msg', 'params':{'group_id':int(gid), 'message':message}}) as response:
                response.raise_for_status()
                result = await response.json()
                if result.get('status') != 'ok' or result.get('retcode', 0) != 0:
                    raise RuntimeError('Legacy QQ delivery failed')
                return result

    async def send_group_text(self, gid, text):
        return await self.send(gid, [{'type':'text','data':{'text':text}}])

    async def send_group_image(self, gid, image):
        return await self.send(gid, [{'type':'image','data':{'file':image}}])


def plugin_class(root):
    root = Path(root)
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location('standalone_diffbot_plugin', root/'plugins/diffbot/main.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    class StandalonePlugin(module.DiffBotPlugin):
        @property
        def api(self):
            return self._standalone_api
    return StandalonePlugin


async def main():
    cls = plugin_class(os.environ.get('DIFFBOT_ROOT', str(Path(__file__).resolve().parents[1])))
    plugin = object.__new__(cls)
    directory = os.environ.get('QQ_OFFICIAL_DATA', '/var/lib/diffbot-qq-official')
    plugin._standalone_api = SimpleNamespace(qq=LegacyQQ(directory))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    await plugin.on_load()
    try:
        logging.getLogger(__name__).info('Wiki monitors and commands started without legacy QQ login')
        await stop.wait()
    finally:
        await plugin.on_close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    asyncio.run(main())
