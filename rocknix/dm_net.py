# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""How the app asks for what is public: its own releases (dm_update), cameras and roads (dm_data). Nothing about the
handheld or the driver goes out, and no other host than the one that is asked ever hears of it."""
from functools import cache
import math


TIMEOUT = 15
NEVER = math.inf  # Of `again`: asking the same once more does not help.


@cache
def _opener():
    from urllib.error import HTTPError  # Seldom needed: not at the start of the app.
    from urllib.parse import urlsplit
    from urllib.request import HTTPRedirectHandler, build_opener

    class SameSite(HTTPRedirectHandler):
        """Called before anything goes to the new address."""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if urlsplit(newurl)[:2] != urlsplit(req.full_url)[:2]:  # Scheme, and host with port: never from https to http.
                raise HTTPError(req.full_url, code, 'sent elsewhere', headers, fp)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return build_opener(SameSite)


def opened(url, **headers):
    """User-Agent: only the name of the app, the same for everybody. Without any, the network before the site may refuse
    the request."""
    from urllib.request import Request

    return _opener().open(Request(url, headers={'User-Agent': 'kiseki-linux', **headers}), timeout=TIMEOUT)


def again(error):
    """The least seconds until another try can help: 0 after trouble on the way, what the site says when it has too much
    to do, NEVER after any other answer."""
    code = getattr(error, 'code', None)
    if code is None:
        return 0
    if code != 429 and code < 500:
        return NEVER
    wait = (error.headers.get('Retry-After') if error.headers else None) or '0'
    return int(wait) if wait.isascii() and wait.isdigit() else 3600  # Or a date.
