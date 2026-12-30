"""Bounded startup for the tests' single-line loopback servers."""

import json
import re
import subprocess
import tempfile
import threading
from contextlib import contextmanager

LIMIT = 4096


def _read_url(reader, lines, timeout):
    reader.join(timeout)
    if reader.is_alive():
        raise AssertionError("startup timed out")
    if not lines or not lines[0]:
        raise AssertionError("EOF during startup")
    line = lines[0]
    try:
        if len(line) > LIMIT or not line.endswith(b"\n"):
            raise ValueError("oversized or incomplete line")
        url = json.loads(line)["url"]
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
        if not match or int(match[1]) > 65535:
            raise ValueError("invalid loopback URL")
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise AssertionError(f"malformed announcement: {line[:200]!r}") from exc
    return url


@contextmanager
def running_server(command, timeout=5):
    # Redirect stderr so verbose failures cannot fill a pipe.
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=errors
    ) as child:
        lines = []
        reader = threading.Thread(
            target=lambda: lines.append(child.stdout.readline(LIMIT + 1)),
            name="server-announcement",
        )
        try:
            reader.start()
            try:
                url = _read_url(reader, lines, timeout)
            except AssertionError as exc:
                size = errors.seek(0, 2)
                errors.seek(max(0, size - LIMIT))
                detail = errors.read(LIMIT).decode(errors="replace")
                raise AssertionError(f"{exc}; stderr: {detail}") from exc
            yield url
        finally:
            child.terminate()
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=4)
            if reader.ident is not None:
                reader.join(timeout=4)
            if reader.is_alive():
                raise AssertionError("startup reader did not stop")
