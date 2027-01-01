"""Small, typed Hyprland operations shared by Orbit MCP and desktop startup."""
from __future__ import annotations

import json
import re
import time

CHROME = "google-chrome"
ORBIT = "org.omarchy.orbit"
CODEX = "org.omarchy.codex-main"


def _address(value: str) -> str:
    if not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", value):
        raise ValueError("Use the full window address from list_windows")
    return value.lower()


def _workspace(number: int) -> int:
    if type(number) is not int or not 1 <= number <= 10:
        raise ValueError("Workspace must be 1..10")
    return number


def _focus(w):
    return f'hl.dsp.focus({{ window = "address:{_address(w["address"])}" }})'


def _swap(w):
    return f'hl.dsp.window.swap({{ target = "address:{_address(w["address"])}" }})'


def _tiles(windows, workspace):
    return [w for w in windows if w["workspace"]["id"] == workspace
            and not w["floating"] and not w.get("hidden")]


def _select(windows, *addresses, tiled=False):
    keys = [_address(a) for a in addresses]
    if len(set(keys)) != len(keys):
        raise ValueError("Select distinct windows")
    current = {w["address"]: w for w in windows}
    if not all(key in current for key in keys):
        raise ValueError("Window no longer exists. Refresh list_windows")
    selected = [current[key] for key in keys]
    if any(w.get("hidden") or w.get("fullscreen") or w.get("pinned") for w in selected):
        raise ValueError("Exit fullscreen or unpin/unhide the selected windows first")
    if tiled:
        workspace = _workspace(selected[0]["workspace"]["id"])
        if any(w["floating"] or w["workspace"]["id"] != workspace for w in selected):
            raise ValueError("Select tiled windows on the same workspace")
    return selected


def _geometry(w):
    return (w["at"], w["size"])


def _summary(w):
    return {k: w[k] for k in ("address", "at", "size", "floating")} | {"workspace": w["workspace"]["id"]}


def _next_step(left, top, bottom):
    windows = (left, top, bottom)
    for axis in (0, 1):
        start = min(w["at"][axis] for w in windows)
        end = max(w["at"][axis] + w["size"][axis] for w in windows)
        spanning = [w for w in windows if w["size"][axis] >= end - start - 2]
        if len(spanning) == 1:
            single = spanning[0]
            break
        if len(spanning) == 3:
            # Three rows or columns. The outer tile is half, its siblings a quarter each.
            single = max(windows, key=lambda w: w["size"][1 - axis])
            if single["size"][1 - axis] == min(w["size"][1 - axis] for w in windows):
                raise ValueError("Cannot infer the dwindle tree from equal strips")
            break
    else:
        raise RuntimeError("Не удалось определить разделение окон")
    if single != left:
        return _focus(single), _swap(left)
    if axis == 0:
        return _focus(left), 'hl.dsp.layout("togglesplit")'
    if left["at"][0] > top["at"][0]:
        return _focus(left), 'hl.dsp.layout("swapsplit")'
    if top["at"][0] != bottom["at"][0]:
        return _focus(top), 'hl.dsp.layout("togglesplit")'
    if abs(left["size"][0] - top["size"][0]) > 3:
        return _focus(left), 'hl.dsp.layout("splitratio exact 1")'
    if top["at"][1] > bottom["at"][1]:
        return _focus(top), _swap(bottom)
    if abs(top["size"][1] - bottom["size"][1]) > 3:
        return _focus(top), 'hl.dsp.layout("splitratio exact 1")'
    return ()


class WindowManager:
    def __init__(self, run):
        self.run = run

    def _hypr(self, *args):
        r = self.run(["hyprctl", *args], timeout=4)
        if r.returncode:
            raise RuntimeError(r.stderr.strip() or r.stdout.strip() or "hyprctl failed")
        return r.stdout.strip()

    def clients(self):
        windows = [w for w in json.loads(self._hypr("clients", "-j")) if w.get("mapped", True)]
        # Some Hyprland builds report only a name for client workspaces.
        for w in windows:
            ws = w.get("workspace") or {}
            number = ws.get("id")
            if number is None:
                number = ws.get("name")
            if isinstance(number, str) and number.isdecimal():
                number = int(number)
            w["workspace"] = {**ws, "id": number}
        return windows

    def _dispatch(self, *actions):
        result = self._hypr("--batch", " ; ".join("dispatch " + a for a in actions))
        if result.replace("ok", "").strip():
            raise RuntimeError(result)

    def _wait(self, addresses, expected):
        for _ in range(12):
            time.sleep(0.08)
            selected = _select(self.clients(), *addresses)
            if expected(*selected):
                return [_summary(w) for w in selected]
        raise RuntimeError("Hyprland did not confirm the requested window change")

    def move(self, address, workspace, follow=False):
        workspace = _workspace(workspace)
        w, = _select(self.clients(), address)
        if w["workspace"]["id"] == workspace:
            if follow:
                self._dispatch(_focus(w))
            return _summary(w)
        flag = "true" if follow else "false"
        self._dispatch(f'hl.dsp.window.move({{ workspace = "{workspace}", follow = {flag}, '
                       f'window = "address:{_address(address)}" }})')
        return self._wait([address], lambda v: v["workspace"]["id"] == workspace)[0]

    def floating(self, address, enabled):
        w, = _select(self.clients(), address)
        if w["floating"] == enabled:
            return _summary(w)
        action = "on" if enabled else "off"
        self._dispatch(f'hl.dsp.window.float({{ action = "{action}", window = "address:{_address(address)}" }})')
        return self._wait([address], lambda v: v["floating"] == enabled)[0]

    def swap(self, first, second):
        a, b = _select(self.clients(), first, second, tiled=True)
        self._dispatch(_focus(a), _swap(b))
        return self._wait([first, second], lambda x, y:
                          _geometry(x) == _geometry(b) and _geometry(y) == _geometry(a))

    def toggle_split(self, address):
        windows = self.clients()
        w, = _select(windows, address, tiled=True)
        if len(_tiles(windows, w["workspace"]["id"])) < 2:
            raise ValueError("Need at least two tiles")
        self._dispatch(_focus(w), 'hl.dsp.layout("togglesplit")')
        return self._wait([address], lambda v: _geometry(v) != _geometry(w))[0]

    def arrange(self, left, top_right, bottom_right):
        addresses = (left, top_right, bottom_right)
        previous = None
        workspace = None
        for _ in range(9):
            windows = self.clients()
            selected = _select(windows, *addresses, tiled=True)
            current = selected[0]["workspace"]["id"]
            if workspace is None:
                workspace = current
            if workspace != current or len(_tiles(windows, current)) != 3:
                raise ValueError("Workspace must contain exactly the three selected tiles")
            actions = _next_step(*selected)
            if not actions:
                return [_summary(w) for w in selected]
            if actions == previous:
                raise RuntimeError("Hyprland did not change the layout")
            self._dispatch(*actions)
            previous = actions
            time.sleep(0.35)
        raise RuntimeError("Could not restore the three-tile layout")

    def startup(self):
        self._dispatch("hl.dsp.focus({ workspace = 1 })")
        for _ in range(60):
            time.sleep(0.25)
            windows = self.clients()
            for cls in (ORBIT, CODEX):
                matches = [w for w in windows if w["class"] == cls]
                if len(matches) == 1 and matches[0]["workspace"]["id"] != 1:
                    self.move(matches[0]["address"], 1)
            tiles = {w["class"]: w for w in _tiles(windows, 1)}
            if {CHROME, ORBIT, CODEX} <= tiles.keys():
                self.arrange(*(tiles[k]["address"] for k in (CHROME, ORBIT, CODEX)))
                self._dispatch(_focus(tiles[ORBIT]))
                return
        raise RuntimeError("Ожидание Chrome, Орбиты и Codex на столе 1 истекло")
