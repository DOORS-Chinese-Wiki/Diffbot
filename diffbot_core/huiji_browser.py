"""Read the approved Huiji API through its manually verified browser session."""
import asyncio
import json
from urllib.parse import urlencode, urlsplit

LOCK = asyncio.Lock()
HOST = 'thebrokenscript.huijiwiki.com'


def validate(api_url,query,endpoint):
    url = urlsplit(api_url)
    cdp = urlsplit(endpoint)
    if url.scheme != 'https' or url.hostname != HOST or url.path != '/api.php' or url.query or url.fragment or url.username or url.port:
        raise ValueError('Unapproved browser API target')
    if query.get('action') not in ('query','compare'):
        raise ValueError('Browser API is read-only')
    if cdp.scheme != 'http' or cdp.hostname != '127.0.0.1' or cdp.port != 9227 or cdp.username or cdp.query or cdp.fragment or cdp.path not in ('','/'):
        raise ValueError('Browser control must use the approved local endpoint')


async def browser_json(api_url,query,endpoint,timeout):
    validate(api_url,query,endpoint)
    from playwright.async_api import async_playwright
    async with LOCK:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(endpoint,timeout=timeout*1000)
            page = None
            try:
                if not browser.contexts:
                    raise RuntimeError('Verified browser session is unavailable')
                page = await browser.contexts[0].new_page()
                response = await page.goto(api_url+'?'+urlencode(query),wait_until='domcontentloaded',timeout=timeout*1000)
                if response is None or response.status != 200 or urlsplit(page.url).hostname != HOST:
                    raise RuntimeError('Browser API requires manual verification')
                data = json.loads(await page.locator('body').inner_text(timeout=timeout*1000))
                if not isinstance(data,dict):
                    raise ValueError('Browser API returned invalid JSON')
                return data
            finally:
                try:
                    if page is not None:await page.close()
                finally:
                    await browser.close()
