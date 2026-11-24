"""Tenant-scoped radar service; no outreach, schedules or customer data access."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from .db import session_scope
from .feature_flags import feature_states
from .models import Tenant
from .golden_models import GoldenDecision, GoldenEvaluation, GoldenEvidence, GoldenFactor, GoldenProperty, GoldenRule
from .golden_scoring import Assessment, CLASSES, Rules, evaluate
from . import property_selection as selection

MAX_BATCH = 20


class RadarError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def tenant_for(db, bot_id, actor):
    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
    if actor.get("role") not in {"owner", "superadmin"} or not tenant or (
        actor["role"] != "superadmin" and tenant.owner_id != int(actor["owner_id"])
    ):
        raise RadarError("دسترسی به بات مجاز نیست", 403)
    if tenant.bot_type != "advisor" or not feature_states(db, tenant)["golden_property_scoring"]:
        raise RadarError("رادار فایل‌های طلایی برای این بات غیرفعال است", 403)
    return tenant


def rules_for(db, tenant_id):
    row = db.scalar(select(GoldenRule).where(GoldenRule.tenant_id == tenant_id).order_by(GoldenRule.version.desc()))
    return (row.version, Rules.model_validate_json(row.config_json)) if row else (0, Rules())


def get_rules(bot_id, actor):
    with session_scope() as db:
        tenant = tenant_for(db, bot_id, actor)
        version, rules = rules_for(db, tenant.id)
        history = db.scalars(select(GoldenRule).where(GoldenRule.tenant_id == tenant.id).order_by(GoldenRule.version.desc())).all()
        return {"version": version, "rules": rules.model_dump(), "history": [
            {"version": r.version, "rules": json.loads(r.config_json), "actor_id": r.actor_id,
             "reason": r.reason, "created_at": r.created_at.isoformat()} for r in history]}


def save_rules(bot_id, actor, expected_version, config, reason):
    if actor.get("role") != "superadmin":
        raise RadarError("تغییر قواعد فقط برای مدیر پلتفرم مجاز است", 403)
    rules = Rules.model_validate(config)
    reason = valid_reason(reason)
    try:
        with session_scope() as db:
            tenant = tenant_for(db, bot_id, actor)
            version, _ = rules_for(db, tenant.id)
            if type(expected_version) is not int or version != expected_version:
                raise RadarError("نسخه قواعد تغییر کرده است؛ دوباره بارگذاری کنید", 409)
            db.add(GoldenRule(tenant_id=tenant.id, version=version + 1, config_json=dumps(rules.model_dump()),
                              actor_id=int(actor["owner_id"]), reason=reason))
    except IntegrityError:
        raise RadarError("قواعد هم‌زمان تغییر کرده است", 409) from None
    return get_rules(bot_id, actor)


def valid_reason(reason):
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 3000:
        raise RadarError("دلیل یا اقدام پیشنهادی را بین ۳ تا ۳۰۰۰ نویسه وارد کنید")
    return reason.strip()


def _head(db, tenant_id, property_id):
    head = db.scalar(select(GoldenProperty).where(GoldenProperty.id == property_id, GoldenProperty.tenant_id == tenant_id))
    if head is None:
        raise RadarError("ارزیابی یافت نشد", 404)
    return head


def _current(db, head):
    row = db.scalar(select(GoldenEvaluation).where(GoldenEvaluation.property_id == head.id, GoldenEvaluation.version == head.version,
                                                  GoldenEvaluation.tenant_id == head.tenant_id))
    return json.loads(row.snapshot_json)


def _append(db, head, snapshot, actor, action, reason="", previous=None):
    now = datetime.now(timezone.utc).isoformat()
    snapshot.update(id=head.id, code=head.code, version=head.version, evaluated_at=now, evaluator_id=int(actor["owner_id"]))
    if action != "note":
        snapshot["factor_metadata"] = {key: {"evaluated_at": now, "evaluator_id": int(actor["owner_id"])}
                                       for key in snapshot["assessment"]["factors"]}
    evaluation_id = uuid4().hex
    db.add(GoldenEvaluation(id=evaluation_id, property_id=head.id, tenant_id=head.tenant_id, version=head.version,
                            rule_version=snapshot["rule_version"], snapshot_json=dumps(snapshot), actor_id=int(actor["owner_id"])))
    db.flush()
    for key, factor in snapshot["assessment"]["factors"].items():
        meta = snapshot["factor_metadata"][key]
        db.add(GoldenFactor(evaluation_id=evaluation_id, key=key, status=factor["status"], verification=factor["verification"],
                            explanation=factor["explanation"], actor_id=meta["evaluator_id"],
                            evaluated_at=datetime.fromisoformat(meta["evaluated_at"])))
        evidence = factor["evidence"]
        db.add(GoldenEvidence(evaluation_id=evaluation_id, factor_key=key, source=evidence["source"],
                              reference=evidence["reference"], observed_at=evidence["observed_at"] or "", notes=evidence["notes"]))
    db.add(GoldenDecision(evaluation_id=evaluation_id, actor_id=int(actor["owner_id"]), action=action,
                          previous_class=previous, classification=snapshot.get("human_classification"), reason=reason))
    return snapshot


def analyze(bot_id, actor, codes):
    if isinstance(codes, str):
        codes = selection.link_cache._normalized_codes(codes)
    elif isinstance(codes, list) and all(isinstance(code, str) for code in codes):
        codes = selection.link_cache._normalized_codes(codes)
    else:
        raise RadarError("کد آگهی را به صورت متن یا فهرست متن وارد کنید")
    if not 1 <= len(codes) <= MAX_BATCH:
        raise RadarError(f"در هر درخواست ۱ تا {MAX_BATCH} کد مجاز است")
    with session_scope() as db:
        tenant_for(db, bot_id, actor)
    result = selection.select_codes(bot_id, codes, page_size=MAX_BATCH, include_details=True)
    items = []
    # One atomic batch; no client-supplied property data is persisted.
    try:
        with session_scope() as db:
            tenant = tenant_for(db, bot_id, actor)
            version, rules = rules_for(db, tenant.id)
            for prop in result.properties:
                head = db.scalar(select(GoldenProperty).where(GoldenProperty.tenant_id == tenant.id, GoldenProperty.code == prop.code))
                if head:
                    items.append(_current(db, head))
                    continue
                head = GoldenProperty(id=uuid4().hex, tenant_id=tenant.id, code=prop.code, version=1)
                db.add(head)
                db.flush()
                assessment = Assessment()
                snapshot = {"property": asdict(prop), "property_source": result.source,
                            "property_fetched_at": datetime.now(timezone.utc).isoformat(),
                            "assessment": assessment.model_dump(mode="json"), "result": evaluate(assessment, rules),
                            "rule_version": version, "rules": rules.model_dump(), "state": "draft", "human_classification": None}
                items.append(_append(db, head, snapshot, actor, "analyze"))
    except IntegrityError:
        raise RadarError("تحلیل هم‌زمان انجام شد؛ فهرست را تازه کنید", 409) from None
    return {"items": items, "missing_codes": list(result.missing_codes), "invalid_codes": list(result.invalid_codes),
            "errors": [asdict(error) for error in result.errors], "freshness": result.freshness}


def detail(bot_id, actor, property_id):
    with session_scope() as db:
        tenant = tenant_for(db, bot_id, actor)
        head = _head(db, tenant.id, property_id)
        current = _current(db, head)
        revisions = db.scalars(select(GoldenEvaluation).where(GoldenEvaluation.property_id == head.id,
                              GoldenEvaluation.tenant_id == tenant.id).order_by(GoldenEvaluation.version.desc())).all()
        ids = [row.id for row in revisions]
        decisions = db.scalars(select(GoldenDecision).where(GoldenDecision.evaluation_id.in_(ids)).order_by(GoldenDecision.id.desc())).all()
        current["history"] = [{"version": row.version, "snapshot": json.loads(row.snapshot_json),
                               "created_at": row.created_at.isoformat(), "actor_id": row.actor_id} for row in revisions]
        current["decisions"] = [{"action": row.action, "reason": row.reason, "actor_id": row.actor_id,
                                 "previous_class": row.previous_class, "classification": row.classification,
                                 "created_at": row.created_at.isoformat()} for row in decisions]
        return current


def listing(bot_id, actor, *, page=1, classification="", q=""):
    if not 1 <= page <= 10000 or classification and classification not in CLASSES or len(q) > 100:
        raise RadarError("فیلتر نامعتبر است")
    with session_scope() as db:
        tenant = tenant_for(db, bot_id, actor)
        query = select(GoldenEvaluation).join(GoldenProperty, GoldenEvaluation.property_id == GoldenProperty.id).where(
            GoldenProperty.tenant_id == tenant.id, GoldenEvaluation.tenant_id == tenant.id,
            GoldenEvaluation.version == GoldenProperty.version)
        # JSON extraction is supported by both SQLite and PostgreSQL; keep storage additive.
        from sqlalchemy import JSON, cast
        snap = cast(GoldenEvaluation.snapshot_json, JSON) if db.bind.dialect.name != "sqlite" else func.json(GoldenEvaluation.snapshot_json, type_=JSON)
        effective = func.coalesce(snap["human_classification"].as_string(), snap["result"]["proposed_classification"].as_string())
        all_classes = db.execute(select(effective, func.count()).select_from(GoldenEvaluation).join(
            GoldenProperty, GoldenEvaluation.property_id == GoldenProperty.id).where(
            GoldenProperty.tenant_id == tenant.id, GoldenEvaluation.tenant_id == tenant.id,
            GoldenEvaluation.version == GoldenProperty.version).group_by(effective)).all()
        metrics = {key: count for key, count in all_classes}
        if classification:
            query = query.where(effective == classification)
        if q:
            query = query.where(GoldenProperty.code.contains(q, autoescape=True))
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = db.scalars(query.order_by(GoldenEvaluation.created_at.desc(), GoldenEvaluation.id).offset((page - 1) * 20).limit(20)).all()
        return {"items": [json.loads(row.snapshot_json) for row in rows], "page": page, "total": total,
                "metrics": {"reviewed": sum(metrics.values()), "candidate": metrics.get("golden_candidate", 0),
                            "confirmed": metrics.get("confirmed_golden", 0), "needs_review": metrics.get("needs_information", 0),
                            "blocked": metrics.get("blocked", 0)}}


def revise(bot_id, actor, property_id, expected_version, *, action, assessment=None, classification=None, reason=""):
    if action not in {"draft", "confirm", "override", "note"}:
        raise RadarError("عملیات نامعتبر است")
    if type(expected_version) is not int or expected_version < 1:
        raise RadarError("نسخه ارزیابی الزامی است")
    if action in {"confirm", "override", "note"}:
        reason = valid_reason(reason)
    try:
        with session_scope() as db:
            tenant = tenant_for(db, bot_id, actor)
            head = _head(db, tenant.id, property_id)
            if head.version != expected_version:
                raise RadarError("ارزیابی هم‌زمان تغییر کرده؛ دوباره بارگذاری کنید", 409)
            snapshot = _current(db, head)
            previous = snapshot.get("human_classification")
            if action != "note":
                parsed = Assessment.model_validate(assessment if assessment is not None else snapshot["assessment"])
                version, rules = rules_for(db, tenant.id)
                result = evaluate(parsed, rules)
                final = None
                if action in {"confirm", "override"}:
                    final = classification or result["proposed_classification"]
                    if final not in CLASSES:
                        raise RadarError("طبقه‌بندی نامعتبر است")
                    if final == "confirmed_golden" and not result["golden_eligible"]:
                        raise RadarError("طلایی نهایی نیازمند امتیاز کافی و تأیید هر هفت معیار و تمام دروازه‌ها است")
                    if result["readiness"]["blockers"] and final != "blocked":
                        raise RadarError("مانع معامله با تغییر دستی طبقه‌بندی قابل دور زدن نیست")
                    if final not in {result["proposed_classification"], "confirmed_golden"} and action != "override":
                        raise RadarError("اصلاح طبقه‌بندی باید با عملیات اصلاح و دلیل ثبت شود")
                snapshot.update(assessment=parsed.model_dump(mode="json"), result=result, rules=rules.model_dump(), rule_version=version,
                                human_classification=final, state="draft" if action == "draft" else "confirmed")
            updated = db.execute(update(GoldenProperty).where(GoldenProperty.id == head.id, GoldenProperty.tenant_id == tenant.id,
                                        GoldenProperty.version == expected_version).values(version=expected_version + 1).execution_options(synchronize_session=False))
            if updated.rowcount != 1:
                raise RadarError("تعارض ویرایش هم‌زمان؛ دوباره بارگذاری کنید", 409)
            head.version = expected_version + 1
            return _append(db, head, snapshot, actor, action, reason, previous)
    except IntegrityError:
        raise RadarError("تعارض ویرایش هم‌زمان؛ دوباره بارگذاری کنید", 409) from None
