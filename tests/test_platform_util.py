import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kopernikus import platform_util as pu

TRICKY = ['-e', '--help', '"; rm -rf ~; "', "$(touch /tmp/x)", "`id`", "a'b\\c", "line\nbreak",
          "<b>bold</b> & co", "tab\tend", "ünïcødé ✓"]


class Fake:
    """Stands in for subprocess.Popen and records every command."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, cmd, **kw):
        self.calls.append((list(cmd), kw))
        if self.error:
            raise self.error
        return mock.Mock(pid=4242, wait=mock.Mock(return_value=0))

    @property
    def cmd(self):
        return self.calls[-1][0]


class Base(unittest.TestCase):
    system = "Linux"

    def setUp(self):
        self.popen = Fake()
        patches = [mock.patch.object(pu.subprocess, "Popen", self.popen),
                   mock.patch.object(pu, "system_name", lambda: self.system),
                   mock.patch.object(pu.subprocess, "run", side_effect=AssertionError("blocking call"))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.file = self.tmp / "notes.txt"
        self.file.write_text("hi")

    def assert_safe(self):
        for cmd, kw in self.popen.calls:
            self.assertFalse(kw.get("shell"), "never through a shell")
            self.assertTrue(kw.get("start_new_session"), "detached")
            self.assertEqual(kw.get("stdin"), subprocess.DEVNULL)
            self.assertTrue(all(isinstance(a, str) for a in cmd))


class SystemNameTest(unittest.TestCase):
    def test_names(self):
        for plat, name in (("darwin", "macOS"), ("linux", "Linux")):
            with mock.patch.object(pu.sys, "platform", plat):
                self.assertEqual(pu.system_name(), name)
        with mock.patch.object(pu.sys, "platform", "freebsd14"), \
                mock.patch.object(pu.platform, "system", return_value="FreeBSD"):
            self.assertEqual(pu.system_name(), "FreeBSD")

    def test_current_system(self):
        self.assertIn(pu.system_name(), ("macOS", "Linux", pu.platform.system() or sys.platform))


class OpenUrlTest(Base):
    def test_linux_uses_xdg_open(self):
        self.assertTrue(pu.open_url("http://127.0.0.1:7878/"))
        self.assertEqual(self.popen.cmd, ["xdg-open", "http://127.0.0.1:7878/"])
        self.assert_safe()

    def test_mac_uses_open(self):
        self.system = "macOS"
        self.assertTrue(pu.open_url("https://example.com/a?b=1&c=%20#top"))
        self.assertEqual(self.popen.cmd, ["open", "https://example.com/a?b=1&c=%20#top"])

    def test_refuses_anything_but_plain_http_urls(self):
        for bad in ["-a Calculator", "file:///etc/passwd", "javascript:alert(1)", "ftp://x", "",
                    "http://a b", "http://a/$(id)", "http://a/`id`", "http://a/'x'", 'http://a/"x"',
                    "http://a/\nb", "http://a/\0", None, 42]:
            self.assertFalse(pu.open_url(bad), bad)
        self.assertEqual(self.popen.calls, [])

    def test_unknown_system_does_nothing(self):
        self.system = "Windows"
        self.assertFalse(pu.open_url("http://127.0.0.1:7878/"))
        self.assertEqual(self.popen.calls, [])

    def test_missing_opener_returns_false(self):
        self.popen.error = FileNotFoundError("xdg-open")
        self.assertFalse(pu.open_url("http://127.0.0.1:7878/"))


class OpenPathTest(Base):
    def test_linux_open_and_reveal(self):
        self.assertTrue(pu.open_path(self.file))
        self.assertEqual(self.popen.cmd, ["xdg-open", str(self.file)])
        self.assertTrue(pu.open_path(self.file, reveal=True))
        self.assertEqual(self.popen.cmd, ["xdg-open", str(self.tmp)])      # its folder
        self.assertTrue(pu.open_path(self.tmp, reveal=True))
        self.assertEqual(self.popen.cmd, ["xdg-open", str(self.tmp)])      # a folder itself
        self.assert_safe()

    def test_mac_open_and_reveal(self):
        self.system = "macOS"
        self.assertTrue(pu.open_path(str(self.file), reveal=True))
        self.assertEqual(self.popen.cmd, ["open", "-R", str(self.file)])
        self.assertTrue(pu.open_path(str(self.file)))
        self.assertEqual(self.popen.cmd, ["open", str(self.file)])

    def test_names_that_look_like_options_stay_paths(self):
        for name in TRICKY:
            if "/" in name:
                continue
            p = self.tmp / name
            p.write_text("x")
            cwd = os.getcwd()
            os.chdir(self.tmp)
            try:
                self.assertTrue(pu.open_path(name))
            finally:
                os.chdir(cwd)
            arg = self.popen.cmd[-1]
            self.assertTrue(arg.startswith("/"), arg)
            self.assertEqual(Path(arg), p)

    def test_missing_or_invalid_paths(self):
        for bad in [self.tmp / "nope", "bad\0path", None, 3.5]:
            self.assertFalse(pu.open_path(bad), bad)
        self.assertEqual(self.popen.calls, [])


class VSCodeTest(Base):
    def test_linux_uses_the_first_cli_found(self):
        found = {"codium": "/usr/bin/codium"}
        with mock.patch.object(pu.shutil, "which", side_effect=found.get):
            self.assertEqual(pu.vscode_cli(), "/usr/bin/codium")
            self.assertTrue(pu.open_in_vscode(self.tmp))
        self.assertEqual(self.popen.cmd, ["/usr/bin/codium", str(self.tmp)])
        found = {"code": "/usr/bin/code", "codium": "/usr/bin/codium"}
        with mock.patch.object(pu.shutil, "which", side_effect=found.get):
            self.assertEqual(pu.vscode_cli(), "/usr/bin/code")

    def test_linux_without_vscode(self):
        with mock.patch.object(pu.shutil, "which", return_value=None):
            self.assertIsNone(pu.vscode_cli())
            self.assertFalse(pu.open_in_vscode(self.tmp))
        self.assertEqual(self.popen.calls, [])

    def test_mac_opens_the_app(self):
        self.system = "macOS"
        self.assertTrue(pu.open_in_vscode(self.file))
        self.assertEqual(self.popen.cmd, ["open", "-a", "Visual Studio Code", str(self.file)])


class NotifyTest(Base):
    def test_mac_passes_texts_as_arguments(self):
        self.system = "macOS"
        script = ["-e", "on run argv",
                  "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                  "-e", "end run"]
        for text in TRICKY:
            self.assertTrue(pu.notify(text, text))
            cmd = self.popen.cmd
            self.assertEqual(cmd, ["osascript", *script, "--", text, text])   # never part of the script
        self.assert_safe()

    def test_linux_notify_send(self):
        self.assertTrue(pu.notify("-x Kopernikus", "<b>done</b> & 3 files"))
        cmd = self.popen.cmd
        self.assertEqual(cmd[0], "notify-send")
        self.assertIn("--app-name=Kopernikus", cmd)
        self.assertEqual(cmd[-3:], ["--", "-x Kopernikus", "&lt;b&gt;done&lt;/b&gt; &amp; 3 files"])
        self.assert_safe()

    def test_linux_without_notify_send_is_silent(self):
        self.popen.error = FileNotFoundError("notify-send")
        self.assertFalse(pu.notify("Kopernikus", "Finished."))

    def test_unknown_system_does_nothing(self):
        self.system = "Windows"
        self.assertFalse(pu.notify("Kopernikus", "Finished."))
        self.assertEqual(self.popen.calls, [])

    def test_nul_bytes_and_long_texts(self):
        self.assertTrue(pu.notify("a\0b", "x" * 5000))
        title, body = self.popen.cmd[-2:]
        self.assertEqual(title, "ab")
        self.assertEqual(len(body), 1000)
        self.assertTrue(body.endswith("…"))


class LaunchTest(unittest.TestCase):
    def test_returns_before_the_program_ends(self):
        release = threading.Event()
        proc = mock.Mock(wait=mock.Mock(side_effect=lambda: release.wait(5)))
        with mock.patch.object(pu.subprocess, "Popen", return_value=proc) as popen:
            start = time.monotonic()
            self.assertTrue(pu._launch(["xdg-open", "/tmp"]))
            self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(popen.call_args.kwargs["stdout"], subprocess.DEVNULL)
        release.set()

    def test_errors_become_false(self):
        for error in (FileNotFoundError(), PermissionError(), ValueError("embedded null byte")):
            with mock.patch.object(pu.subprocess, "Popen", side_effect=error):
                self.assertFalse(pu._launch(["x"]))


class ShellTest(unittest.TestCase):
    def test_shells(self):
        with mock.patch.object(pu, "system_name", return_value="macOS"):
            self.assertEqual(pu.shell(), "/bin/zsh")
        with mock.patch.object(pu, "system_name", return_value="Linux"), \
                mock.patch.object(pu.os, "access", side_effect=lambda p, m: p == "/usr/bin/bash"):
            self.assertEqual(pu.shell(), "/usr/bin/bash")
        with mock.patch.object(pu, "system_name", return_value="Linux"), \
                mock.patch.object(pu.os, "access", return_value=False), \
                mock.patch.object(pu.shutil, "which", return_value=None):
            self.assertEqual(pu.shell(), "/bin/sh")


class StartServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for p in (mock.patch.object(pu.config, "HOME", self.home),
                  mock.patch.object(pu.config, "LOG_DIR", self.home / "logs")):
            p.start()
            self.addCleanup(p.stop)
        self.popen = Fake()

    def run_with(self, system, run_code, unit=False):
        unit_path = self.home / "kopernikus.service"
        if unit:
            unit_path.write_text("[Service]\n")
        done = mock.Mock(returncode=run_code)
        with mock.patch.object(pu, "system_name", return_value=system), \
                mock.patch.object(pu, "unit_file", return_value=unit_path), \
                mock.patch.object(pu.subprocess, "run", return_value=done) as run, \
                mock.patch.object(pu.subprocess, "Popen", self.popen):
            return pu.start_server(), run

    def test_launchd(self):
        how, run = self.run_with("macOS", 0)
        self.assertEqual(how, "launchd")
        self.assertEqual(run.call_args.args[0], ["launchctl", "kickstart", f"gui/{os.getuid()}/local.kopernikus"])
        self.assertEqual(self.popen.calls, [])

    def test_systemd(self):
        how, run = self.run_with("Linux", 0, unit=True)
        self.assertEqual(how, "systemd")
        self.assertEqual(run.call_args.args[0], ["systemctl", "--user", "start", "kopernikus.service"])

    def test_detached_process_without_a_service(self):
        how, run = self.run_with("Linux", 0, unit=False)
        self.assertEqual(how, "process")
        run.assert_not_called()
        cmd, kw = self.popen.calls[0]
        self.assertEqual(cmd, [sys.executable, "-m", "kopernikus", "serve"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual((self.home / "kopernikus.pid").read_text().strip(), "4242")
        self.assertTrue((self.home / "logs" / "kopernikus.log").exists())

    def test_falls_back_when_the_service_does_not_start(self):
        how, _ = self.run_with("macOS", 113)
        self.assertEqual(how, "process")
        how, _ = self.run_with("Linux", 1, unit=True)
        self.assertEqual(how, "process")

    def test_nothing_starts(self):
        self.popen.error = OSError("no python")
        how, _ = self.run_with("Linux", 0)
        self.assertEqual(how, "")


class RealProcessTest(unittest.TestCase):
    def test_launch_does_not_wait(self):
        start = time.monotonic()
        self.assertTrue(pu._launch([sys.executable, "-c", "import time; time.sleep(2)"]))
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertFalse(pu._launch(["kopernikus-no-such-program-xyz"]))


if __name__ == "__main__":
    unittest.main()
