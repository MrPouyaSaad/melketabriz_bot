"""Build filing report facts only from saved Gateway observations."""
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    code: str = Field(pattern=r"^[0-9]{3,32}$")
    disposition: Literal["verified", "conditional", "rejected"]
    reason: str = Field(min_length=10, max_length=1000)
    appraisal: float | None = Field(default=None, gt=0)
    appraisal_basis: str = Field(default="", max_length=1000)


class FilingSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(min_length=20, max_length=3000)
    options: list[Option] = Field(max_length=10)


def build_report(submission, events):
    searches = [event for event in events if event.get("tool") == "search_properties"]
    if not any(event.get("result", {}).get("source") for event in searches):
        raise ValueError("Search evidence is required, including for a zero-option report")
    listed = {str(item.get("code")) for event in searches
              for item in event["result"].get("candidates", [])}
    outputs = []
    seen = set()
    for option in submission.options:
        if option.code in seen or option.code not in listed:
            raise ValueError("Each option needs a distinct code from mission search evidence")
        seen.add(option.code)
        evidence = {}
        for event in events:
            result = event.get("result", {})
            if str((result.get("property") or {}).get("code")) == option.code:
                evidence[event["tool"]] = result
        detail = evidence.get("get_property", {})
        gallery = evidence.get("get_property_gallery", {})
        prop = detail.get("property", {})
        link = prop.get("full_link") or prop.get("link") or ""
        url = urlsplit(link)
        if ((url.scheme != "https" or url.hostname not in {"melketabriz.com", "www.melketabriz.com"})
                and not (link.startswith("/") and not url.netloc and not link.startswith("//"))):
            raise ValueError("A source listing link is required")
        if not (detail.get("source") and detail.get("observed_at") and gallery.get("source")
                and gallery.get("observed_at") and isinstance(gallery.get("gallery"), list)
                and prop.get("area") and prop.get("is_published") is True
                and all(type(prop.get(key)) in (int, float) and 0 < prop[key] < 10**16
                        for key in ("space", "price"))):
            raise ValueError("Published listing details and gallery observation are required")
        if option.disposition == "verified" and not gallery["gallery"]:
            raise ValueError("A verified option requires a nonempty gallery")
        if option.appraisal is not None and not option.appraisal_basis:
            raise ValueError("An appraisal requires an explicit basis")
        outputs.append({**option.model_dump(), "link": link, "area": prop["area"],
                        "space": prop["space"], "asking_price": prop["price"],
                        "asking_per_meter": round(prop["price"] / prop["space"], 2),
                        "specifications_evidence": detail, "gallery_evidence": gallery})
    return {"type": "bridge_filing_report", "summary": submission.summary, "options": outputs}
