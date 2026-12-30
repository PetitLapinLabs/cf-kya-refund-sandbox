"""Exercise fixture startup with small local Python children."""

import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from server_fixture import running_server


class ServerStartup(unittest.TestCase):
    def check_child(self, script, message, timeout=5, ready=False):
        children = []
        spawn = subprocess.Popen

        def record(*args, **kwargs):
            children.append(spawn(*args, **kwargs))
            return children[-1]

        command = [sys.executable, "-B", "-u", "-c", "import sys,time; " + script]
        with patch("server_fixture.subprocess.Popen", record):
            with self.assertRaisesRegex(AssertionError, message):
                with running_server(command, timeout) as url:
                    self.assertTrue(ready)
                    self.assertEqual(url, "http://127.0.0.1:1234")
                    raise AssertionError("body failed")
        self.assertIsNotNone(children[0].returncode)
        self.assertTrue(children[0].stdout.closed)
        self.assertNotIn("server-announcement", [t.name for t in threading.enumerate()])

    def test_partial_line_times_out(self):
        self.check_child("print('{', end=''); time.sleep(10)", "startup timed out", 1)

    def test_eof_includes_stderr(self):
        self.check_child("sys.exit('fixture failed')", "EOF.*fixture failed")

    def test_malformed_announcement(self):
        for line in ("bad", "{}", '{"url":"invalid"}', "x" * 5000):
            with self.subTest(prefix=line[:20]):
                self.check_child(f"print({line!r}); time.sleep(10)", "malformed")

    def test_cleanup_on_body_failure(self):
        self.check_child(
            """print('{"url":"http://127.0.0.1:1234"}'); time.sleep(10)""",
            "body failed",
            ready=True,
        )
