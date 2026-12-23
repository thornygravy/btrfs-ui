"""Finds the real visitor's address when btrfs-ui sits behind a reverse proxy.

Without this every request seems to come from the proxy, so the login limit would count all
visitors together: five wrong passwords from anyone would lock everybody out.
"""
import ipaddress


def parse_networks(value):
    """'172.18.0.0/16, 10.0.0.5' -> list of networks. Raises ValueError on anything else."""
    nets = []
    for part in (value or "").split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


def _is_trusted(addr, networks):
    return any(addr in net for net in networks)


def client_address(peer, forwarded_for, networks):
    """The visitor's address. X-Forwarded-For is only believed when the request came from one of
    the trusted proxies, and read from the right: the entries a visitor typed themselves are on the
    left, so the first address that is not one of our own proxies is the visitor."""
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not networks or not forwarded_for or not _is_trusted(peer_ip, networks):
        return peer
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        try:
            ip = ipaddress.ip_address(hop)
        except ValueError:
            return peer   # something that is not an address: do not guess
        if not _is_trusted(ip, networks):
            return str(ip)
    return str(ipaddress.ip_address(hops[0])) if hops else peer


class TrustedProxy:
    """WSGI middleware: replaces REMOTE_ADDR with the visitor's address (see client_address)."""

    def __init__(self, app, networks):
        self.app = app
        self.networks = networks

    def __call__(self, environ, start_response):
        if self.networks:
            environ["REMOTE_ADDR"] = client_address(
                environ.get("REMOTE_ADDR", ""), environ.get("HTTP_X_FORWARDED_FOR", ""), self.networks)
        return self.app(environ, start_response)
