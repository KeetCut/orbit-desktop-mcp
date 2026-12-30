# orbit-desktop-mcp

Native Linux Wayland/Hyprland desktop control and Chrome DevTools Protocol (CDP) tools, exposed as an MCP server.

Built for agents that need to work with the machine a person is actually using: list and focus windows, take screenshots, type and click, then read or drive the real Chrome session. No X11, no Playwright, no separate browser profile.

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-6D28D9?style=flat-square)
![Wayland](https://img.shields.io/badge/Wayland-2D333B?style=flat-square)
![Hyprland](https://img.shields.io/badge/Hyprland-1F6F8B?style=flat-square)
![Chrome CDP](https://img.shields.io/badge/Chrome_CDP-2563EB?style=flat-square&logo=googlechrome&logoColor=white)

## One Chrome prompt per session

Chrome 144+ exposes remote debugging through `chrome://inspect/#remote-debugging`. The catch: Chrome asks the user to approve every new browser-level WebSocket connection. A CDP wrapper that reconnects per tool call turns a short task into a pile of approval dialogs.

`orbit-desktop-mcp` keeps one browser-level WebSocket alive and caches flattened page sessions by `targetId`:

- The first `chrome_*` call opens the WebSocket; Chrome shows one approval prompt.
- `Target.getTargets` finds the tab by id, URL substring, or title substring.
- `Target.attachToTarget` with `flatten: true` creates a page session that later calls reuse.
- A stale tab session is re-attached without dropping the browser WebSocket.
- If Chrome closes or the socket really drops, the next call reconnects and Chrome may ask once again.

One click per Chrome session, not one click per tool call.

## Requirements

- Linux with Wayland and Hyprland. `focus_workspace` and `focus_window` use Hyprland's Lua-style dispatchers (`hl.dsp.focus(...)`), as shipped in Omarchy 4.x. On a legacy `hyprlang` setup, update those two dispatch strings in `server.py`.
- Python 3.11+ and [uv](https://docs.astral.sh/uv/).
- `hyprctl` and `grim` on `PATH`.
- `wtype` for text and key input.
- `ydotool` and a running `ydotoold` for mouse input.
- Google Chrome or Chromium with remote debugging enabled.

On Omarchy:

```bash
omarchy pkg add grim wtype ydotool
```

Make sure `ydotoold` is running. The mouse tools fail with an explicit error if the daemon is unreachable.

## Chrome setup

1. Open Chrome 144+ and go to `chrome://inspect/#remote-debugging`.
2. Enable remote debugging and keep Chrome running.
3. On the first `chrome_*` tool call, approve the connection prompt in Chrome and keep the MCP server process alive.

The server finds the port through `DevToolsActivePort` in `~/.config/google-chrome` or `~/.config/chromium`, then falls back to `127.0.0.1:9222`. If you already launch Chrome with `--remote-debugging-port=9222`, that works too.

## Install

```bash
git clone https://github.com/KeetCut/orbit-desktop-mcp.git
cd orbit-desktop-mcp
uv sync
```

`uv sync` creates `.venv/` and installs `mcp`, `httpx`, and `websockets`.

The server speaks MCP over stdio. Start it through your MCP client, not as a standalone daemon.

## MCP configuration

Add this to your client's `mcp_config.json` (for example `~/.gemini/config/mcp_config.json`). Use absolute paths; `~` is not expanded here.

```json
{
  "mcpServers": {
    "orbit-desktop": {
      "command": "/home/you/orbit-desktop-mcp/.venv/bin/python",
      "args": ["/home/you/orbit-desktop-mcp/server.py"]
    }
  }
}
```

## Tools (16)

`tab_query` matches a tab by full target id, URL substring, or title substring (case-insensitive). Screenshot tools return MCP image content; the rest return text or JSON.

| Tool | Surface | Description |
| --- | --- | --- |
| `list_windows()` | Hyprland | List open windows with workspace, class, title, address, geometry, floating state, and focus state. |
| `screenshot_screen(region="")` | Wayland | Capture the current monitor as PNG via `grim`; optional `region` uses `X,Y WxH`. |
| `screenshot_window(query)` | Wayland | Capture the screen region of the first window matching an address, class, or title substring. |
| `focus_workspace(workspace)` | Hyprland | Focus a workspace by number. |
| `focus_window(query)` | Hyprland | Focus a window matching an address, class, or title substring. |
| `type_text(text, delay_ms=12)` | Wayland | Type UTF-8 text into the focused window via `wtype`. |
| `press_key(key, modifiers=None)` | Wayland | Press a key with optional `ctrl`, `shift`, `alt`, or `logo` modifiers via `wtype`. |
| `mouse_click(x, y, button="left", double=False)` | Wayland | Move to absolute screen coordinates and click via `ydotool`; requires `ydotoold`. |
| `mouse_scroll(dy)` | Wayland | Scroll vertically via `ydotool`; positive scrolls up, negative scrolls down. |
| `chrome_list_tabs()` | Chrome CDP | List open page targets with id, title, and URL. |
| `chrome_screenshot_tab(tab_query)` | Chrome CDP | Capture a PNG screenshot of a tab. |
| `chrome_read_tab(tab_query, max_chars=8000)` | Chrome CDP | Return URL, title, visible text, and up to 80 visible links, buttons, inputs, selects, and textareas. |
| `chrome_click(tab_query, selector="", text="")` | Chrome CDP | Click an element by CSS selector or by visible button/link text. |
| `chrome_fill(tab_query, selector, value)` | Chrome CDP | Set an input or textarea value through the native setter and dispatch `input` and `change` events. |
| `chrome_navigate(tab_query, url)` | Chrome CDP | Navigate an existing tab to a URL. |
| `chrome_eval_js(tab_query, expression)` | Chrome CDP | Evaluate a JavaScript expression, await promises, and return the value. |

## Notes

- **Tab matching is first-match.** Lookup checks target id, then URL, then title. Use a specific query when several tabs share a title.
- **Window capture is a screen crop.** `screenshot_window` passes the window's Hyprland geometry to `grim -g`, so overlapping windows are visible in the result.
- **Legacy Hyprland dispatch.** Replace `hl.dsp.focus({ workspace = ... })` and `hl.dsp.focus({ window = ... })` with `workspace N` and `focuswindow address:...` if your config does not use Hyprland's Lua dispatchers.
- **Live session access.** These tools act on your desktop and browser with your user privileges. Only mount the server in MCP clients and agents you trust.
