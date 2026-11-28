#!/usr/bin/env python3
"""Run picocom and automatically interrupt U-Boot's autoboot countdown.

Ctrl-T disables/enables automatic space keys for the current/next countdown.
Ctrl-C exits the helper; picocom's normal Ctrl-A, Ctrl-X sequence also works.
"""

from __future__ import annotations

import argparse
import os
import pty
import re
import select
import shutil
import signal
import sys
import termios
import time
import tty
class AutobootKeyer:
    """Small state machine that only sends keys around a U-Boot countdown."""

    COUNTDOWN = b"Hit any key to stop autoboot:"
    BOOT_START_MARKERS = (
        b"Starting kernel",
        b"Booting Linux",
    )
    PROMPT = re.compile(rb"(?:^|[\r\n])(?:=>|U-Boot>|pluto>|Pluto>|Zynq>)\s*$")

    def __init__(self, interval: float = 0.08, burst_seconds: float = 4.0):
        self.interval = interval
        self.burst_seconds = burst_seconds
        self.buffer = bytearray()
        self.enabled = True
        self.active_until: float | None = None
        self.next_key_at = 0.0

    @property
    def active(self) -> bool:
        return self.active_until is not None

    def feed(self, data: bytes, now: float) -> list[str]:
        """Consume console output and return human-readable state changes."""
        self.buffer.extend(data)
        del self.buffer[:-2048]
        events: list[str] = []

        marker_at = self.buffer.find(self.COUNTDOWN)
        if marker_at >= 0:
            # Consume this marker so later output chunks don't keep re-arming it.
            del self.buffer[: marker_at + len(self.COUNTDOWN)]
            if self.enabled:
                self.active_until = now + self.burst_seconds
                self.next_key_at = now
                events.append("U-Boot countdown detected; sending spaces to stop autoboot")

        if self.active:
            if any(marker in self.buffer for marker in self.BOOT_START_MARKERS):
                self.active_until = None
                events.append("boot started; automatic spaces stopped")
            elif self.PROMPT.search(self.buffer):
                self.active_until = None
                events.append("U-Boot prompt detected; automatic spaces stopped")
            elif self.active_until is not None and now >= self.active_until:
                self.active_until = None
                events.append("automatic key window expired; console remains interactive")

        return events

    def due(self, now: float) -> bool:
        if not self.active or now < self.next_key_at:
            return False
        self.next_key_at = now + self.interval
        return True

    def toggle(self) -> str:
        self.enabled = not self.enabled
        if not self.enabled:
            was_active = self.active
            self.active_until = None
            return "automatic spaces disabled" if not was_active else "automatic spaces stopped"
        return "automatic spaces enabled for the next U-Boot countdown"


def _message(text: str) -> None:
    os.write(sys.stdout.fileno(), f"\r\n[autoboot helper] {text}\r\n".encode())


def run_console(port: str, baud: int, interval: float, burst_seconds: float) -> int:
    picocom = shutil.which("picocom")
    if picocom is None:
        print("picocom is not installed or not on PATH", file=sys.stderr)
        return 127

    keyer = AutobootKeyer(interval=interval, burst_seconds=burst_seconds)
    child_pid, master_fd = pty.fork()
    if child_pid == 0:
        os.execv(picocom, [picocom, "--baud", str(baud), "--flow", "n", port])

    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    saved_termios = None
    if os.isatty(stdin_fd):
        saved_termios = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)

    _message("picocom active; auto-interrupt watches for U-Boot. Ctrl-T toggles it; Ctrl-C exits.")
    try:
        while True:
            timeout = min(0.05, max(0.0, keyer.next_key_at - time.monotonic())) if keyer.active else 0.1
            readable, _, _ = select.select([stdin_fd, master_fd], [], [], timeout)

            if stdin_fd in readable:
                keys = os.read(stdin_fd, 1024)
                forwarded = bytearray()
                for key in keys:
                    if key == 0x03:  # Ctrl-C is local so cleanup is reliable in raw mode.
                        raise KeyboardInterrupt
                    if key == 0x14:  # Ctrl-T is a local auto-key toggle.
                        _message(keyer.toggle())
                    else:
                        forwarded.append(key)
                if forwarded:
                    os.write(master_fd, forwarded)

            if master_fd in readable:
                try:
                    output = os.read(master_fd, 4096)
                except OSError:
                    break
                if not output:
                    break
                os.write(stdout_fd, output)
                for event in keyer.feed(output, time.monotonic()):
                    _message(event)

            now = time.monotonic()
            if keyer.due(now):
                os.write(master_fd, b" ")

            ended_pid, status = os.waitpid(child_pid, os.WNOHANG)
            if ended_pid:
                return os.waitstatus_to_exitcode(status)
    except KeyboardInterrupt:
        _message("exiting")
    finally:
        if saved_termios is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved_termios)
        try:
            os.close(master_fd)
        except OSError:
            pass
        try:
            os.kill(child_pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(child_pid, 0)
        except ChildProcessError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="/dev/ttyUSB1", help="serial device (default: /dev/ttyUSB1)")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--interval", type=float, default=0.08, help="seconds between automatic spaces")
    parser.add_argument("--burst-seconds", type=float, default=4.0, help="maximum keying window after countdown")
    args = parser.parse_args(argv)
    if args.interval <= 0 or args.burst_seconds <= 0:
        parser.error("--interval and --burst-seconds must be positive")
    return run_console(args.port, args.baud, args.interval, args.burst_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
