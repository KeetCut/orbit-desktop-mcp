# orbit-desktop-mcp

Native Linux Wayland/Hyprland desktop control and Chrome DevTools Protocol (CDP) tools, exposed as an MCP server.

Gemini and Codex can inspect the same desktop, arrange a browser beside two terminals and work with the same Chrome tabs. Each client starts its own stdio server. A separate user service owns the Chrome connection.

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-6D28D9?style=flat-square)
![Wayland](https://img.shields.io/badge/Wayland-2D333B?style=flat-square)
![Hyprland](https://img.shields.io/badge/Hyprland-1F6F8B?style=flat-square)
![Chrome CDP](https://img.shields.io/badge/Chrome_CDP-2563EB?style=flat-square&logo=googlechrome&logoColor=white)

## Shared browser connection

`cdp_hub.py` opens a browser WebSocket on the first Chrome request and caches page sessions by target ID. Approve the connection in Chrome when prompted. Restarting one MCP client leaves the hub running. Restarting Chrome or losing the connection may require another approval.

The hub accepts JSON lines on `~/.local/state/orbit-cdp/hub.sock` (mode 0600, directory 0700). Any process running as your user with access to this socket can control the browser and evaluate JavaScript. Keep the socket local. Desktop tools work without the hub.

## Requirements

- Linux with Wayland and Hyprland's Lua dispatchers. The three-window layout uses dwindle.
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
3. On the first `chrome_*` tool call, approve the connection prompt in Chrome and keep the hub running.

The server finds the port through `DevToolsActivePort` in `~/.config/google-chrome` or `~/.config/chromium`, then falls back to `127.0.0.1:9222`. If you already launch Chrome with `--remote-debugging-port=9222`, that works too.

## Install

```bash
cd "$HOME"
git clone https://github.com/KeetCut/orbit-desktop-mcp.git
cd orbit-desktop-mcp
uv sync
# Optional for desktop-only use. Required for Chrome and HUD integration.
install -Dm644 systemd/orbit-cdp-hub.service "$HOME/.config/systemd/user/orbit-cdp-hub.service"
systemctl --user daemon-reload
systemctl --user enable --now orbit-cdp-hub.service
```

`uv sync` creates `.venv/` and installs `mcp`, `httpx`, and `websockets`.

The unit expects the checkout in `~/orbit-desktop-mcp`. Adjust both paths in `ExecStart` for other locations. For a foreground test run `.venv/bin/python cdp_hub.py` instead of starting the unit. Run only one hub per user. If upgrading from 0.2, install the unit before restarting your clients.

Run the offline layout tests with `uv run python -m unittest test_window_layout`.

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

For Codex, add this section to `~/.codex/config.toml` and restart the client.

```toml
[mcp_servers.orbit-desktop]
command = "/home/you/orbit-desktop-mcp/.venv/bin/python"
args = ["/home/you/orbit-desktop-mcp/server.py"]
```

If the client omits the Wayland environment, the server checks the current user's runtime directory, Hyprland lock files and sockets. With multiple sessions, pass `WAYLAND_DISPLAY` explicitly.

## Three-window layout

Use `list_windows()` to get fresh addresses. Select exactly three visible, tiled windows on the same numbered workspace. Pass the browser as `left`, Gemini as `top_right` and Codex as `bottom_right`. The layout may change focus. Exit fullscreen first. No apps are launched or closed. If a change fails, check the current geometry before retrying.

For a desktop shortcut, run `python3 ./work-ai-layout` inside the Wayland session. It focuses workspace 1, moves the two dedicated terminals there if each class has a single match, and waits for Chrome and both terminals. It expects `google-chrome`, `org.omarchy.orbit` and `org.omarchy.codex-main`. Adjust the class constants in `window_layout.py` for your launchers. The shortcut leaves focus on Gemini.

## Tools (21)

`tab_query` matches a tab by full target id, URL substring, or title substring (case-insensitive). Screenshot tools return MCP image content; the rest return text or JSON.

| Tool | Surface | Description |
| --- | --- | --- |
| `list_windows()` | Hyprland | List open windows with workspace, class, title, address, geometry, floating state, and focus state. |
| `screenshot_screen(region="")` | Wayland | Capture the current monitor as PNG via `grim`; optional `region` uses `X,Y WxH`. |
| `screenshot_window(query)` | Wayland | Capture the screen region of the first window matching an address, class, or title substring. |
| `focus_workspace(workspace)` | Hyprland | Focus a workspace by number. |
| `focus_window(query)` | Hyprland | Focus a window matching an address, class, or title substring. |
| `move_window(address, workspace, follow=False)` | Hyprland | Move a window to workspace 1–10. |
| `swap_windows(first, second)` | Hyprland | Exchange two tiles on the same workspace. |
| `set_window_floating(address, floating)` | Hyprland | Set tiled or floating mode. |
| `toggle_split(address)` | Hyprland | Change the split direction. |
| `arrange_windows(left, top_right, bottom_right)` | Hyprland | Place one window on the left half and stack the other two on the right. |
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
- **Live session access.** These tools act on your desktop and browser with your user privileges. Only mount the server in MCP clients and agents you trust.
