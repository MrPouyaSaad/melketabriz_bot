"""Temporal dataset/feedback guardrails only. No training or model activation."""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import func, select

from .models import Advertisement, Dataset, DatasetMember, Feedback, ModelVersion, Outcome, Prediction, Scope, Snapshot, now
from .queue import QueueError, utc
from .store import digest


def require_scope(db,tenant_id,scope_id):
    scope=db.get(Scope,scope_id)
    if scope is None or scope.tenant_id!=tenant_id: raise QueueError("دسترسی به محدوده منبع مجاز نیست",403)
    return scope


def freeze_dataset(store,tenant_id,scope_id,version,feature_schema,period_start,period_end,knowledge_cutoff):
    start,end,cutoff=map(utc,(period_start,period_end,knowledge_cutoff))
    if not start<=end<=cutoff<=now(): raise QueueError("بازه زمانی داده نامعتبر است")
    with store.session() as db:
        require_scope(db,tenant_id,scope_id)
        ranked=select(Snapshot.id,Snapshot.observed_at,func.row_number().over(partition_by=Snapshot.advertisement_id,
            order_by=(Snapshot.observed_at.desc(),Snapshot.revision.desc())).label("rank")).join(Advertisement).where(
            Advertisement.scope_id==scope_id,Snapshot.observed_at<=end,Snapshot.observed_at>=start,Snapshot.ingested_at<=cutoff).subquery()
        ids=db.scalars(select(ranked.c.id).where(ranked.c.rank==1).order_by(ranked.c.id).limit(1001)).all()
        if len(ids)>1000: raise QueueError("این برش بیش از ۱۰۰۰ رکورد است؛ بازه را محدود کنید",413)
        row=Dataset(id=uuid4().hex,scope_id=scope_id,version=version,feature_schema=feature_schema,
            period_start=start,period_end=end,knowledge_cutoff=cutoff,manifest_hash=digest(ids))
        db.add(row); db.flush()
        db.add_all([DatasetMember(dataset_id=row.id,snapshot_id=identifier) for identifier in ids])
        return {"id":row.id,"count":len(ids),"manifest_hash":row.manifest_hash}


def link_feedback(store,tenant_id,prediction_id,outcome_id,provenance):
    if not isinstance(provenance,str) or not provenance.strip(): raise QueueError("منبع بازخورد الزامی است")
    with store.session() as db:
        prediction=db.get(Prediction,prediction_id); outcome=db.get(Outcome,outcome_id)
        if prediction is None or outcome is None: raise QueueError("رکورد یافت نشد",404)
        model=db.get(ModelVersion,prediction.model_id); snapshot=db.get(Snapshot,prediction.snapshot_id)
        ad=db.get(Advertisement,snapshot.advertisement_id); outcome_ad=db.get(Advertisement,outcome.advertisement_id)
        require_scope(db,tenant_id,model.scope_id)
        if ad.scope_id!=model.scope_id or outcome_ad.id!=ad.id:
            raise QueueError("پیش‌بینی و نتیجه باید به همان آگهی و محدوده تعلق داشته باشند",403)
        if outcome.verification!="verified" or outcome.verified_by is None or outcome.origin_kind not in {"verified_external","human_evidence"} or not outcome.source_reference.strip():
            raise QueueError("پیش‌بینی مدل یا نتیجه تأییدنشده برچسب آموزشی نیست")
        if utc(snapshot.ingested_at)>utc(prediction.predicted_at) or utc(outcome.recorded_at)<utc(prediction.predicted_at) or utc(outcome.occurred_at)<utc(prediction.predicted_at):
            raise QueueError("ترتیب زمانی پیش‌بینی و نتیجه نامعتبر است")
        db.add(Feedback(prediction_id=prediction.id,outcome_id=outcome.id,provenance=provenance[:3000]))


def verified_training_outcomes(store,tenant_id,scope_id,cutoff,limit=100):
    if not 1<=limit<=1000: raise QueueError("محدوده نامعتبر است")
    with store.session() as db:
        require_scope(db,tenant_id,scope_id)
        rows=db.scalars(select(Outcome).join(Advertisement).where(Advertisement.scope_id==scope_id,
            Outcome.verification=="verified",Outcome.verified_by.is_not(None),Outcome.source_reference!="",
            Outcome.origin_kind.in_(["verified_external","human_evidence"]),Outcome.recorded_at<=cutoff,
            Outcome.occurred_at<=cutoff).order_by(Outcome.recorded_at,Outcome.id).limit(limit)).all()
        return [{"id":r.id,"kind":r.kind,"amount":str(r.amount) if r.amount is not None else None} for r in rows]
