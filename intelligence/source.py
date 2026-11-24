"""Adapter contract and loss-aware normalization; no API/cache calls on import."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
import math
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from .store import digest

EXTRACTOR_VERSION = "melketabriz-structured/1"
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class SourceError(Exception):
    def __init__(self, code, *, retryable=True, retry_after=0):
        delay=float(retry_after)
        self.code, self.retryable, self.retry_after = code, retryable, min(max(delay,0),3600) if math.isfinite(delay) else 0
        super().__init__(code)


@dataclass
class Observation:
    # No matching row is NOT an observation of removal or sale.
    status: str
    raw: dict | None
    observed_at: str


class SourceAdapter(Protocol):
    def fetch(self, code: str, config: dict) -> Observation: ...


class MelketabrizAdapter:
    def fetch(self, code, config):
        # Import only inside the independent child process; never in requests.
        from bot.api_client import fetch_analytics_observation
        value = fetch_analytics_observation(code, config)
        return Observation(**value)


def source_config(config):
    """Only existing approved source configuration is accepted from the server."""
    url = str(config["api_base_url"]).rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in {"http","https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("نشانی منبع نامعتبر است")
    return {"adapter":"melketabriz", "api_base_url":url, "source_id":str(config["source_id"])[:120],
            "source_version":str(config["source_version"])[:120],
            "price_unit":config.get("price_unit") if config.get("price_unit") in {"IRR","IRT"} else "unknown"}


def codes_from(value, maximum=100):
    if isinstance(value,str): value = [value]
    if not isinstance(value,list) or any(not isinstance(item,str) for item in value) or len(value)>maximum:
        raise ValueError("کدها باید متن یا فهرست محدود متن باشند")
    parts = list(dict.fromkeys(p for item in value for p in re.split(r"[\s,،;]+",item.translate(_DIGITS).strip()) if p))
    if not 1 <= len(parts) <= maximum or any(not re.fullmatch(r"[0-9]{1,32}",p) for p in parts):
        raise ValueError("حداکثر ۱۰۰ کد عددی معتبر مجاز است")
    return parts


def number(value):
    if isinstance(value,bool) or value is None: return None
    if isinstance(value,dict): value = value.get("value", value.get("amount"))
    if not isinstance(value,(int,float,str,Decimal)): return None
    text = str(value).translate(_DIGITS).replace(",", "").replace("٬", "").replace("٫", ".").strip()
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?",text): return None
    try:
        result = Decimal(text)
        return result if result.is_finite() and abs(result)<Decimal("1e19") else None
    except InvalidOperation: return None


def label(value):
    if isinstance(value,dict): value = value.get("name")
    return " ".join(value.split())[:200] if isinstance(value,str) and value.strip() else None


def timestamp(value):
    if not isinstance(value,str): return None
    try:
        dt = datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else None
    except ValueError: return None


def normalize(raw, config):
    """Whitelist raw fields; never retain contacts, tokens, realtor or customer data."""
    if not isinstance(raw,dict): raise SourceError("invalid_response",retryable=False)
    inputs = raw.get("inputs") if isinstance(raw.get("inputs"),dict) else {}
    fields = {}
    minimized = {"inputs":{}}
    def field(name,path,transform):
        container,key = (inputs,path.split(".")[1]) if path.startswith("inputs.") else (raw,path)
        present = key in container
        original = container.get(key)
        value = transform(original) if present else None
        state = "present" if value is not None else "missing_from_source" if present else "not_observed"
        fields[name] = {"value":str(value) if isinstance(value,Decimal) else value,
                        "state":state,"kind":"structured_api" if value is not None else "unknown","path":path}
        if present:
            target = minimized["inputs"] if container is inputs else minimized
            # Store only normalized safe values, not arbitrary source objects.
            target[key] = fields[name]["value"]
        return value
    positive = lambda value: (n if (n:=number(value)) is not None and n>0 else None)
    integer = lambda value: (int(n) if (n:=number(value)) is not None and n==int(n) and abs(n)<=10000 else None)
    boolean = lambda value: value if isinstance(value,bool) else None
    field("asking_price","totalPrice",positive)
    field("deposit","deposite_price",positive); field("rent","rent_price",positive)
    area = field("area","space",positive)
    for name,key in (("floor","floor"),("rooms","rooms"),("year","year"),("total_floors","totalFloors"),("units_per_floor","unitsPerFloor")):
        field(name,"inputs."+key,integer)
    for key in ("parking","elevator"): field(key,"inputs."+key,boolean)
    for name,key in (("advertised_deed_type","docType"),("direction","direction"),("build_type","buildType")):
        field(name,"inputs."+key,label)
    for name,key in (("city","city"),("neighborhood","area"),("property_type","propertyType"),("title","title")):
        field(name,key,label)
    field("is_rental","isRental",boolean)
    published = field("is_published","isPublished",boolean)
    expired = field("is_expired","isExpired" if "isExpired" in raw else "expired",boolean)
    status_path=next((key for key in ("currentStatus","publicationStatus","status","state") if key in raw),"currentStatus")
    field("source_status",status_path,label)
    expires_path=next((key for key in ("expiresAt","expirationDate","expiredAt","validUntil") if key in raw),"expiresAt")
    field("source_expires_at",expires_path,timestamp)
    availability_origin=fields["is_expired"] if expired is True else fields["is_published"]
    fields["availability"] = {"value":"expired" if expired is True else "published" if published is True else "unpublished" if published is False else "unknown",
                              "state":availability_origin["state"],"kind":availability_origin["kind"],"path":availability_origin["path"]}
    fields["price_unit"] = {"value":config["price_unit"],"state":"present" if config["price_unit"]!="unknown" else "not_observed",
                           "kind":"source_configuration" if config["price_unit"]!="unknown" else "unknown","path":"source_configuration.price_unit"}
    source_ppm = field("price_per_sqm","pricePerMeter",positive)
    if source_ppm is None and area and fields["asking_price"]["value"]:
        fields["price_per_sqm"] = {"value":str((Decimal(fields["asking_price"]["value"])/area).quantize(Decimal(".0001"))),
                                  "state":"present","kind":"derived_numeric","path":"totalPrice / space"}
    for name in ("source_created_at","source_updated_at"):
        # No stable source timestamp contract was found; never infer from fetch time.
        fields[name] = {"value":None,"state":"not_observed","kind":"unknown","path":""}
    description = raw.get("description")
    if isinstance(description,str):
        description = re.sub(r"(?:\+98|0098|0)?9[0-9۰-۹٠-٩\s-]{9,16}","[شماره حذف شد]",description[:4000])
    else: description = None
    fields["description"] = {"value":description,"state":"present" if description else "missing_from_source" if "description" in raw else "not_observed",
                             "kind":"source_text" if description else "unknown","path":"description"}
    images = []
    for item in (raw.get("images") or [])[:10] if isinstance(raw.get("images"),list) else []:
        url = item.get("image") if isinstance(item,dict) else item
        if isinstance(url,str):
            if url.startswith("/") and not url.startswith("//"):
                images.append(url.split("?",1)[0].split("#",1)[0][:1000]); continue
            parts = urlsplit(url)
            if parts.scheme in {"https","http"} and parts.hostname and not parts.username:
                images.append(urlunsplit((parts.scheme,parts.netloc,parts.path,"",""))[:1000])
    fields["images"] = {"value":sorted(set(images)),"state":"present" if images else "missing_from_source" if "images" in raw else "not_observed",
                        "kind":"structured_api" if images else "unknown","path":"images[].image"}
    amenities = inputs.get("amenities")
    values = [label(v) for v in amenities[:30]] if isinstance(amenities,list) else [label(amenities)]
    fields["amenities"] = {"value":sorted({v for v in values if v}),"state":"present" if any(values) else "missing_from_source" if "amenities" in inputs else "not_observed",
                           "kind":"structured_api" if any(values) else "unknown","path":"inputs.amenities"}
    # Original exact content hash before minimization: no sensitive raw values are stored.
    allowed_original = {key:raw[key] for key in ("totalPrice","deposite_price","rent_price","space","pricePerMeter","city","area","propertyType","title","isRental","isPublished","isExpired","expired","currentStatus","publicationStatus","status","state","expiresAt","expirationDate","expiredAt","validUntil") if key in raw}
    allowed_original["inputs"] = {key:inputs[key] for key in ("floor","rooms","year","totalFloors","unitsPerFloor","parking","elevator","amenities","docType","direction","buildType") if key in inputs}
    return {"fields":fields,"fingerprint":digest({"fields":fields,"extractor":EXTRACTOR_VERSION}),
            "raw_reference_hash":digest(allowed_original),"minimized_raw":allowed_original,"extractor_version":EXTRACTOR_VERSION,
            "coverage":str(round(sum(f["state"]=="present" for f in fields.values())/len(fields),4))}
