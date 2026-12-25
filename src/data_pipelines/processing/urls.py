"""Canonical source URLs, for telling when two lessons point at the same file
(documents/pipelines/audio.md, the `shared_url` hold).

קול חי's files are served under three hosts, path for path:

    media.kcm.fm/wp-uploads/X
    files.93fm.co.il/uploads/X          (the legacy host, emess-radio-plan.md §2.4)
    www.emess.co.il/wp-content/uploads/X

All three map to the last. The result is a comparison key, not a URL to fetch: the
scheme becomes https, the host loses case and a `www.`-less emess, and the path is
percent-decoded, since the same Hebrew file name is stored both raw and encoded.
"""

from urllib.parse import unquote, urlsplit, urlunsplit

_EMESS_HOST = "www.emess.co.il"
_EMESS_PREFIX = "/wp-content/uploads/"

# host → the path prefix it serves the emess uploads under.
_ALIASES = {
    "media.kcm.fm": "/wp-uploads/",
    "files.93fm.co.il": "/uploads/",
    "emess.co.il": _EMESS_PREFIX,
    _EMESS_HOST: _EMESS_PREFIX,
}


def canonical_source_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    path = unquote(parts.path)
    prefix = _ALIASES.get(host)
    if prefix is not None and path.startswith(prefix):
        host, path = _EMESS_HOST, _EMESS_PREFIX + path.removeprefix(prefix)
    scheme = "https" if parts.scheme in ("http", "https") else parts.scheme
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    return urlunsplit((scheme, netloc, path, parts.query, ""))
