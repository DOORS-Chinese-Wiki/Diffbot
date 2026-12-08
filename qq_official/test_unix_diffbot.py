import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import ClientSession, UnixConnector, web
from ddbot_bridge import DDBotBridge
from diffbot_transport import DiffBotTransport
from ingress import SharedIngress
from routing import OfficialFirst


@unittest.skipIf(os.name=='nt','Unix socket integration runs on the deployment host')
class UnixDiffBotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.directory=Path(self.temp.name)
        bindings={'123':{'group_openid':'openid'}}
        (self.directory/'group-bindings.json').write_text(json.dumps(bindings))
        self.bridge=DDBotBridge(None,self.directory,bindings)
        self.bridge.primary=OfficialFirst(self.bridge);self.bridge.primary.available=Mock(return_value=False)
        self.bridge.call_napcat=AsyncMock(return_value={'status':'ok','retcode':0,'data':{'message_id':987}})
        self.bridge.member_info=AsyncMock(return_value={'user_id':456,'role':'admin','nickname':'member'})
        self.bridge.self_id=789
        code=self.bridge.identities.create('456',['123']);self.bridge.identities.claim(code,'official-user','123')
        self.plugin=SimpleNamespace(_dispatch=AsyncMock(),api=SimpleNamespace(qq=Mock()))
        self.adapter=DiffBotTransport(self.plugin,self.directory);await self.adapter.start()
        ingress=SharedIngress(self.bridge);app=web.Application()
        app.router.add_post('/notification',ingress.notification);app.router.add_post('/wiki-command',ingress.wiki_command)
        self.runner=web.AppRunner(app);await self.runner.setup()
        await web.UnixSite(self.runner,str(self.directory/'ddbot-proxy.sock')).start()

    async def asyncTearDown(self):
        await self.runner.cleanup();await self.adapter.close();self.bridge.db.close();self.temp.cleanup()

    async def test_wiki_command_crosses_both_private_endpoints_with_verified_identity_once(self):
        async with ClientSession(connector=UnixConnector(path=str(self.directory/'ddbot-proxy.sock'))) as client:
            value={'gid':'123','user_id':'official-user','event_id':'test-event','command':'/wiki list'}
            for _ in range(2):
                async with client.post('http://localhost/wiki-command',json=value) as response:
                    self.assertEqual(response.status,200);self.assertTrue((await response.json())['accepted'])
        self.bridge.member_info.assert_awaited_once_with('123','456')
        self.plugin._dispatch.assert_awaited_once()
        root,event=self.plugin._dispatch.call_args.args
        self.assertEqual((root,event.data.user_id,event.data.sender.role),('wiki','456','admin'))

    async def test_wiki_notification_returns_real_backup_ack_over_unix_socket(self):
        await self.adapter.send('123','content')
        self.bridge.call_napcat.assert_awaited_once()
        self.plugin.api.qq.send_group_text.assert_not_called()
