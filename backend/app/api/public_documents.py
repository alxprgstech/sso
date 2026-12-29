"""Public legal representations: no session, database, network or protocol authority."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Request, Response

from app.legal import DOCUMENTS

router = APIRouter(include_in_schema=False)
PATHS = ("/privacy", "/terms", "/cookies", "/data-consent")
_CACHE = "public, max-age=300, must-revalidate"
_Q = re.compile(r"(?:0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)\Z")
_ESCAPE = re.compile(r"([\\`*_{}\[\]()#+.!|>~<>-])")


def _plain(value: str) -> str:
    # Render one paragraph of plain text, never raw HTML/links/lists/code blocks.
    return _ESCAPE.sub(r"\\\1", " ".join(value.split()))


def render(doc: Mapping[str, Any]) -> bytes:
    lines = [
        f"# {_plain(doc['title'])}",
        "",
        f"- Документ: {_plain(doc['id'])}",
        f"- Версия: {_plain(doc['version'])}",
        f"- Статус: {_plain(doc['status'])}",
        "",
        *(_plain(p) + "\n" for p in doc["paragraphs"]),
    ]
    return ("\n".join(lines)).encode("utf-8")


def _quality_parameters(params: list[str]) -> list[str | None]:
    declared = []
    for param in params:
        name, sep, value = param.strip().partition("=")
        if name.strip() == "q":
            declared.append(value.strip() if sep else None)
    return declared


def _quality_score(value: str | None) -> int:
    if value is None or not _Q.fullmatch(value):
        return 0
    whole, _, frac = value.partition(".")
    return int(whole) * 1000 + int(frac.ljust(3, "0"))


def _media_quality(params: list[str]) -> int:
    declared = _quality_parameters(params)
    if not declared:
        return 1000
    if len(declared) != 1:
        return 0
    return _quality_score(declared[0])


def _accept_scores(accept: str) -> dict[str, int]:
    scores: dict[str, int] = {}
    for part in (accept.strip() or "*/*").lower().split(","):
        media, *params = part.strip().split(";")
        media = media.strip()
        if media not in {"text/html", "text/markdown", "text/*", "*/*"}:
            continue
        scores[media] = max(scores.get(media, 0), _media_quality(params))
    return scores


def _qualities(accept: str) -> tuple[int, int, bool, bool]:
    """Specific ranges override wildcards (in particular explicit q=0)."""
    if len(accept) > 8192:
        return 0, 0, True, True
    scores = _accept_scores(accept)
    if not scores:  # An explicit unrelated media type accepts neither representation.
        return 0, 0, True, True
    wildcard = scores.get("text/*", scores.get("*/*"))
    html = scores.get("text/html", wildcard)
    md = scores.get("text/markdown", wildcard)
    # A sole explicit exclusion of Markdown is a request for the normal SPA.
    if html is None and md == 0:
        html = 1000
    return html or 0, md or 0, html == 0, md == 0


def _error(status: int, head: bool) -> Response:
    body = b"Invalid representation parameter" if status == 400 else b"Not acceptable"
    return Response(
        b"" if head else body,
        status_code=status,
        media_type="text/plain",
        headers={"Cache-Control": "no-store", "Vary": "Accept", "Content-Length": str(len(body))},
    )


def _preferred_representation(accept: str) -> tuple[bool, int | None]:
    html, md, _, _ = _qualities(accept)
    if not (html or md):
        return False, 406
    return md > html, None


def _explicit_representation(modes: list[str], accept: str) -> tuple[bool, int | None]:
    if len(modes) != 1 or modes[0] not in {"0", "1", "off", "on", "false", "true"}:
        return False, 400
    markdown = modes[0] in {"1", "on", "true"}
    _, _, html_forbidden, md_forbidden = _qualities(accept)
    forbidden = md_forbidden if markdown else html_forbidden
    return (False, 406) if forbidden else (markdown, None)


def _representation(modes: list[str], accept: str) -> tuple[bool, int | None]:
    return _explicit_representation(modes, accept) if modes else _preferred_representation(accept)


def _markdown_response(request: Request, head: bool) -> Response:
    path = request.url.path
    doc = next(d for d in DOCUMENTS if d["path"] == path and path in PATHS)
    body = render(doc)
    etag = '"md-' + hashlib.sha256(body).hexdigest() + '"'
    headers = {
        "ETag": etag,
        "Vary": "Accept",
        "Cache-Control": _CACHE,
        "X-Content-Type-Options": "nosniff",
    }
    candidates = ",".join(request.headers.getlist("if-none-match")).split(",")
    if any((v.strip() == "*" or v.strip().removeprefix("W/") == etag) for v in candidates):
        return Response(status_code=304, headers=headers)
    headers["Content-Length"] = str(len(body))
    return Response(
        b"" if head else body, media_type="text/markdown; charset=utf-8", headers=headers
    )


async def document(request: Request) -> Response:
    head = request.method == "HEAD"
    markdown, error = _representation(
        request.query_params.getlist("ai_mode"), ",".join(request.headers.getlist("accept"))
    )
    if error is not None:
        return _error(error, head)
    if not markdown:
        # Consumed by nginx (or Vite middleware), never reflect a supplied path.
        return Response(headers={"X-Accel-Redirect": "/index.html", "Vary": "Accept"})
    return _markdown_response(request, head)


for _path in PATHS:
    router.add_api_route(_path, document, methods=["GET", "HEAD"], name="public_legal_document")
