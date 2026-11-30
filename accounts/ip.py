"""Find the IP address of whoever made a request (owner: Jack).

By default this is REMOTE_ADDR, which a client cannot fake. Behind Render's proxy that is
the proxy's address, so two environment variables tell it which header to trust:

    LOGIN_IP_HEADER    e.g. HTTP_X_FORWARDED_FOR or HTTP_TRUE_CLIENT_IP  (empty = REMOTE_ADDR only)
    LOGIN_IP_PROXIES   how many trusted proxies add to that header (default 1)

The header can be sent by the client, and each proxy adds its own entry on the end. So we
never take the first value; we count back from the end by the number of proxies we trust.
Anything that isn't a valid IP address, or a header shorter than expected, falls back to
REMOTE_ADDR.
"""

import ipaddress
import os


def _valid(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def client_ip(request):
    if request is None:
        return None
    remote = _valid(request.META.get("REMOTE_ADDR"))

    header = os.environ.get("LOGIN_IP_HEADER", "").strip()
    if not header:
        return remote

    entries = [part.strip() for part in request.META.get(header, "").split(",") if part.strip()]
    try:
        proxies = max(1, int(os.environ.get("LOGIN_IP_PROXIES", "1")))
    except ValueError:
        proxies = 1
    if len(entries) < proxies:
        return remote
    return _valid(entries[-proxies]) or remote
