"""Shared Chrome operations for the hub and its Unix socket clients."""
import asyncio
import json
import os
from functools import wraps
from inspect import signature

import cdp_client
import pathlib
from typing import Any

import httpx
import websockets

_owner_pid = None
OPERATIONS = {}


def _operation(name):
    """Keep direct imports and hub dispatch on the same API."""
    def register(func):
        spec = signature(func)

        @wraps(func)
        async def route(*args, **kwargs):
            if os.getpid() == _owner_pid:
                return await func(*args, **kwargs)
            return await cdp_client.call(name, **spec.bind(*args, **kwargs).arguments)

        OPERATIONS[name] = route
        return route
    return register


CHROME_DIRS = [
    pathlib.Path.home() / ".config/google-chrome",
    pathlib.Path.home() / ".config/chromium",
]


def _discover_chrome_port() -> tuple[int, str | None]:
    """Find Chrome remote debugging port via DevToolsActivePort or fallback 9222."""
    for d in CHROME_DIRS:
        p = d / "DevToolsActivePort"
        if p.exists():
            lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
            if lines and lines[0].isdigit():
                return int(lines[0]), (lines[1] if len(lines) > 1 else None)
    return 9222, None


class _PersistentCDP:
    """Keeps a single browser-level CDP WebSocket and cached page sessions.

    Chrome 144+ (`chrome://inspect/#remote-debugging`) prompts the user once per
    new WebSocket connection, so reusing one persistent connection avoids
    repeated approval dialogs on every tool call.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ws: Any = None
        self._ws_url: str | None = None
        self._msg_id = 0
        self._sessions: dict[str, str] = {}

    async def _resolve_ws_url(self) -> str:
        port, ws_path = _discover_chrome_port()
        if ws_path:
            return f"ws://127.0.0.1:{port}{ws_path}"
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await client.get(f"http://127.0.0.1:{port}/json/version")
            r.raise_for_status()
            return r.json()["webSocketDebuggerUrl"]

    def _is_open(self) -> bool:
        if self._ws is None:
            return False
        state = getattr(self._ws, "state", None)
        if state is not None:
            return getattr(state, "name", "") == "OPEN"
        return not getattr(self._ws, "closed", True)

    async def _reset(self) -> None:
        ws = self._ws
        self._ws = None
        self._ws_url = None
        self._sessions.clear()
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def _ensure_connected(self) -> Any:
        if os.getpid() != _owner_pid:
            raise PermissionError("Only orbit-cdp-hub may connect to Chrome")
        if self._is_open():
            return self._ws
        await self._reset()
        url = await self._resolve_ws_url()
        self._ws = await websockets.connect(
            url,
            max_size=32 * 1024 * 1024,
            open_timeout=60,
            ping_interval=None,
        )
        self._ws_url = url
        return self._ws

    async def _send_locked(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        ws = await self._ensure_connected()
        self._msg_id += 1
        req_id = self._msg_id
        payload: dict[str, Any] = {"id": req_id, "method": method, "params": params or {}}
        if session_id:
            payload["sessionId"] = session_id
        await ws.send(json.dumps(payload))
        if method == "Page.captureScreenshot" and "clip" not in (params or {}):
            timeout = 5
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"CDP call timed out: {method}")
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            msg = json.loads(raw)
            if msg.get("method") == "Target.detachedFromTarget":
                detached_sid = (msg.get("params") or {}).get("sessionId")
                if detached_sid:
                    for tid, sid in list(self._sessions.items()):
                        if sid == detached_sid:
                            self._sessions.pop(tid, None)
                continue
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error: {msg['error']}")
                return msg.get("result", {})

    async def browser_call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if os.getpid() != _owner_pid:
            return await raw_browser_call(method, params)
        async with self._lock:
            for attempt in range(2):
                try:
                    return await self._send_locked(method, params)
                except TimeoutError:
                    raise
                except (websockets.ConnectionClosed, OSError):
                    await self._reset()
                    if attempt == 1:
                        raise
            raise RuntimeError("Unreachable")

    async def page_call(
        self,
        tab_query: str,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        if os.getpid() != _owner_pid:
            return await raw_page_call(tab_query, method, params, timeout)
        async with self._lock:
            for attempt in range(2):
                try:
                    dispatched = False
                    targets_res = await self._send_locked("Target.getTargets")
                    pages = [
                        {
                            "id": t["targetId"],
                            "title": t.get("title", ""),
                            "url": t.get("url", ""),
                            "type": t.get("type", ""),
                        }
                        for t in targets_res.get("targetInfos", [])
                        if t.get("type") == "page"
                    ]
                    q = tab_query.lower().strip()
                    target = None
                    for p in pages:
                        if p["id"].lower() == q or q in p["url"].lower() or q in p["title"].lower():
                            target = p
                            break
                    if not target:
                        avail = [(p["id"][:8], p["title"][:40], p["url"][:60]) for p in pages]
                        raise ValueError(f"Tab not found for '{tab_query}'. Available: {avail}")

                    tid = target["id"]
                    sid = self._sessions.get(tid)
                    if not sid:
                        att = await self._send_locked(
                            "Target.attachToTarget",
                            {"targetId": tid, "flatten": True},
                        )
                        sid = att["sessionId"]
                        self._sessions[tid] = sid

                    dispatched = True
                    try:
                        return await self._send_locked(method, params, session_id=sid, timeout=timeout)
                    except RuntimeError as e:
                        # Stale session for this tab: re-attach once without resetting the browser WS
                        if "Session with given id not found" in str(e) or "No target with given id" in str(e):
                            self._sessions.pop(tid, None)
                            att = await self._send_locked(
                                "Target.attachToTarget",
                                {"targetId": tid, "flatten": True},
                            )
                            sid = att["sessionId"]
                            self._sessions[tid] = sid
                            return await self._send_locked(method, params, session_id=sid, timeout=timeout)
                        raise
                except ValueError:
                    raise
                except TimeoutError:
                    raise
                except (websockets.ConnectionClosed, OSError):
                    await self._reset()
                    if dispatched or attempt == 1:
                        raise
            raise RuntimeError("Unreachable")


_cdp = _PersistentCDP()


@_operation("raw_browser_call")
async def raw_browser_call(method: str, params=None):
    return await _cdp.browser_call(method, params)


@_operation("raw_page_call")
async def raw_page_call(target_id: str, method: str, params=None, timeout: float = 30.0):
    return await _cdp.page_call(target_id, method, params, timeout)


async def _get_pages() -> list[dict[str, Any]]:
    try:
        res = await _cdp.browser_call("Target.getTargets")
        return [
            {
                "id": t["targetId"],
                "title": t.get("title", ""),
                "url": t.get("url", ""),
                "type": t.get("type", ""),
            }
            for t in res.get("targetInfos", [])
            if t.get("type") == "page"
        ]
    except Exception as e:
        port, _ = _discover_chrome_port()
        raise RuntimeError(
            f"Cannot connect to Chrome DevTools on 127.0.0.1:{port} ({e}). "
            "Open chrome://inspect/#remote-debugging in Chrome and enable Remote Debugging."
        )


async def _cdp_page_call(tab_query: str, method: str, params=None, timeout: float = 30.0):
    return await raw_page_call(tab_query, method, params, timeout)


@_operation("list_tabs")
async def chrome_list_tabs() -> str:
    """List all open Google Chrome tabs (id, title, url)."""
    pages = await _get_pages()
    out = [{"id": p.get("id"), "title": p.get("title"), "url": p.get("url")} for p in pages]
    return json.dumps(out, ensure_ascii=False, indent=2)


@_operation("screenshot_tab")
async def chrome_screenshot_tab(tab_query: str) -> str:
    """Capture a screenshot of a Chrome tab matched by id, URL substring, or title substring."""
    try:
        res = await _cdp_page_call(tab_query, "Page.captureScreenshot", {"format": "png"})
    except TimeoutError:
        # A compositor surface may stop updating on a hidden workspace.
        metrics = await _cdp_page_call(tab_query, "Page.getLayoutMetrics")
        view = metrics["cssVisualViewport"]
        clip = {"x": view["pageX"], "y": view["pageY"], "scale": 1,
                "width": view["clientWidth"], "height": view["clientHeight"]}
        res = await _cdp_page_call(tab_query, "Page.captureScreenshot",
                                   {"format": "png", "clip": clip, "captureBeyondViewport": True})
    return res["data"]


@_operation("eval_js")
async def chrome_eval_js(tab_query: str, expression: str) -> str:
    """Evaluate a JavaScript expression in a Chrome tab and return the JSON result."""
    res = await _cdp_page_call(
        tab_query,
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True, "awaitPromise": True},
    )
    if "exceptionDetails" in res:
        raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
    val = res.get("result", {}).get("value")
    return json.dumps(val, ensure_ascii=False, indent=2) if not isinstance(val, str) else val


@_operation("read_tab")
async def chrome_read_tab(tab_query: str, max_chars: int = 8000) -> str:
    """Read visible text and key interactive controls (buttons, inputs, links) from a Chrome tab."""
    js = f"""(() => {{
      const text = (document.body?.innerText || '').slice(0, {int(max_chars)});
      const controls = Array.from(document.querySelectorAll('a,button,input,select,textarea,[role="button"]'))
        .filter(el => el.offsetParent !== null)
        .slice(0, 80)
        .map(el => ({{
          tag: el.tagName.toLowerCase(),
          type: el.getAttribute('type') || '',
          id: el.id || '',
          name: el.getAttribute('name') || '',
          placeholder: el.getAttribute('placeholder') || '',
          text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 80),
          cls: (typeof el.className === 'string' ? el.className : '').trim().slice(0, 60)
        }}));
      return {{ url: location.href, title: document.title, text, controls }};
    }})()"""
    return await chrome_eval_js(tab_query, js)


@_operation("click")
async def chrome_click(tab_query: str, selector: str = "", text: str = "") -> str:
    """Click an element in a Chrome tab by CSS selector or visible button/link text."""
    js = f"""(() => {{
      let el = null;
      const sel = {json.dumps(selector)};
      const txt = {json.dumps(text)}.toLowerCase();
      if (sel) el = document.querySelector(sel);
      if (!el && txt) {{
        const cands = Array.from(document.querySelectorAll('button,a,[role="button"],input[type="submit"],label,span,div'));
        el = cands.find(e => e.offsetParent !== null && (e.innerText || e.value || '').trim().toLowerCase().includes(txt));
      }}
      if (!el) return 'NOT_FOUND';
      el.scrollIntoView({{ block: 'center', inline: 'center' }});
      el.click();
      return 'CLICKED: ' + el.tagName + ' ' + (el.innerText || el.value || '').trim().slice(0, 60);
    }})()"""
    return await chrome_eval_js(tab_query, js)


@_operation("fill")
async def chrome_fill(tab_query: str, selector: str, value: str) -> str:
    """Fill an input/textarea in a Chrome tab by CSS selector and dispatch input/change events."""
    js = f"""(() => {{
      const el = document.querySelector({json.dumps(selector)});
      if (!el) return 'NOT_FOUND';
      el.focus();
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (setter) setter.call(el, {json.dumps(value)});
      else el.value = {json.dumps(value)};
      el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return 'FILLED: ' + {json.dumps(selector)};
    }})()"""
    return await chrome_eval_js(tab_query, js)


@_operation("navigate")
async def chrome_navigate(tab_query: str, url: str) -> str:
    """Navigate an existing Chrome tab to a URL."""
    res = await _cdp_page_call(tab_query, "Page.navigate", {"url": url})
    return json.dumps(res, ensure_ascii=False)
