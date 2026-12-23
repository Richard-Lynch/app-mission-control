"""A headless browser for the end-to-end test (local/e2e.py): it lays the built web app out.

The browser is the `browser` service of local/compose.e2e.yaml, a pinned image that holds
nothing but a headless Chromium. Nothing is installed on the host or in the devcontainer, and no
package is added: this module drives it with the standard library alone, over the DevTools protocol on the
browser's own pipe (`--remote-debugging-pipe`: one JSON message after another, each ended by a NUL
byte), which the service hands to the container's stdin and stdout.

What it is for: the one thing no test in jsdom can see, which is where things end up on a screen
of a given width.
"""

import base64
import json
import os
import select
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import TracebackType
from typing import Self

# How long the browser has to answer one command, and a page to show what is waited for.
ANSWER_S = 30.0
SHOWN_S = 30.0

# Every element that reaches outside the layout viewport, and the widths that say whether the
# page scrolls sideways. `clientWidth` of the root is the layout viewport: on a phone it is the
# device's width whatever the content does, so content wider than it is a horizontal scroll.
OVERFLOW = """
(() => {
  const root = document.documentElement;
  const width = root.clientWidth;
  const outside = [...document.body.querySelectorAll('*')].filter((element) => {
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && (box.right > width + 0.5 || box.left < -0.5);
  });
  // Named in a failure: the innermost of them, which are what is too wide, not what holds it.
  const innermost = outside.filter(
    (element) => ![...element.children].some((child) => outside.includes(child)),
  );
  return {
    width,
    scroll: Math.max(root.scrollWidth, document.body.scrollWidth),
    elements: document.body.querySelectorAll('*').length,
    outside: outside.length,
    first: innermost.slice(0, 5).map((element) => {
      const name = element.tagName.toLowerCase() +
        (typeof element.className === 'string' && element.className ? '.' + element.className : '');
      const reach = Math.round(element.getBoundingClientRect().right);
      return name + ' reaches ' + reach + ' px: ' + (element.textContent || '').trim().slice(0, 60);
    }),
  };
})()
"""


# How long one try at pulling the browser's image may take, and how many tries it gets.
PULL_S = 180.0
PULL_TRIES = 2


class BrowserError(Exception):
    """The browser's image could not be pulled, or the browser did not start, did not answer,
    or refused a command.
    """


def pull(
    command: Sequence[str],
    env: dict[str, str],
    registry: str,
    *,
    run: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run,
) -> None:
    """Pull the browser's image with `command`, within bounds: each try is ended after `PULL_S`
    seconds, and a try that fails or runs out of time is made once more. The image comes from a
    registry the test does not control, so a failure says so by name: it is not the app's.
    """
    said = ""
    for _ in range(PULL_TRIES):
        try:
            done = run(
                list(command),
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=PULL_S,
            )
        except subprocess.TimeoutExpired:
            said = f"no answer in {PULL_S:.0f} s"
            continue
        if done.returncode == 0:
            return
        said = f"exit {done.returncode}: {done.stderr.strip()[-500:]}"
    raise BrowserError(
        f"the browser's image could not be pulled from {registry} in {PULL_TRIES} tries"
        f" (the last: {said}). This is the registry or the network, not the app: run it again."
    )


class Browser:
    """One headless browser with one page, for as long as the `with` block lasts."""

    def __init__(self, command: Sequence[str], env: dict[str, str]) -> None:
        self._log = tempfile.TemporaryFile()
        self._process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            env=env,
        )
        self._buffer = b""
        self._next = 0
        self._session: str | None = None
        self._width = 0
        self._height = 0

    def __enter__(self) -> Self:
        try:
            target = self._call("Target.createTarget", {"url": "about:blank"})
            attached = self._call(
                "Target.attachToTarget",
                {"targetId": target["targetId"], "flatten": True},
            )
            self._session = str(attached["sessionId"])
            self._call("Page.enable", {})
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """End the browser; its container goes with it (`run --rm`)."""
        if self._process.poll() is None:
            try:
                self._send("Browser.close", {})
                self._process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self._process.kill()
                self._process.wait()
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe is not None:
                pipe.close()
        self._log.close()

    def _said(self) -> str:
        """The end of what the browser wrote to stderr, for a failure's message."""
        self._log.seek(0)
        return self._log.read().decode(errors="replace")[-2000:]

    def _send(self, method: str, params: dict[str, object]) -> int:
        self._next += 1
        message: dict[str, object] = {
            "id": self._next,
            "method": method,
            "params": params,
        }
        if self._session is not None:
            message["sessionId"] = self._session
        pipe = self._process.stdin
        if pipe is None:
            raise BrowserError("the browser has no stdin")
        try:
            pipe.write(json.dumps(message).encode() + b"\0")
            pipe.flush()
        except OSError as error:
            raise BrowserError(f"the browser is gone: {self._said()}") from error
        return self._next

    def _read(self, deadline: float) -> dict[str, object]:
        """The browser's next message: an answer or an event."""
        pipe = self._process.stdout
        if pipe is None:
            raise BrowserError("the browser has no stdout")
        while b"\0" not in self._buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([pipe], [], [], left)[0]:
                raise BrowserError(f"the browser did not answer: {self._said()}")
            chunk = os.read(pipe.fileno(), 1 << 16)
            if not chunk:
                raise BrowserError(f"the browser ended: {self._said()}")
            self._buffer += chunk
        raw, _, self._buffer = self._buffer.partition(b"\0")
        try:
            message = json.loads(raw)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise BrowserError(f"not a message: {raw[:200]!r}; {self._said()}")
        return message

    def _call(self, method: str, params: dict[str, object]) -> dict[str, object]:
        """Send one command and wait for its answer; events in between are passed over."""
        sent = self._send(method, params)
        deadline = time.monotonic() + ANSWER_S
        while True:
            message = self._read(deadline)
            if message.get("id") != sent:
                continue
            if "error" in message:
                raise BrowserError(f"{method} was refused: {message['error']}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise BrowserError(f"{method} answered no result")
            return result

    def screen(self, width: int, height: int, *, dark: bool = False) -> None:
        """A phone-like screen `width` CSS pixels wide, in the light or the dark scheme."""
        self._width, self._height = width, height
        self._size(height)
        self._call(
            "Emulation.setEmulatedMedia",
            {
                "features": [
                    {
                        "name": "prefers-color-scheme",
                        "value": "dark" if dark else "light",
                    }
                ]
            },
        )

    def _size(self, height: int) -> None:
        self._call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": self._width,
                "height": height,
                "deviceScaleFactor": 1,
                "mobile": True,
            },
        )

    def evaluate(self, expression: str) -> object:
        """What a JavaScript expression is worth in the page, by value."""
        result = self._call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in result:
            raise BrowserError(f"the page threw: {result['exceptionDetails']}")
        value = result.get("result")
        return value.get("value") if isinstance(value, dict) else None

    def open(self, url: str, shown: str) -> None:
        """Go to `url` afresh and wait until the expression `shown` is true in the page."""
        # Through a blank page: going from one `#/...` address to another alone is not a load.
        for address in ("about:blank", url):
            self._call("Page.navigate", {"url": address})
        self.wait(shown)

    def open_with(self, script: str, url: str, shown: str) -> None:
        """As `open`, with `script` run in the page before anything of its own: for that one load."""
        added = self._call("Page.addScriptToEvaluateOnNewDocument", {"source": script})
        try:
            self.open(url, shown)
        finally:
            self._call(
                "Page.removeScriptToEvaluateOnNewDocument",
                {"identifier": added["identifier"]},
            )

    def wait(self, shown: str) -> None:
        """Wait until the expression `shown` is true in the page."""
        deadline = time.monotonic() + SHOWN_S
        while not self.evaluate(f"Boolean({shown})"):
            if time.monotonic() > deadline:
                text = self.evaluate("document.body ? document.body.innerText : ''")
                raise BrowserError(
                    f"the page never showed {shown}; it says: {str(text)[:300]!r}"
                )
            time.sleep(0.1)

    def overflow(self) -> dict[str, object]:
        """The page's widths and what reaches outside the screen (`OVERFLOW`)."""
        found = self.evaluate(OVERFLOW)
        if not isinstance(found, dict):
            raise BrowserError("the page did not measure itself")
        return found

    def screenshot(self, path: Path) -> None:
        """The whole page, not only the screenful, as a PNG at `path`."""
        # The screen is made as tall as the page for the shot, so that what is fixed to the
        # screen's foot (the navigation on a phone) is at the page's foot, once.
        tall = self.evaluate("document.documentElement.scrollHeight")
        if not isinstance(tall, int):
            raise BrowserError("the page has no height")
        self._size(max(tall, self._height))
        try:
            shot = self._call("Page.captureScreenshot", {"format": "png"})
        finally:
            self._size(self._height)
        path.write_bytes(base64.b64decode(str(shot["data"])))
