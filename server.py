#!/usr/bin/env python3
"""Native Wayland/Hyprland Desktop + Chrome CDP MCP server for Gemini and Codex on Omarchy.

Desktop tools:
- list_windows, screenshot_screen, screenshot_window, focus_workspace, focus_window
- move_window, swap_windows, set_window_floating, toggle_split, arrange_windows
- type_text, press_key (wtype)
- mouse_click, mouse_scroll (ydotool, when installed & ydotoold running)

Chrome tools (connects to running Chrome via chrome://inspect/#remote-debugging
or --remote-debugging-port=9222 on 127.0.0.1):
- chrome_list_tabs, chrome_screenshot_tab, chrome_read_tab
- chrome_click, chrome_fill, chrome_navigate, chrome_eval_js
"""
from __future__ import annotations

import base64
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import Any

import cdp_client
from window_layout import WindowManager
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ImageContent

mcp = MCPServer("orbit-desktop")


def _desktop_env() -> dict[str, str]:
    """Some MCP clients launch stdio servers without the Wayland session variables."""
    env = os.environ.copy()
    runtime = pathlib.Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    env["XDG_RUNTIME_DIR"] = str(runtime)
    signature = env.get("HYPRLAND_INSTANCE_SIGNATURE")
    display = env.get("WAYLAND_DISPLAY")
    if signature and display:
        return env

    # Respect an inherited session and never guess between multiple desktops.
    matches = []
    for instance in (runtime / "hypr").glob("*"):
        if signature and instance.name != signature:
            continue
        try:
            if not (instance / ".socket.sock").is_socket():
                continue
            lines = (instance / "hyprland.lock").read_text().splitlines()
            wayland = lines[1]
            if display and pathlib.Path(display).name != wayland:
                continue
            if wayland and pathlib.Path(wayland).name == wayland and (runtime / wayland).is_socket():
                matches.append((instance.name, wayland))
        except (OSError, UnicodeError, IndexError):
            continue
    if len(matches) == 1:
        env["HYPRLAND_INSTANCE_SIGNATURE"], wayland = matches[0]
        env["WAYLAND_DISPLAY"] = display or wayland
    elif len(matches) > 1:
        raise RuntimeError("Multiple Hyprland sessions. Pass WAYLAND_DISPLAY to orbit-desktop.")
    return env


def _run(args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=_desktop_env())


_wm = WindowManager(_run)


def _window_call(operation, *args):
    try:
        return operation(*args)
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(str(exc)) from exc


def _clients():
    return _window_call(_wm.clients)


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
            "fullscreen": c.get("fullscreen", 0),
            "hidden": c.get("hidden", False),
            "pinned": c.get("pinned", False),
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
def move_window(address: str, workspace: int, follow: bool = False) -> dict[str, Any]:
    """Move one window by exact list_windows address to workspace 1..10. Follow only if requested."""
    return _window_call(_wm.move, address, workspace, follow)


@mcp.tool()
def swap_windows(first: str, second: str) -> list[dict[str, Any]]:
    """Exchange two tiles on the same workspace by exact list_windows addresses. Changes focus."""
    return _window_call(_wm.swap, first, second)


@mcp.tool()
def set_window_floating(address: str, floating: bool) -> dict[str, Any]:
    """Set a window to floating (true) or tiled (false) by exact list_windows address."""
    return _window_call(_wm.floating, address, floating)


@mcp.tool()
def toggle_split(address: str) -> dict[str, Any]:
    """Flip a dwindle split horizontally/vertically. Focuses the tile at the exact list_windows address."""
    return _window_call(_wm.toggle_split, address)


@mcp.tool()
def arrange_windows(left: str, top_right: str, bottom_right: str) -> list[dict[str, Any]]:
    """Arrange exactly three dwindle tiles on one workspace by full list_windows addresses.
    Left fills half the screen, right halves stack. May change focus. Does not launch or close apps.
    """
    return _window_call(_wm.arrange, left, top_right, bottom_right)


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

async def _chrome(method: str, **params: Any) -> str:
    return await cdp_client.call(method, **params)


@mcp.tool()
async def chrome_list_tabs() -> str:
    """List all open Google Chrome tabs (id, title, url)."""
    return await _chrome("list_tabs")


@mcp.tool()
async def chrome_screenshot_tab(tab_query: str) -> ImageContent:
    """Capture a screenshot of a Chrome tab matched by id, URL substring, or title substring."""
    return ImageContent(type="image", data=await _chrome("screenshot_tab", tab_query=tab_query), mimeType="image/png")


@mcp.tool()
async def chrome_eval_js(tab_query: str, expression: str) -> str:
    """Evaluate a JavaScript expression in a Chrome tab and return the JSON result."""
    return await _chrome("eval_js", tab_query=tab_query, expression=expression)


@mcp.tool()
async def chrome_read_tab(tab_query: str, max_chars: int = 8000) -> str:
    """Read visible text and key interactive controls (buttons, inputs, links) from a Chrome tab."""
    return await _chrome("read_tab", tab_query=tab_query, max_chars=max_chars)


@mcp.tool()
async def chrome_click(tab_query: str, selector: str = "", text: str = "") -> str:
    """Click an element in a Chrome tab by CSS selector or visible button/link text."""
    return await _chrome("click", tab_query=tab_query, selector=selector, text=text)


@mcp.tool()
async def chrome_fill(tab_query: str, selector: str, value: str) -> str:
    """Fill an input/textarea in a Chrome tab by CSS selector and dispatch input/change events."""
    return await _chrome("fill", tab_query=tab_query, selector=selector, value=value)


@mcp.tool()
async def chrome_navigate(tab_query: str, url: str) -> str:
    """Navigate an existing Chrome tab to a URL."""
    return await _chrome("navigate", tab_query=tab_query, url=url)


if __name__ == "__main__":
    mcp.run()
