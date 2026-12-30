#!/usr/bin/env python3
"""Native Wayland/Hyprland Desktop + Chrome CDP MCP server for Antigravity on Omarchy.

Desktop tools:
- list_windows, screenshot_screen, screenshot_window, focus_workspace, focus_window
- type_text, press_key (wtype)
- mouse_click, mouse_scroll (ydotool, when installed & ydotoold running)

Chrome tools (connects to running Chrome via chrome://inspect/#remote-debugging
or --remote-debugging-port=9222 on 127.0.0.1):
- chrome_list_tabs, chrome_screenshot_tab, chrome_read_tab
- chrome_click, chrome_fill, chrome_navigate, chrome_eval_js
"""
from __future__ import annotations

import asyncio
import base64
import json
import pathlib
import shutil
import subprocess
import tempfile
from typing import Any

import httpx
import websockets
from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent

mcp = MCPServer("orbit-desktop")

CHROME_DIRS = [
    pathlib.Path.home() / ".config/google-chrome",
    pathlib.Path.home() / ".config/chromium",
]


def _run(args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _clients() -> list[dict[str, Any]]:
    r = _run(["hyprctl", "clients", "-j"])
    if r.returncode != 0:
        raise RuntimeError(f"hyprctl clients failed: {r.stderr.strip()}")
    return json.loads(r.stdout)


def _capture_png(region: str | None = None) -> ImageContent:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        out_path = pathlib.Path(tf.name)
    try:
        cmd = ["grim"]
        if region:
            cmd += ["-g", region]
        cmd.append(str(out_path))
        r = _run(cmd)
        if r.returncode != 0:
            raise RuntimeError(f"grim failed: {r.stderr.strip()}")
        data = base64.b64encode(out_path.read_bytes()).decode("ascii")
        return ImageContent(type="image", data=data, mimeType="image/png")
    finally:
        out_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Desktop / Hyprland tools
# ---------------------------------------------------------------------------

@mcp.tool()
def list_windows() -> str:
    """List all open Hyprland windows with workspace, class, title, address, position, and size."""
    rows = []
    for c in _clients():
        rows.append({
            "address": c.get("address"),
            "workspace": (c.get("workspace") or {}).get("name"),
            "class": c.get("class"),
            "title": c.get("title"),
            "at": c.get("at"),
            "size": c.get("size"),
            "floating": c.get("floating"),
            "focused": c.get("focusHistoryID") == 0,
        })
    return json.dumps(rows, ensure_ascii=False, indent=2)


@mcp.tool()
def screenshot_screen(region: str = "") -> ImageContent:
    """Capture the current monitor screen (or optional 'X,Y WxH' region) as PNG via grim."""
    return _capture_png(region.strip() or None)


@mcp.tool()
def screenshot_window(query: str) -> ImageContent:
    """Capture a specific visible window matching address, class, or title substring via grim."""
    q = query.lower()
    for c in _clients():
        if q in str(c.get("address", "")).lower() or q in str(c.get("class", "")).lower() or q in str(c.get("title", "")).lower():
            at = c.get("at") or [0, 0]
            sz = c.get("size") or [0, 0]
            if sz[0] > 0 and sz[1] > 0:
                return _capture_png(f"{at[0]},{at[1]} {sz[0]}x{sz[1]}")
    raise ValueError(f"Window not found or zero-sized for query: {query}")


@mcp.tool()
def focus_workspace(workspace: int) -> str:
    """Switch Hyprland focus to workspace number (1..10)."""
    r = _run(["hyprctl", "dispatch", f"hl.dsp.focus({{ workspace = {int(workspace)} }})"])
    return r.stdout.strip() or r.stderr.strip() or "ok"


@mcp.tool()
def focus_window(query: str) -> str:
    """Focus a window matching address, class, or title substring."""
    q = query.lower()
    for c in _clients():
        if q in str(c.get("address", "")).lower() or q in str(c.get("class", "")).lower() or q in str(c.get("title", "")).lower():
            addr = c["address"]
            r = _run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{addr}" }})'])
            return f"focused {addr} ({c.get('class')}): {r.stdout.strip() or 'ok'}"
    raise ValueError(f"Window not found: {query}")


@mcp.tool()
def type_text(text: str, delay_ms: int = 12) -> str:
    """Type UTF-8 text into the currently focused Wayland window using wtype."""
    if not shutil.which("wtype"):
        raise RuntimeError("wtype is not installed")
    r = _run(["wtype", "-d", str(max(0, delay_ms)), "--", text])
    if r.returncode != 0:
        raise RuntimeError(f"wtype failed: {r.stderr.strip()}")
    return f"typed {len(text)} chars"


@mcp.tool()
def press_key(key: str, modifiers: list[str] | None = None) -> str:
    """Press a key (e.g. 'Return', 'Escape', 'Tab', 'd') with optional modifiers (['ctrl', 'shift', 'alt', 'logo'])."""
    if not shutil.which("wtype"):
        raise RuntimeError("wtype is not installed")
    cmd = ["wtype"]
    mods = modifiers or []
    for m in mods:
        cmd += ["-M", m]
    cmd += ["-k", key]
    for m in reversed(mods):
        cmd += ["-m", m]
    r = _run(cmd)
    if r.returncode != 0:
        raise RuntimeError(f"wtype failed: {r.stderr.strip()}")
    return f"pressed {'+'.join(mods + [key])}"


@mcp.tool()
def mouse_click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Move mouse to absolute screen coordinates (x, y) and click using ydotool (requires ydotool/ydotoold)."""
    if not shutil.which("ydotool"):
        raise RuntimeError("ydotool is not installed (install via: omarchy pkg add ydotool)")
    btn_map = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
    code = btn_map.get(button.lower(), "0xC0")
    r1 = _run(["ydotool", "mousemove", "--absolute", "-x", str(int(x)), "-y", str(int(y))])
    if r1.returncode != 0:
        raise RuntimeError(f"ydotool mousemove failed (is ydotoold running?): {r1.stderr.strip()}")
    click_args = ["ydotool", "click", code]
    if double:
        click_args += ["--repeat", "2", "--next-delay", "60"]
    r2 = _run(click_args)
    if r2.returncode != 0:
        raise RuntimeError(f"ydotool click failed: {r2.stderr.strip()}")
    return f"clicked {button} at ({x}, {y})"


@mcp.tool()
def mouse_scroll(dy: int) -> str:
    """Scroll mouse wheel vertically (positive=up, negative=down) using ydotool."""
    if not shutil.which("ydotool"):
        raise RuntimeError("ydotool is not installed (install via: omarchy pkg add ydotool)")
    r = _run(["ydotool", "mousemove", "--wheel", "--", "0", str(int(dy))])
    if r.returncode != 0:
        raise RuntimeError(f"ydotool scroll failed: {r.stderr.strip()}")
    return f"scrolled dy={dy}"


# ---------------------------------------------------------------------------
# Chrome DevTools Protocol (CDP) tools
# ---------------------------------------------------------------------------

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
        url = await self._resolve_ws_url()
        if self._is_open() and self._ws_url == url:
            return self._ws
        await self._reset()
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
        async with self._lock:
            for attempt in range(2):
                try:
                    return await self._send_locked(method, params)
                except Exception:
                    await self._reset()
                    if attempt == 1:
                        raise
            raise RuntimeError("Unreachable")

    async def page_call(
        self,
        tab_query: str,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            for attempt in range(2):
                try:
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

                    try:
                        return await self._send_locked(method, params, session_id=sid)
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
                            return await self._send_locked(method, params, session_id=sid)
                        raise
                except ValueError:
                    raise
                except Exception:
                    await self._reset()
                    if attempt == 1:
                        raise
            raise RuntimeError("Unreachable")


_cdp = _PersistentCDP()


async def _get_pages() -> list[dict[str, Any]]:
    port, _ = _discover_chrome_port()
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
        raise RuntimeError(
            f"Cannot connect to Chrome DevTools on 127.0.0.1:{port} ({e}). "
            "Open chrome://inspect/#remote-debugging in Chrome and enable Remote Debugging."
        )


async def _cdp_page_call(tab_query: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return await _cdp.page_call(tab_query, method, params)


@mcp.tool()
async def chrome_list_tabs() -> str:
    """List all open Google Chrome tabs (id, title, url)."""
    pages = await _get_pages()
    out = [{"id": p.get("id"), "title": p.get("title"), "url": p.get("url")} for p in pages]
    return json.dumps(out, ensure_ascii=False, indent=2)


@mcp.tool()
async def chrome_screenshot_tab(tab_query: str) -> ImageContent:
    """Capture a screenshot of a Chrome tab matched by id, URL substring, or title substring."""
    res = await _cdp_page_call(tab_query, "Page.captureScreenshot", {"format": "png"})
    return ImageContent(type="image", data=res["data"], mimeType="image/png")


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
async def chrome_navigate(tab_query: str, url: str) -> str:
    """Navigate an existing Chrome tab to a URL."""
    res = await _cdp_page_call(tab_query, "Page.navigate", {"url": url})
    return json.dumps(res, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()
