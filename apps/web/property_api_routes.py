"""Authenticated client API for published property lookups."""
from __future__ import annotations

import hmac
import logging
import os
import re
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field


MAX_BATCH_CODES = 5
_CODE_PATTERN = re.compile(r"^[0-9]{3,32}$")
_DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_PUBLIC_PROPERTY_FIELDS = (
    "code", "title", "city", "area", "space", "is_rental", "images",
    "publication_status", "is_published", "link", "full_link", "ptype",
    "trade_type", "price_per_meter", "price", "deposit", "rent", "floor",
    "rooms", "total_floors", "units_per_floor", "year", "direction",
    "build_type", "doc_type", "land_area", "plot_width", "passage",
    "basement_area", "height", "front_length", "amenities",
)
_BEARER_SCHEME = HTTPBearer(auto_error=False)
_LOGGER = logging.getLogger(__name__)


class PropertyCodesRequest(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=MAX_BATCH_CODES)


def _require_api_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER_SCHEME)],
) -> None:
    expected = os.getenv("PROPERTY_LOOKUP_API_KEY", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail={
            "code": "api_not_configured",
            "message": "Property lookup API is not configured",
        })

    supplied = credentials.credentials.strip() if credentials else ""
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthorized", "message": "A valid Bearer API key is required"},
            headers={"WWW-Authenticate": "Bearer"},
        )


def _normalize_code(value: str) -> str:
    code = str(value).strip().translate(_DIGIT_TRANSLATION)
    if not _CODE_PATTERN.fullmatch(code):
        raise HTTPException(status_code=422, detail={
            "code": "invalid_code",
            "message": "Each code must contain 3 to 32 digits",
        })
    return code


def _public_images(value) -> list[dict[str, str]]:
    """Expose only HTTPS gallery URLs already normalized by the source client.

    Preserves provider thumbnails (Phase 11): cards use ``thumbnail``,
    dialogs use ``image``. Legacy consumers reading ``image`` are unaffected.
    """
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        raw_url = item.get("image") if isinstance(item, dict) else item
        if not isinstance(raw_url, str):
            continue
        raw_url = raw_url.strip()
        if raw_url.startswith("/"):
            raw_url = "https://cdn.obizim.ir" + raw_url
        elif not raw_url.startswith("http"):
            raw_url = "https://cdn.obizim.ir/" + raw_url.lstrip("/")
        parsed = urlsplit(raw_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            continue
        entry = {"image": raw_url.strip()}
        thumb = item.get("thumbnail") if isinstance(item, dict) else None
        if isinstance(thumb, str) and thumb.strip():
            thumb_url = thumb.strip()
            if thumb_url.startswith("/"):
                thumb_url = "https://cdn.obizim.ir" + thumb_url
            elif not thumb_url.startswith("http"):
                thumb_url = "https://cdn.obizim.ir/" + thumb_url.lstrip("/")
            tparsed = urlsplit(thumb_url)
            if tparsed.scheme == "https" and tparsed.hostname and not tparsed.username and not tparsed.password:
                entry["thumbnail"] = thumb_url
        result.append(entry)
    return result


def _public_property(prop: dict) -> dict:
    """Return the explicit public listing contract; never serialize raw source data."""
    result = {key: prop[key] for key in _PUBLIC_PROPERTY_FIELDS if key in prop}
    result["images"] = _public_images(prop.get("images"))
    result.update({key: prop.get(key) for key in ("published_at", "updated_at")})
    return result


def _lookup_property(code: str) -> tuple[str, dict | None]:
    # Imported here to keep the web route registration independent of bot startup.
    from bot.api_client import fetch_property_by_code

    try:
        prop = fetch_property_by_code(code)
    except Exception:
        _LOGGER.exception("Property source lookup failed")
        return "unavailable", None
    if isinstance(prop, dict) and prop.get("source_unavailable"):
        return "unavailable", None
    if not isinstance(prop, dict):
        return "not_found", None
    if prop.get("is_published") is not True:
        return "not_found", None
    return "found", _public_property(prop)


def register_property_api_routes(app: FastAPI) -> None:
    @app.get("/api/v1/properties/{code}", tags=["Public property API"])
    def get_property(code: str, _: None = Depends(_require_api_key)):
        normalized_code = _normalize_code(code)
        status, prop = _lookup_property(normalized_code)
        if status == "unavailable":
            return JSONResponse(
                status_code=502,
                content={"ok": False, "error": {
                    "code": "source_unavailable",
                    "message": "The property source is temporarily unavailable",
                }},
                headers={"Cache-Control": "no-store"},
            )
        if status == "not_found":
            return JSONResponse(
                status_code=404,
                content={"ok": False, "error": {
                    "code": "not_found",
                    "message": "No published property was found for this code",
                    "property_code": normalized_code,
                }},
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            content={"ok": True, "data": prop},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/properties/batch", tags=["Public property API"])
    def get_properties(payload: PropertyCodesRequest, _: None = Depends(_require_api_key)):
        normalized_codes = list(dict.fromkeys(_normalize_code(code) for code in payload.codes))
        results = []
        found = not_found = unavailable = 0

        # Keep source calls bounded and sequential to avoid overloading the upstream API.
        for code in normalized_codes:
            status, prop = _lookup_property(code)
            if status == "found":
                found += 1
                results.append({"code": code, "status": "found", "data": prop})
            elif status == "not_found":
                not_found += 1
                results.append({"code": code, "status": "not_found", "data": None})
            else:
                unavailable += 1
                results.append({"code": code, "status": "source_unavailable", "data": None})

        return JSONResponse(
            status_code=502 if unavailable else 200,
            content={
                "ok": unavailable == 0,
                "count": len(results),
                "found": found,
                "not_found": not_found,
                "unavailable": unavailable,
                "results": results,
            },
            headers={"Cache-Control": "no-store"},
        )
