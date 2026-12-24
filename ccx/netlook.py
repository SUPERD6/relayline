"""Is this computer online at all? Asked only after an attempt failed with words of a lost connection: with no network
every vendor fails the same way, so going on with another one would only spend tries (docs/features.md, "When the
network is gone"). A connection is opened and closed; no request, login or name is sent."""
from __future__ import annotations

import os
import re
import socket
import ssl
import threading
import time
import urllib.request
from urllib.parse import urlsplit

EACH, ALL = 5.0, 7.0                         # seconds for one look, and for all of them (they run side by side)
_WORDS = re.compile(
    r"ENETUNREACH|ENETDOWN|EHOSTUNREACH|ECONNREFUSED|ECONNRESET|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|getaddrinfo|"
    r"connection[ _](?:failed|refused|reset|error|closed|timed out|aborted)|(?:network|host) is (?:unreachable|down)|"
    r"no (?:route to host|such host|internet)|(?:could not|couldn't|failed to|unable to) (?:resolve|connect)|name resolution|"
    r"error sending request|fetch failed|waiting for network|dns error|stream disconnected", re.IGNORECASE)


def sounds_offline(*texts: str | None) -> bool:
    """Words any tool prints when a connection fails; they only decide whether to look."""
    return any(_WORDS.search(t or "") for t in texts)


def services(env) -> list[str]:
    """Where the tools' own services are (Adapter.services); "$NAME" is an address the person set in that variable.
    One on this computer says nothing about the network."""
    from . import agents
    said = [s for name in agents.NAMES for s in agents.get(name).services]
    urls = dict.fromkeys(env.get(s[1:], "") if s.startswith("$") else s for s in said)
    return [u for u in urls if (urlsplit(u).hostname or "localhost") not in ("localhost", "127.0.0.1", "::1")]


def _proxy(scheme: str) -> str | None:
    proxies = urllib.request.getproxies()                   # the variables, else what Windows or macOS is set to
    return proxies.get(scheme) or proxies.get("all")


def _answers(url: str, proxy: str | None) -> bool:
    """Does somebody at that address talk to us (through `proxy`)? What it says does not matter, a certificate neither."""
    to = urlsplit(url)
    host, port = to.hostname, to.port or (80 if to.scheme == "http" else 443)
    via = urlsplit(proxy if "//" in proxy else f"//{proxy}") if proxy else None
    with socket.create_connection((via.hostname, via.port or 80) if via else (host, port), EACH) as s:
        if via:
            s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode("ascii"))
            said = s.recv(4096).split(b"\r\n", 1)[0].split()
            if len(said) < 2 or not said[0].startswith(b"HTTP/"):
                return False
            if said[1] != b"200":                           # 5xx: the proxy itself gets nowhere; else (a login, a rule)
                return not said[1].startswith(b"5")         # somebody decided, which is no missing network
        if to.scheme == "http":
            return True
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE          # nothing is sent over it
        with ctx.wrap_socket(s, server_hostname=host):
            return True


def offline(env=None) -> bool:
    """True only when every look failed; one that cannot be made this way (a SOCKS proxy) counts as online."""
    env = os.environ if env is None else env
    if env.get("CCX_NO_NET_LOOK"):
        return False
    urls = services(env)
    ways = []
    for url in urls:
        proxy = _proxy(urlsplit(url).scheme)
        if proxy and proxy.lower().startswith("socks"):
            return False
        ways += [(url, None)] + ([(url, proxy)] if proxy else [])
    reached, failed = threading.Event(), []

    def look(url, proxy):
        try:
            if _answers(url, proxy):
                reached.set()
                return
        except (OSError, ValueError):
            pass
        failed.append(url)
        if len(failed) == len(ways):
            over.set()

    over = threading.Event()
    for way in ways:
        threading.Thread(target=look, args=way, daemon=True).start()
    end = time.monotonic() + ALL
    while not (reached.is_set() or over.is_set()) and time.monotonic() < end:
        reached.wait(0.05)
    return bool(ways) and not reached.is_set()
