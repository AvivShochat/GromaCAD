"""Fetching a URL that an agent or a document asked for, without letting it reach this computer or the
local network.

import_model and the Photo tool can download a file from a url. Left open, a url could point at the machine
itself (http://127.0.0.1:8765, other local services) or at addresses that only exist inside a home or office
network or a cloud provider's metadata service. open_url() allows only http/https, resolves the host, and
refuses a url that resolves to a loopback, private, link-local or otherwise non-public address, so a download
can only reach the public internet.
"""
import ipaddress
import socket
import urllib.request
from urllib.parse import urlsplit


class UrlNotAllowed(Exception):
    """A url that GromaCAD will not fetch (wrong scheme, or it points at this computer / the local network)."""


def _public_ip(host):
    """The resolved addresses of `host`, each as an ip_address; raises UrlNotAllowed if any is not public."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise UrlNotAllowed("the address %r could not be looked up (%s)" % (host, e))
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])    # drop any IPv6 zone id
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise UrlNotAllowed("%s resolves to %s, which is on this computer or the local network, not the public "
                                "internet" % (host, ip))
        ips.append(ip)
    if not ips:
        raise UrlNotAllowed("the address %r could not be looked up" % host)
    return ips


def check_url(url):
    """Raise UrlNotAllowed unless `url` is an http/https url whose host resolves only to public addresses.
    Returns the parsed url."""
    u = urlsplit(str(url).strip())
    if u.scheme.lower() not in ("http", "https"):
        raise UrlNotAllowed("the url must start with http:// or https://")
    if u.username or u.password:
        raise UrlNotAllowed("the url must not carry a user name or password")
    host = u.hostname
    if not host:
        raise UrlNotAllowed("the url has no host")
    try:                                   # a literal ip in the url is checked directly
        ip = ipaddress.ip_address(host)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise UrlNotAllowed("%s is on this computer or the local network, not the public internet" % ip)
    except ValueError:
        _public_ip(host)                   # a name: every address it resolves to must be public
    return u


def open_url(url, timeout=60, limit=None, user_agent="GromaCAD"):
    """Fetch an http/https url after check_url, returning its bytes (at most limit + 1 if limit is given).
    Raises UrlNotAllowed for a url that points at this computer or the local network."""
    check_url(url)
    req = urllib.request.Request(str(url).strip(), headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read() if limit is None else r.read(limit + 1)
