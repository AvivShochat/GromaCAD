"""Fetching a URL that an agent or a document asked for, without letting it reach this computer or the
local network.

import_model and the Photo tool can download a file from a url. Left open, a url could point at the machine
itself (http://127.0.0.1:8765, other local services) or at addresses that only exist inside a home or office
network or a cloud provider's metadata service. open_url() allows only http/https and refuses any url whose
host resolves to a loopback, private, link-local or otherwise non-public address, so a download can only reach
the public internet.

Two things that a plain "resolve, check, then fetch" misses are closed here:
  * the address is looked up once and the connection is then made to that same address (it is pinned), so a
    name that answers with a public address to the check and a local one to the fetch (DNS rebinding) cannot
    slip through;
  * redirects are followed by hand, and every hop is checked again, so a public url that redirects to
    http://127.0.0.1/ or the cloud metadata address is refused at the redirect.
"""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit, urljoin

MAX_REDIRECTS = 5


class UrlNotAllowed(Exception):
    """A url that GromaCAD will not fetch (wrong scheme, or it points at this computer / the local network)."""


def _check_ip(ip):
    """Raise UrlNotAllowed unless ip (an ip_address) is a public internet address."""
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise UrlNotAllowed("%s is on this computer or the local network, not the public internet" % ip)


def _resolve_public(host):
    """Every address `host` resolves to, each as an ip_address; raises UrlNotAllowed if any is not public.
    A literal ip in the url is checked directly and returned."""
    try:
        ip = ipaddress.ip_address(host)       # a literal ip in the url
    except ValueError:
        return _lookup(host)                  # a name: every address it resolves to must be public
    _check_ip(ip)
    return [ip]


def _lookup(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise UrlNotAllowed("the address %r could not be looked up (%s)" % (host, e))
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])    # drop any IPv6 zone id
        _check_ip(ip)
        ips.append(ip)
    if not ips:
        raise UrlNotAllowed("the address %r could not be looked up" % host)
    return ips


def check_url(url):
    """Raise UrlNotAllowed unless `url` is an http/https url whose host resolves only to public addresses.
    Returns the parsed url. Does not connect."""
    u = urlsplit(str(url).strip())
    if u.scheme.lower() not in ("http", "https"):
        raise UrlNotAllowed("the url must start with http:// or https://")
    if u.username or u.password:
        raise UrlNotAllowed("the url must not carry a user name or password")
    if not u.hostname:
        raise UrlNotAllowed("the url has no host")
    _resolve_public(u.hostname)
    return u


def _connect(u, ip, timeout):
    """An http(s) connection to `u`'s host made to the already-checked address `ip` (pinned). The TLS name and
    the Host header stay the host in the url, so the certificate is still checked against the real name."""
    host = u.hostname
    port = u.port or (443 if u.scheme.lower() == "https" else 80)
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    # open the socket to the address we already checked, rather than letting a name be resolved again
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect((str(ip), port))
    except OSError:
        s.close()
        raise
    if u.scheme.lower() == "https":
        ctx = ssl.create_default_context()
        s = ctx.wrap_socket(s, server_hostname=host)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.sock = s
    return conn


def open_url(url, timeout=60, limit=None, user_agent="GromaCAD"):
    """Fetch an http/https url, returning its bytes (at most limit + 1 if limit is given). The host is checked and
    the connection pinned to the checked address; redirects are followed by hand and every hop is checked again.
    Raises UrlNotAllowed for a url (or a redirect) that points at this computer or the local network."""
    current = str(url).strip()
    for _ in range(MAX_REDIRECTS + 1):
        u = check_url(current)                 # scheme + host public (re-checked on every redirect)
        ip = _resolve_public(u.hostname)[0]    # the address the connection is pinned to
        conn = _connect(u, ip, timeout)
        try:
            path = (u.path or "/") + (("?" + u.query) if u.query else "")
            conn.putrequest("GET", path, skip_accept_encoding=True)
            conn.putheader("Host", u.netloc)
            conn.putheader("User-Agent", user_agent)
            conn.putheader("Accept", "*/*")
            conn.endheaders()
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                current = urljoin(current, resp.getheader("Location"))
                resp.read(1)
                conn.close()
                continue
            return resp.read() if limit is None else resp.read(limit + 1)
        finally:
            conn.close()
    raise UrlNotAllowed("the url redirects too many times")
