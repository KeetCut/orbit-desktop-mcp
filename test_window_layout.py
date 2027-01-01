"""Offline Hyprland layout checks, runnable with python -m unittest."""
import itertools
import json
import re
import subprocess
import unittest
from unittest.mock import patch

from window_layout import WindowManager


def split(rect, axis, reverse=False):
    a = rect.copy()
    a[axis + 2] = (a[axis + 2] - 14) // 2
    b = a.copy()
    b[axis] += a[axis + 2] + 14
    return (b, a) if reverse else (a, b)


class Desktop:
    def __init__(self, order=("0x1", "0x2", "0x3"), axis=0, reverse=False, pair_axis=1):
        self.order = list(order)
        self.axis, self.reverse, self.pair_axis = axis, reverse, pair_axis
        self.actions = []
        self.overrides = {}

    def clients(self):
        one, pair = split([12, 94, 2536, 1334], self.axis, self.reverse)
        rects = (one, *split(pair, self.pair_axis))
        return [dict(address=k, workspace={"id": 1}, at=r[:2], size=r[2:], floating=False)
                | self.overrides.get(k, {}) for k, r in zip(self.order, rects)]

    def run(self, args, timeout):
        if args == ["hyprctl", "clients", "-j"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(self.clients()), "")
        assert args[:2] == ["hyprctl", "--batch"]
        self.actions.append(args[2])
        for command in args[2].split(" ; "):
            addr = re.search(r'address:(0x[0-9a-f]+)', command)
            if 'window.move' in command:
                ws = int(re.search(r'workspace = "(\d+)"', command)[1])
                self.overrides[addr[1]] = {"workspace": {"id": ws}}
            elif 'window.float' in command:
                self.overrides[addr[1]] = {"floating": 'action = "on"' in command}
            elif 'dsp.focus' in command:
                self.focused = self.order.index(addr[1])
            elif 'window.swap' in command:
                i, j = self.focused, self.order.index(addr[1])
                self.order[i], self.order[j] = self.order[j], self.order[i]
            elif 'togglesplit' in command:
                if self.focused == 0:
                    self.axis = 1 - self.axis
                else:
                    self.pair_axis = 1 - self.pair_axis
            elif 'swapsplit' in command and self.focused == 0:
                self.reverse = not self.reverse
            else:
                raise AssertionError(command)
        return subprocess.CompletedProcess(args, 0, "ok", "")


@patch("window_layout.time.sleep", lambda _: None)
class TestLayout(unittest.TestCase):
    def setUp(self):
        self.desktop = Desktop()
        self.wm = WindowManager(self.desktop.run)

    def test_arrangements(self):
        ids = ("0x1", "0x2", "0x3")
        expected = [([12, 94], [1261, 1334]), ([1287, 94], [1261, 660]), ([1287, 768], [1261, 660])]
        for order in itertools.permutations(ids):
            for flags in itertools.product(range(2), repeat=3):
                with self.subTest(order=order, flags=flags):
                    d = Desktop(order, *flags)
                    wm = WindowManager(d.run)
                    result = wm.arrange(*ids)
                    self.assertEqual([(w["at"], w["size"]) for w in result], expected)
                    d.actions.clear()
                    wm.arrange(*ids)
                    self.assertFalse(d.actions)

    def test_workspace_names_without_ids(self):
        for k in self.desktop.order:
            self.desktop.overrides[k] = {"workspace": {"name": "1"}}
        self.desktop.reverse = True
        result = self.wm.arrange("0x1", "0x2", "0x3")
        self.assertEqual(result[0]["at"], [12, 94])
        self.desktop.overrides["0x3"] = {"workspace": {"name": "special:music"}}
        with self.assertRaises(ValueError):
            self.wm.arrange("0x1", "0x2", "0x3")

    def test_individual_operations(self):
        self.assertEqual(self.wm.swap("0x1", "0x2")[0]["at"], [1287, 94])
        self.assertEqual(self.wm.toggle_split("0x2")["size"], [2536, 660])
        self.assertTrue(self.wm.floating("0x1", True)["floating"])
        self.assertFalse(self.wm.floating("0x1", False)["floating"])
        self.assertEqual(self.wm.move("0x3", 7)["workspace"], 7)
        self.assertIn("follow = false", self.desktop.actions[-1])
        with self.assertRaises(ValueError):
            self.wm.swap("0x1", "0x3")

    def test_bad_targets_never_dispatch(self):
        for addr in ('0x1";x', "", "0x9", "foot"):
            with self.assertRaises(ValueError):
                self.wm.move(addr, 7)
        for ws in (0, 11, -1):
            with self.assertRaises(ValueError):
                self.wm.move("0x1", ws)
        with self.assertRaises(ValueError):
            self.wm.swap("0x1", "0x1")
        for flag in ("hidden", "fullscreen", "floating", "pinned"):
            self.desktop.overrides["0x1"] = {flag: True}
            with self.assertRaises(ValueError):
                self.wm.arrange("0x1", "0x2", "0x3")
        self.assertFalse(self.desktop.actions)

    def test_unconfirmed_move(self):
        with patch.object(self.wm, "_dispatch"):
            with self.assertRaisesRegex(RuntimeError, "did not confirm"):
                self.wm.move("0x1", 7)

    def test_error_reply(self):
        with patch.object(self.wm, "_hypr", return_value="invalid dispatcher"):
            with self.assertRaisesRegex(RuntimeError, "invalid dispatcher"):
                self.wm._dispatch("test")
