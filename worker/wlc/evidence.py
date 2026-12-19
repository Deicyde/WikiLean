"""Read small pinned source excerpts from public GitHub repositories."""
from __future__ import annotations

import http.client
import re
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from wikilean.site import _NoRedirect, SiteError


class SourceUnavailable(SiteError):
    def __init__(self):
        super().__init__("Pinned source is temporarily unavailable.")


@lru_cache(maxsize=6)
def _source(url: str) -> str:
    # No model-supplied URL, bearer header, shell, redirects, or checkout.
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(url, timeout=18) as response:
            raw = response.read(2_000_001)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (404, 410):
            return ""
        raise SourceUnavailable() from None
    except (OSError, http.client.HTTPException):
        # An exception is not cached. Keep the passage eligible after an outage.
        raise SourceUnavailable() from None
    return raw.decode("utf-8", "replace") if len(raw) <= 2_000_000 else ""


def excerpt(library: dict, module: str, name: str, location: dict | None = None) -> str:
    repo = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)", str(library.get("repo", "")), re.ASCII)
    commit = str(library.get("commit", ""))
    if not repo or any(s in {".", ".."} for s in repo.groups()) or not re.fullmatch("[a-f0-9]{40}", commit):
        return ""
    if not module or not all(re.fullmatch(r"[\w']+", part) for part in module.split(".")):
        return ""
    path = module.replace(".", "/") + ".lean"
    if library.get("id") == "lean-core":
        path = "src/" + path
    prefix = "https://raw.githubusercontent.com/" + "/".join(repo.groups()) + "/" + commit + "/"
    body = _source(prefix + urllib.parse.quote(path, safe="/"))
    lines = body.splitlines()
    if location and location.get("commit") == commit and type(location.get("line")) is int:
        start = location["line"] - 1
        if 0 <= start < len(lines):
            end_line = location.get("end_line")
            end = end_line if type(end_line) is int and end_line > start else start + 12
            return "\n".join(lines[max(0, start-3):min(end, start+40)])[:3000]
    # A short name is admissible here only after the index verified the full name
    # in this module. Leave overloaded or generated declarations to a human.
    tail = re.escape(name.split(".")[-1])
    pattern = re.compile(r"^\s*(?:@\[.*?\]\s*)?(?:(?:protected|noncomputable|private|public|unsafe|partial|nonrec)\s+)*"
                         r"(?:theorem|lemma|def|abbrev|inductive|class|structure|instance|opaque)\s+"
                         r"(?:[\w']+\.)*" + tail + r"(?=\s|$|[:({\[])")
    matches = [i for i, line in enumerate(lines) if pattern.search(line)]
    if len(matches) != 1:
        return ""
    i = matches[0]
    return "\n".join(lines[max(0,i-4):i+18])[:2800]
