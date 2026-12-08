"""Official QQ gateway and optional DDBOT mirror, isolated from NapCat transport."""
import asyncio
import json
import logging
import os
import signal
import threading
import time
from pathlib import Path

import httpx
from qqbot_agent_sdk import EventParser, QQApiClient, WSCallbacks
from gateway import CompatibleWebSocket
from delivery import Delivery, safe_response
from ddbot_bridge import DDBotBridge
from bindings import load_bindings
from join_review import GROUP as REVIEW_GROUP, AdminNotice, poll_reviews

LOG = logging.getLogger("official-listener")


async def main():
    app_id = os.environ.get("QQ_OFFICIAL_APP_ID", "").strip()
    secret = os.environ.get("QQ_OFFICIAL_APP_SECRET", "").strip()
    if not app_id or not secret:
        raise SystemExit("Official QQ credentials are not configured")
    data = Path(os.environ.get("QQ_OFFICIAL_DATA", "/var/lib/diffbot-qq-official"))
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    ready = asyncio.Event()
    session = [None, None]
    lock = threading.Lock()
    status = {"connected": False, "mode": "receive-only", "started_at": time.time()}
    candidates = {}
    saved = data / "observed-chats.json"
    bridge = None
    delivery = None
    review_task = None
    notice = None
    review_clicks = set()
    enabled = os.environ.get("QQ_OFFICIAL_DDBOT_BRIDGE") == "1"
    status["mode"] = ("ddbot-official-first" if os.environ.get("QQ_DDBOT_ROUTING") == "official-first" else "ddbot-mirror") if enabled else "receive-only"
    if saved.exists():
        candidates = json.loads(saved.read_text(encoding="utf-8"))

    def write_json(name, value):
        target = data / name
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(target)

    def update(**fields):
        status.update(fields)
        write_json("status.json", status)

    def connected():
        loop.call_soon_threadsafe(lambda: update(connected=True, connected_at=time.time()))
        loop.call_soon_threadsafe(ready.set)
        LOG.info("Official QQ gateway is READY")

    def disconnected():
        loop.call_soon_threadsafe(lambda: update(connected=False))
        LOG.warning("Official QQ gateway disconnected; SDK will reconnect")

    def fatal(code, _message):
        loop.call_soon_threadsafe(lambda: update(connected=False, fatal_code=str(code)))
        loop.call_soon_threadsafe(stop.set)
        LOG.error("Official QQ gateway fatal code=%s", code)

    def get_session():
        with lock:
            return tuple(session)

    def set_session(sid, sequence):
        with lock:
            session[:] = [sid, sequence]

    async def inbound(kind, raw):
        try:
            event = EventParser.parse(kind, raw)
        except Exception as error:
            update(last_parse_error=type(error).__name__, last_parse_event=kind)
            LOG.error("Official QQ event parsing failed: %s event=%s", type(error).__name__, kind)
            return
        if event is None:
            LOG.warning("Official QQ message event could not be parsed: %s", kind)
            return
        # Only discovery metadata is retained, without message text or secrets.
        key = event.chat_scope + ":" + event.chat_id
        candidates[key] = {
            "scope": event.chat_scope, "chat_id": event.chat_id,
            "last_event": kind, "seen_at": time.time(),
        }
        write_json("observed-chats.json", candidates)
        update(last_event=kind, last_event_at=time.time(), observed_chats=len(candidates))
        LOG.info("Official QQ event received: %s scope=%s", kind, event.chat_scope)
        if bridge:
            try:
                await bridge.inbound(event)
            except Exception as error:
                LOG.error("Official command failed: %s",type(error).__name__)

    async with httpx.AsyncClient(timeout=60,event_hooks={"response":[safe_response]}) as http:
        api = QQApiClient(app_id=app_id, client_secret=secret)
        api.setup(http)
        try:
            await api.ensure_token()
            gateway = await api.get_gateway_url()
        except Exception as exc:
            raise SystemExit(f"Official QQ connection setup failed ({type(exc).__name__})") from None
        callbacks = WSCallbacks(
            on_message_event=inbound, on_connected=connected,
            on_disconnected=disconnected, on_fatal_error=fatal,
            get_token=api.ensure_token_sync, get_session=get_session,
            set_session=set_session, set_heartbeat_interval=lambda _interval: None,
            clear_token=api.clear_token, fail_pending=lambda _reason: None,
            get_gateway_url=api.get_gateway_url_sync,
            on_heartbeat_ack=lambda: loop.call_soon_threadsafe(
                lambda: update(last_heartbeat_ack=time.time())
            ),
        )
        class ObservedWebSocket(CompatibleWebSocket):
            def _handle_dispatch(self, kind, payload):
                # Observe event names only: never retain message bodies or tokens.
                loop.call_soon_threadsafe(
                    lambda: update(last_dispatch=kind, last_dispatch_at=time.time())
                )
                LOG.info("Official QQ dispatch received: %s", kind)
                if kind == 'INTERACTION_CREATE':
                    loop.call_soon_threadsafe(handle_review_click, payload)
                if kind == "GROUP_ADD_ROBOT" and payload.get("group_openid"):
                    chat_id = str(payload["group_openid"])
                    def observe_join():
                        candidates["group:" + chat_id] = {
                            "scope": "group", "chat_id": chat_id,
                            "last_event": kind, "seen_at": time.time(),
                        }
                        write_json("observed-chats.json", candidates)
                    loop.call_soon_threadsafe(observe_join)
                super()._handle_dispatch(kind, payload)

        def handle_review_click(payload):
            if notice is not None:
                task = asyncio.create_task(notice.interaction(payload))
                review_clicks.add(task)
                task.add_done_callback(review_clicks.discard)

        ws = ObservedWebSocket(callbacks=callbacks)
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        update()
        ws.start(gateway, loop)
        try:
            try:
                await asyncio.wait_for(ready.wait(), timeout=45)
            except TimeoutError:
                raise SystemExit("Official QQ gateway did not become READY within 45 seconds") from None
            if enabled:
                bindings = load_bindings(data)
                delivery = Delivery(api,http,data,bindings)
                bridge = DDBotBridge(delivery,data,bindings)
                await bridge.start(proxy=False,worker=True)
                update(ddbot_bridge=True)
            if os.environ.get('QQ_WIKI_JOIN_REVIEW') == '1':
                review_bindings = bindings if enabled else load_bindings(data)
                if REVIEW_GROUP in review_bindings:
                    review_notice = AdminNotice(api, data, os.environ.get('QQ_WIKI_JOIN_REVIEW_ADMIN_OPENID', '').strip(),
                                               review_bindings[REVIEW_GROUP]['group_openid'])
                    if not review_notice.recipient:
                        LOG.warning('Join review admin recipient missing; unknown accounts will stay pending')
                    notice = review_notice
                    review_task = asyncio.create_task(poll_reviews(api, http, review_bindings, review_notice))
                else:
                    LOG.warning('Join review is disabled: designated group has no binding')
            await stop.wait()
        finally:
            notice = None
            for task in review_clicks:
                task.cancel()
            await asyncio.gather(*review_clicks, return_exceptions=True)
            if review_task:
                review_task.cancel()
                await asyncio.gather(review_task, return_exceptions=True)
            if bridge:
                await bridge.stop()
            if delivery:
                delivery.close()
            await ws.async_stop()
            update(connected=False)
        if status.get("fatal_code"):
            raise SystemExit(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("qqbot_agent_sdk").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
