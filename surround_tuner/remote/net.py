"""The PC's address on the home network, and its firewall."""

from __future__ import annotations

import ipaddress
import json
import socket

from ..engine import host

# Virtual interfaces a phone on the Wi-Fi can't reach.
_VIRTUAL = ("lo", "docker", "podman", "br-", "virbr", "veth", "tun", "tap", "wg", "tailscale", "zt", "vnet",
            "nordlynx", "proton", "cni")
_HOME_NETWORKS = [ipaddress.ip_network(n) for n in
                  ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8")]


def is_home_address(address: str) -> bool:
    """Whether an address belongs to a private home network, or this PC."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is None:
            return ip.is_loopback
        ip = ip.ipv4_mapped
    return any(ip in net for net in _HOME_NETWORKS)


def parse_addresses(ip_json: str, route_json: str = "[]") -> list[str]:
    """Home network addresses from ``ip -j addr`` and ``ip -j route``, the one
    with the default route first."""
    try:
        links, routes = json.loads(ip_json or "[]"), json.loads(route_json or "[]")
    except ValueError:
        return []
    default = {r.get("dev") for r in routes if r.get("dst") == "default"}
    found = []
    for link in links:
        dev = link.get("ifname") or ""
        if dev.startswith(_VIRTUAL) or "UP" not in link.get("flags", ["UP"]):
            continue
        for info in link.get("addr_info") or []:
            addr = info.get("local") or ""
            if info.get("family") == "inet" and is_home_address(addr):
                found.append((dev not in default, addr.startswith("169.254."), len(found), addr))
    return [f[-1] for f in sorted(found)]


def home_addresses() -> list[str]:
    links = host.run(["ip", "-j", "-4", "addr", "show"], timeout=5)
    routes = host.run(["ip", "-j", "-4", "route", "show"], timeout=5)
    found = parse_addresses(links.stdout if links.ok else "", routes.stdout if routes.ok else "[]")
    if found:
        return found
    # No iproute2: ask the kernel which address it would use. Connecting a
    # UDP socket sends nothing.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            addr = s.getsockname()[0]
        except OSError:
            return []
    return [addr] if is_home_address(addr) else []


# ---- firewall -----------------------------------------------------------------------

FIREWALL_OPEN = "open"
FIREWALL_BLOCKED = "blocked"
FIREWALL_UNKNOWN = "unknown"


def firewall_state(port: int) -> str:
    """Whether firewalld (Bazzite, Fedora) lets phones reach the port."""
    res = host.run(["firewall-cmd", f"--query-port={port}/tcp"], timeout=8)
    if res.returncode == 0:
        return FIREWALL_OPEN
    if res.returncode == 1 and res.stdout.strip() == "no":
        return FIREWALL_BLOCKED
    return FIREWALL_UNKNOWN  # not running, not installed or not allowed to ask


def firewall_commands(port: int) -> list[list[str]]:
    return [["firewall-cmd", f"--add-port={port}/tcp"],
            ["firewall-cmd", "--permanent", f"--add-port={port}/tcp"]]


def open_firewall(port: int) -> bool:
    """Open the port, now and after a restart. The desktop asks for the
    administrator password."""
    return all(host.run(argv, timeout=120).ok for argv in firewall_commands(port))
