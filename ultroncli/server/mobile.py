"""Phone pairing helpers - LAN addresses + QR code.

UltronCLI runs on the PC and serves the chat UI over HTTP, so the same UI
runs on a phone with nothing to install.  These helpers answer the only
question that matters for that: *which URL do I open on my phone?*

``mobile_info()`` reports every LAN address the machine answers on, and
``qr_svg()`` renders a scannable code so the phone camera can open the UI
without typing an IP address.
"""

from __future__ import annotations

import socket
import threading
from typing import Dict, List

from ultroncli.server import qr as qr_mod

_PRIVATE_PREFIXES = ("10.", "192.168.", "172.16.", "172.17.", "172.18.",
                     "172.19.", "172.2", "172.30.", "172.31.")
_SKIP_PREFIXES = ("127.", "0.", "169.254.", "255.")


def _usable(ip: str) -> bool:
    return bool(ip) and not ip.startswith(_SKIP_PREFIXES)


def _hostname_ips(timeout: float = 1.5) -> List[str]:
    """Resolve the machine name without ever blocking the UI.

    Windows can sit on a broken DNS resolver for several seconds; the phone
    panel must not wait for it, so the lookup runs in a throwaway thread.
    """
    found: List[str] = []

    def worker() -> None:
        try:
            _name, _aliases, ips = socket.gethostbyname_ex(socket.gethostname())
            found.extend(ips)
        except OSError:
            pass

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout)
    return list(found)


def lan_addresses() -> List[str]:
    """Best-effort list of this machine's LAN IPv4 addresses.

    The UDP ``connect`` does not send a packet - it only asks the OS which
    local address would be used for the default route, which is exactly the
    one a phone on the same Wi-Fi needs.
    """
    found: List[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.3)
            sock.connect(("8.8.8.8", 80))
            found.append(sock.getsockname()[0])
    except OSError:
        pass
    found.extend(_hostname_ips())

    primary = []
    for ip in found:
        if _usable(ip) and ip not in primary:
            primary.append(ip)
    # private ranges first: those are the ones phones can actually reach
    primary.sort(key=lambda ip: (not ip.startswith(_PRIVATE_PREFIXES), ip))
    return primary


_LOCAL_HOST_PREFIXES = ("localhost", "127.", "[::1]", "0.0.0.0")


def _origin_url(host_header: str) -> str:
    """The address the browser actually used, when it was not localhost.

    ``Host`` is an HTTP authority (``192.168.1.20:8787``), so it maps
    straight onto a URL without guessing a port.
    """
    host = (host_header or "").strip()
    if not host or host.lower().startswith(_LOCAL_HOST_PREFIXES):
        return ""
    return f"http://{host}/"


def mobile_info(port: int, bind: str = "",
                origin_host: str = "") -> Dict[str, object]:
    """Everything the UI needs to show the pairing panel."""
    urls = [f"http://{ip}:{port}/" for ip in lan_addresses()]
    current = _origin_url(origin_host)
    if current and current not in urls:
        urls.insert(0, current)
    loopback_only = bool(bind) and (bind.startswith("127.") or bind == "localhost")
    target = urls[0] if urls else f"http://localhost:{port}/"
    return {
        "ok": True,
        "port": port,
        "bind": bind or "0.0.0.0",
        "hostname": socket.gethostname(),
        "urls": [] if loopback_only else urls,
        "current_url": current,
        "all_urls": urls,
        "local_url": f"http://localhost:{port}/",
        "qr_target": target,
        "qr": "/api/mobile/qr.svg",
        "loopback_only": loopback_only,
        "ready": bool(urls) and not loopback_only,
    }


def qr_svg(text: str) -> str:
    """SVG QR code for ``text`` (raises ValueError if it is too long)."""
    return qr_mod.to_svg(text)
