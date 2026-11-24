"""Pure, reproducible expert rules. Scores are not sale probabilities."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CHOICES = {
    "legal": {"verified": "تأییدشده", "blocked": "دارای مانع", "unknown": "نامشخص"},
    "seller": {"serious": "جدی", "negotiate": "نیازمند مذاکره", "unknown": "نامشخص"},
    "commission": {"acceptable": "قابل قبول", "agreement": "نیازمند توافق", "unknown": "نامشخص"},
    "price": {"below": "زیر قیمت کارشناسی", "fair": "قیمت کارشناسی", "above": "نسبتاً بالاتر از قیمت کارشناسی", "far_above": "بسیار بالاتر از قیمت کارشناسی", "unknown": "اطلاعات ناکافی"},
    "demand": {"high": "تقاضای بالا", "medium": "تقاضای متوسط", "low": "تقاضای ضعیف", "unknown": "شواهد ناکافی"},
    "advantage": {"outstanding": "مزیت برجسته", "suitable": "مزیت مناسب", "limited": "مزیت محدود", "none": "فاقد مزیت مشخص", "unknown": "اطلاعات ناکافی"},
    "visit": {"possible": "امکان‌پذیر", "limited": "محدود", "impossible": "ناممکن", "unknown": "نامشخص"},
}
LABELS = dict(zip(CHOICES, ("وضعیت حقوقی", "جدیت فروشنده", "شرایط کمیسیون", "قیمت و رقابت‌پذیری", "تناسب با عرضه و تقاضای بازار", "مشتری‌پسندی و مزیت رقابتی", "امکان بازدید")))
CLASSES = {"confirmed_golden": "طلایی تأییدشده", "golden_candidate": "نامزد طلایی", "silver": "نقره‌ای", "bronze": "برنزی", "needs_information": "نیازمند تکمیل اطلاعات", "blocked": "دارای مانع معامله"}
VERIFICATIONS = {"unknown": "نامشخص", "reported": "اظهارشده؛ تأیید نشده", "verified": "تأیید انسانی", "rejected": "ردشده"}
SOURCES = {"unknown": "نامشخص", "advertisement": "متن آگهی", "owner_contact": "گفت‌وگو با مالک", "document_review": "بررسی مدارک", "official_check": "استعلام رسمی", "expert": "نظر کارشناس", "asking_benchmark": "مقایسه قیمت پیشنهادی آگهی‌ها", "market_records": "سوابق بازار", "inspection": "بازدید", "other": "سایر شواهد"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Evidence(StrictModel):
    source: Literal["unknown", "advertisement", "owner_contact", "document_review", "official_check", "expert", "asking_benchmark", "market_records", "inspection", "other"] = "unknown"
    reference: str = Field(default="", max_length=2000)
    observed_at: date | None = None
    notes: str = Field(default="", max_length=3000)


class Factor(StrictModel):
    status: str = "unknown"
    verification: Literal["unknown", "reported", "verified", "rejected"] = "unknown"
    explanation: str = Field(default="", max_length=3000)
    evidence: Evidence = Field(default_factory=Evidence)


class Comparable(StrictModel):
    code: str = Field(min_length=1, max_length=32, pattern=r"^[0-9]+$")
    asking_price: Decimal = Field(gt=0, max_digits=20, decimal_places=2)
    source: str = Field(min_length=1, max_length=500)
    date: date


class PriceEvidence(StrictModel):
    # Client cannot replace the property's adapter-sourced asking price.
    expert_estimate: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=2)
    estimate_source: str = Field(default="", max_length=1000)
    estimate_date: date | None = None
    comparables: list[Comparable] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=3000)

    @model_validator(mode="after")
    def valid_estimate(self):
        if self.expert_estimate is not None and (not self.estimate_source or not self.estimate_date):
            raise ValueError("قیمت کارشناسی به منبع و تاریخ نیاز دارد")
        return self


class Assessment(StrictModel):
    factors: dict[str, Factor] = Field(default_factory=lambda: {key: Factor() for key in CHOICES})
    price_evidence: PriceEvidence = Field(default_factory=PriceEvidence)

    @model_validator(mode="after")
    def valid_factors(self):
        if set(self.factors) != set(CHOICES):
            raise ValueError("هر هفت معیار باید ثبت شوند")
        today = datetime.now(timezone.utc).date()
        for key, factor in self.factors.items():
            if factor.status not in CHOICES[key]:
                raise ValueError(f"وضعیت نامعتبر: {key}")
            evidence = factor.evidence
            if evidence.observed_at and evidence.observed_at > today:
                raise ValueError("تاریخ مدرک نمی‌تواند در آینده باشد")
            if factor.status == "unknown":
                if factor.verification != "unknown":
                    raise ValueError("اطلاعات نامشخص قابل تأیید نیست")
                continue
            if factor.verification == "unknown" or evidence.source == "unknown" or not evidence.reference or not evidence.observed_at or not factor.explanation:
                raise ValueError("وضعیت مشخص به مدرک، تاریخ، شرح و حالت راستی‌آزمایی نیاز دارد")
            if key == "legal" and factor.status == "verified" and (factor.verification != "verified" or evidence.source not in {"document_review", "official_check"}):
                raise ValueError("تأیید حقوقی فقط با بررسی انسانی مدارک یا استعلام رسمی مجاز است")
            if key == "price" and self.price_evidence.expert_estimate is None:
                raise ValueError("این گزینهٔ قیمت نیازمند برآورد کارشناسی مستند است؛ مقایسه قیمت آگهی کافی نیست")
        if self.price_evidence.estimate_date and self.price_evidence.estimate_date > today:
            raise ValueError("تاریخ برآورد نمی‌تواند در آینده باشد")
        if any(item.date > today for item in self.price_evidence.comparables):
            raise ValueError("تاریخ آگهی مشابه نمی‌تواند در آینده باشد")
        return self


class Rules(StrictModel):
    weights: dict[str, int] = Field(default_factory=lambda: {"price": 45, "demand": 30, "advantage": 25})
    points: dict[str, dict[str, int]] = Field(default_factory=lambda: {
        "price": {"below": 100, "fair": 80, "above": 40, "far_above": 0},
        "demand": {"high": 100, "medium": 70, "low": 20},
        "advantage": {"outstanding": 100, "suitable": 80, "limited": 40, "none": 0}})
    golden_threshold: int = 80
    silver_threshold: int = 60

    @model_validator(mode="after")
    def valid_rules(self):
        if set(self.weights) != {"price", "demand", "advantage"} or sum(self.weights.values()) != 100 or any(not 1 <= x <= 100 for x in self.weights.values()):
            raise ValueError("وزن‌های مثبت سه بُعد باید مجموعاً ۱۰۰ باشند")
        if set(self.points) != set(self.weights) or not 0 <= self.silver_threshold < self.golden_threshold <= 100:
            raise ValueError("آستانه‌ها یا ابعاد نامعتبر است")
        for key, values in self.points.items():
            if set(values) != set(CHOICES[key]) - {"unknown"} or any(not 0 <= x <= 100 for x in values.values()):
                raise ValueError("قواعد امتیاز نامعتبر است")
        return self


def evaluate(assessment: Assessment, rules: Rules) -> dict:
    factors = assessment.factors
    breakdown, missing = [], []
    total = Decimal(0)
    # Canonical order must survive JSON key sorting and every rules revision.
    for key in ("price", "demand", "advantage"):
        weight = rules.weights[key]
        factor = factors[key]
        points = rules.points[key].get(factor.status) if factor.verification in {"reported", "verified"} else None
        contribution = Decimal(points) * Decimal(weight) / 100 if points is not None else None
        if contribution is None:
            missing.append(key)
        else:
            total += contribution
        breakdown.append({"key": key, "status": factor.status, "points": points, "weight": weight,
                          "contribution": str(contribution) if contribution is not None else None,
                          "verification": factor.verification, "explanation": factor.explanation,
                          "source": factor.evidence.model_dump(mode="json")})
    score = str(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if not missing else None
    blockers = [key for key, status in (("legal", "blocked"), ("visit", "impossible")) if factors[key].status == status]
    ready_states = {"legal": "verified", "seller": "serious", "commission": "acceptable", "visit": "possible"}
    gates = {key: {"status": factors[key].status, "verification": factors[key].verification,
                   "ready": factors[key].status == value and factors[key].verification == "verified"}
             for key, value in ready_states.items()}
    ready = all(value["ready"] for value in gates.values())
    unverified = [key for key in CHOICES if factors[key].verification != "verified" or factors[key].status == "unknown"]
    if blockers:
        proposed = "blocked"
    elif score is None:
        proposed = "needs_information"
    elif total >= rules.golden_threshold:
        proposed = "golden_candidate"
    elif total >= rules.silver_threshold:
        proposed = "silver"
    else:
        proposed = "bronze"
    return {"economic_score": score, "breakdown": breakdown, "missing_dimensions": missing,
            "readiness": {"ready": ready, "gates": gates, "blockers": blockers},
            "unverified_factors": unverified, "proposed_classification": proposed,
            "golden_eligible": proposed == "golden_candidate" and ready and not unverified,
            "formula": "sum(points × weight / 100); missing evidence = no total; no renormalization",
            "notice": "قواعد اولیهٔ کارشناسی؛ نه احتمال فروش یا قیمت معاملهٔ تأییدشده"}
