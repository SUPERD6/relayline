"""Is this computer online at all? Asked only after an attempt failed with words of a lost connection: with no network
every vendor fails the same way, so going on with another one would only spend tries (docs/timeouts.md). A connection is
opened and closed: the service's host name goes over the wire (DNS, the proxy, TLS), no login and nothing of the task."""
from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Mapping
from urllib.parse import urlsplit

from . import childenv

EACH, ALL = 5.0, 7.0            # seconds for one look, and for all of them (they run side by side)
AGAIN = 5.0                     # before the second look: a computer that just woke is not back on its Wi-Fi yet
_WORDS = re.compile(
    r"ENETUNREACH|ENETDOWN|EHOSTUNREACH|ECONNREFUSED|ECONNRESET|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|getaddrinfo|"
    r"connection[ _](?:failed|refused|reset|error|closed|timed out|aborted)|(?:network|host) is (?:unreachable|down)|"
    r"no (?:route to host|such host|internet)|(?:could not|couldn't|failed to|unable to) (?:resolve|connect)|name resolution|"
    r"error sending request|fetch failed|waiting for network|dns error|stream disconnected", re.IGNORECASE)


def sounds_offline(*texts: str | None) -> bool:
    """Words any tool prints when a connection fails; they only decide whether to look."""
    return any(_WORDS.search(t or "") for t in texts)


def services() -> list[str]:
    """Where the tools' own services are (Adapter.services)."""
    from . import agents
    return list(dict.fromkeys(url for name in agents.NAMES for url in agents.get(name).services))


def _elsewhere(cli: str, env: Mapping[str, str]) -> bool:
    """Do the variables this tool reads send it to another address than its own service (a company's gateway, a model on
    this computer)? That one failing says nothing about the tools' own services, and those failing nothing about it.
    Another tool's variables, or a provider's that this attempt did not use, do not count."""
    from . import agents
    routes = set(childenv.NATIVE_OWN.get(cli, ())) & {*childenv.CLAUDE_ROUTE, *childenv.OPENAI_ROUTE}
    own = {urlsplit(url).hostname for url in agents.get(cli).services}
    for name, value in env.items():
        if value and name.upper() in routes:
            try:
                if urlsplit(value).hostname not in own:         # a switch such as "1" has no host either
                    return True
            except ValueError:
                return True
    return False


def _proxy() -> tuple[str, int] | None:
    """The http proxy in the variables, or that Windows or macOS is set to. ValueError: one ccx cannot look through."""
    import urllib.request               # here and below: loading these takes longer than most commands of ccx
    proxies = urllib.request.getproxies()
    said = proxies.get("https") or proxies.get("all") or proxies.get("socks")
    if not said:
        return None
    to = urlsplit(said if "//" in said else f"http://{said}")
    if to.scheme.lower() != "http" or not to.hostname:
        raise ValueError(f"not an http proxy: {to.scheme}")
    return to.hostname, to.port or 80


def _answers(host: str, port: int, proxy: tuple[str, int] | None) -> bool:
    """Does somebody at that address talk to us (through `proxy`)? What it says does not matter, a certificate neither."""
    import socket
    import ssl
    with socket.create_connection(proxy or (host, port), EACH) as s:
        if proxy:
            s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode("ascii"))
            said = b""
            while b"\r\n\r\n" not in said and len(said) < 65536 and (more := s.recv(4096)):
                said += more
            first = said.split(b"\r\n", 1)[0].split()
            if len(first) < 2 or not first[0].startswith(b"HTTP/"):
                return False
            if first[1] != b"200":                          # 5xx: the proxy itself gets nowhere; else (a login, a rule)
                return not first[1].startswith(b"5")        # somebody decided, which is no missing network
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE          # nothing is sent over it
        with ctx.wrap_socket(s, server_hostname=host):
            return True


def _nobody() -> bool:
    """No service answered in time, directly or through the proxy."""
    proxy = _proxy()
    ways = [(urlsplit(url), way) for url in services() for way in dict.fromkeys((None, proxy))]
    reached, over, failed = threading.Event(), threading.Event(), []

    def look(to, way):
        try:
            if _answers(to.hostname, to.port or 443, way):
                reached.set()
                return
        except (OSError, ValueError):
            pass
        failed.append(to)
        if len(failed) == len(ways):
            over.set()

    for way in ways:
        threading.Thread(target=look, args=way, daemon=True).start()
    end = time.monotonic() + ALL
    while not (reached.is_set() or over.is_set()) and time.monotonic() < end:
        reached.wait(0.05)
    return bool(ways) and not reached.is_set()


def offline(cli: str, env: Mapping[str, str]) -> bool:
    """After an attempt of `cli` on its own service that ran with `env`. False also when ccx cannot tell: a tool whose
    service it does not know (a module) may use one in the house."""
    from . import agents
    if os.environ.get("CCX_NO_NET_LOOK") or not agents.get(cli).services or _elsewhere(cli, env):
        return False
    try:
        if not _nobody():
            return False
        time.sleep(AGAIN)
        return _nobody()
    except (OSError, ValueError, RuntimeError):         # a proxy it cannot look through, no thread to be had
        return False
