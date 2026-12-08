import sys
from pathlib import Path
import unittest
from unittest.mock import AsyncMock,Mock,MagicMock,patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diffbot_core.huiji_browser import validate,browser_json,HOST

API = 'https://'+HOST+'/api.php'
CDP = 'http://127.0.0.1:9227'


class BrowserValidationTests(unittest.TestCase):
    def test_only_approved_read_only_api_and_local_browser_are_allowed(self):
        validate(API,{'action':'query'},CDP)
        validate(API,{'action':'compare'},CDP)
        for api in ['https://example.com/api.php',API+'?action=edit','http://'+HOST+'/api.php',API+'/edit']:
            with self.assertRaises(ValueError):validate(api,{'action':'query'},CDP)
        for action in ['edit','login','delete']:
            with self.assertRaises(ValueError):validate(API,{'action':action},CDP)
        for endpoint in ['http://0.0.0.0:9227','http://127.0.0.1:9222','https://example.com']:
            with self.assertRaises(ValueError):validate(API,{'action':'query'},endpoint)


class BrowserReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_challenge_does_not_become_a_success_and_page_is_closed(self):
        page=Mock(url=API);page.goto=AsyncMock(return_value=Mock(status=403));page.close=AsyncMock()
        browser=Mock(contexts=[Mock(new_page=AsyncMock(return_value=page))]);browser.close=AsyncMock()
        playwright=Mock(chromium=Mock(connect_over_cdp=AsyncMock(return_value=browser)))
        context=MagicMock(__aenter__=AsyncMock(return_value=playwright),__aexit__=AsyncMock(return_value=False))
        with patch('playwright.async_api.async_playwright',return_value=context):
            with self.assertRaises(RuntimeError):await browser_json(API,{'action':'query'},CDP,15)
        page.close.assert_awaited_once();browser.close.assert_awaited_once()

    async def test_json_data_is_returned_without_exporting_cookies(self):
        page=Mock(url=API);page.goto=AsyncMock(return_value=Mock(status=200));page.close=AsyncMock()
        page.locator.return_value.inner_text=AsyncMock(return_value='{"query":{"recentchanges":[]}}')
        browser=Mock(contexts=[Mock(new_page=AsyncMock(return_value=page))]);browser.close=AsyncMock()
        playwright=Mock(chromium=Mock(connect_over_cdp=AsyncMock(return_value=browser)))
        context=MagicMock(__aenter__=AsyncMock(return_value=playwright),__aexit__=AsyncMock(return_value=False))
        with patch('playwright.async_api.async_playwright',return_value=context):
            self.assertEqual(await browser_json(API,{'action':'query'},CDP,15),{'query':{'recentchanges':[]}})
        browser.contexts[0].cookies.assert_not_called()
        page.close.assert_awaited_once()
