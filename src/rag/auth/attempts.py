"""Limits on failed sign-ins, against password guessing. Failures are counted over the last 15 minutes, and further
tries are refused, before any password check, once there are:

- PER_USERNAME_AND_ADDRESS for one username from one address: someone guessing one person's password;
- PER_ADDRESS from one address: someone trying many usernames. Higher, because the people of one office usually share
  an address;
- PER_USERNAME for one username from everywhere: guessing spread over many addresses. Much higher, because anyone who
  knows a username could otherwise lock its owner out with a handful of tries.

An unknown username counts like a known one, so a refusal doesn't tell which usernames exist. A refused try doesn't
count, so waiting always helps.

A try is counted before the password is checked and given back if it turns out not to be a wrong password, so many
tries at the same moment can't get past a limit together. The counts are in this process's memory, which is enough
because the API runs as a single process (see rag.api.jobs); a restart clears them.

Change password checks the current password under the same limits but with counts of its own, so wrong guesses there (at
a computer left signed in, say) don't stop the owner from signing in.
"""

import ipaddress
import math
import threading
import time
from collections.abc import Callable, Sequence

WINDOW_SECONDS = 15 * 60
PER_USERNAME_AND_ADDRESS = 5
PER_ADDRESS = 20
PER_USERNAME = 50

Key = tuple[str | None, str | None]  # (username, address); None = any


class TooManyAttempts(Exception):
    """The try was refused unchecked; the message is for the person, `retry_after` in seconds."""

    def __init__(self, retry_after: int, reason: str):
        minutes = math.ceil(retry_after / 60)
        super().__init__(f"{reason} Try again in {minutes} minute{'' if minutes == 1 else 's'}.")
        self.retry_after = retry_after


class SignInAttempts:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 reason: str = "Too many failed sign-in attempts."):
        self._clock = clock
        self._reason = reason  # how a refusal's message starts
        self._lock = threading.Lock()
        self._failures: dict[Key, list[float]] = {}  # when each failure (or try still being checked) started
        self._next_cleanup = 0.0

    def start(self, username: str, address: str) -> "Attempt":
        """Count one try as failed. Raises TooManyAttempts instead when a limit is reached."""
        username = _same_username(username)
        limits: dict[Key, int] = {(username, address): PER_USERNAME_AND_ADDRESS, (None, address): PER_ADDRESS,
                                  (username, None): PER_USERNAME}
        with self._lock:
            now = self._clock()
            self._forget_old(now)
            wait = 0.0
            for key, limit in limits.items():
                recent = [t for t in self._failures.get(key, []) if now - t < WINDOW_SECONDS]
                if len(recent) >= limit:
                    wait = max(wait, recent[-limit] + WINDOW_SECONDS - now)
            if wait:
                raise TooManyAttempts(max(1, math.ceil(wait)), self._reason)
            for key in limits:
                self._failures.setdefault(key, []).append(now)
        return Attempt(self, username, address, now)

    def forget_username(self, username: str) -> None:
        """Let this username try again at once, from any address (an administrator reset the password)."""
        username = _same_username(username)
        with self._lock:
            for key in [key for key in self._failures if key[0] == username]:
                del self._failures[key]

    def _give_back(self, username: str, address: str, started: float) -> None:
        with self._lock:
            for key in ((username, address), (None, address), (username, None)):
                times = self._failures.get(key, [])
                if started in times:
                    times.remove(started)

    def _forget_pair(self, username: str, address: str) -> None:
        with self._lock:
            self._failures.pop((username, address), None)

    def _forget_old(self, now: float) -> None:
        """Once a minute, drop what no longer counts, so the memory used doesn't grow for ever."""
        if now < self._next_cleanup:
            return
        self._next_cleanup = now + 60
        kept = {key: [t for t in times if now - t < WINDOW_SECONDS] for key, times in self._failures.items()}
        self._failures = {key: times for key, times in kept.items() if times}


class Attempt:
    """One counted try. Left alone, it stays counted as a failure."""

    def __init__(self, attempts: SignInAttempts, username: str, address: str, started: float):
        self._attempts = attempts
        self._key = (username, address)
        self._started = started

    def not_a_failure(self) -> None:
        """The password was never found wrong (e.g. the database was down): don't count this try."""
        self._attempts._give_back(*self._key, self._started)

    def succeeded(self) -> None:
        """The person signed in: their own earlier mistakes here no longer count. The address's other failures still
        do, or anyone with an account could guess at other people's without end."""
        self.not_a_failure()
        self._attempts._forget_pair(*self._key)


def _same_username(username: str) -> str:
    return username.strip().lower()  # as the users table compares them


def client_address(peer: str | None, forwarded_for: Sequence[str], proxies: int) -> str:
    """The visitor's address, to count sign-ins by. `peer` is the address of the connection, `forwarded_for` the
    request's X-Forwarded-For headers, and `proxies` how many proxies stand in front of the app (TRUSTED_PROXY_COUNT).

    Each proxy adds the address it was called from at the end of the header, so with one proxy the last entry is the
    visitor. Anything before it was sent by the visitor, who can write what they like there, and is never used.
    An entry may carry a port (Azure App Service adds one). IPv6 visitors are counted by their /64 network: one
    connection usually has all of its addresses to choose from.
    """
    if proxies:
        entries = [entry.strip() for header in forwarded_for for entry in header.split(",")]
        found = _address(entries[-proxies]) if len(entries) >= proxies else None
        if found:
            return found
    return _address(peer or "") or peer or "unknown"


def _address(text: str) -> str | None:
    """An address as "203.0.113.7", or as an IPv6 network; None when `text` isn't one."""
    if text.startswith("["):  # [2001:db8::1]:443
        text = text[1:].partition("]")[0]
    elif text.count(":") == 1:  # 203.0.113.7:443
        text = text.partition(":")[0]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((int(address), 64), strict=False))
