"""Immutable, scope-bound snapshots. No classification, valuation or predictions."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import json
from uuid import uuid4

from sqlalchemy import func, select, update

from .models import Advertisement, Change, FieldOrigin, IdentityLink, Scope, Snapshot, TaskEvent, Unit, now
from .queue import QueueError, _release, owned, utc
from .source import EXTRACTOR_VERSION
from .store import encode

TYPED = ("asking_price","price_unit","price_per_sqm","area","floor","rooms","year","total_floors","units_per_floor","parking","elevator","city","neighborhood","availability")
NUMERIC = {"asking_price","price_per_sqm","area"}


def complete(store,job,observation,normalized=None):
    with store.session() as db:
        task=owned(db,job)
        result={"observation":observation["status"],"snapshot_id":None,"changed":False,"changes":[]}
        if observation["status"]=="observed":
            if normalized is None: raise QueueError("پاسخ تحلیل ناقص است")
            ad=db.scalar(select(Advertisement).where(Advertisement.scope_id==task.scope_id,Advertisement.code==task.code).with_for_update())
            observed=utc(datetime.fromisoformat(observation["observed_at"]))
            if observed>now(): raise QueueError("زمان مشاهده در آینده است")
            if ad is None:
                reserved=db.execute(update(Scope).where(Scope.id==task.scope_id,Scope.advertisement_count<store.limits.max_ads_per_scope).values(advertisement_count=Scope.advertisement_count+1))
                if reserved.rowcount!=1: raise QueueError("سقف تعداد آگهی‌های این محدوده پر است",507)
                unit=Unit(id=uuid4().hex,scope_id=task.scope_id,identity_state="provisional")
                db.add(unit); db.flush()
                ad=Advertisement(id=uuid4().hex,scope_id=task.scope_id,code=task.code,unit_id=unit.id,first_seen=observed,last_seen=observed)
                db.add(ad); db.flush()
            old=db.get(Snapshot,ad.current_snapshot_id) if ad.current_snapshot_id else None
            if old and observed<utc(old.observed_at):
                raise QueueError("مشاهده قدیمی نباید وضعیت جاری را بازنویسی کند",409)
            ad.last_seen=max(utc(ad.last_seen),observed)
            if old and old.fingerprint==normalized["fingerprint"]:
                result.update(snapshot_id=old.id,revision=old.revision)
            else:
                revision=old.revision+1 if old else 1
                if revision>store.limits.max_snapshots_per_ad:
                    raise QueueError("سقف تاریخچه آگهی پر است؛ آرشیو کنترل‌شده لازم است",507)
                reserved=db.execute(update(Scope).where(Scope.id==task.scope_id,Scope.snapshot_count<store.limits.max_snapshots_per_scope).values(snapshot_count=Scope.snapshot_count+1))
                if reserved.rowcount!=1: raise QueueError("سقف ذخیره تاریخچه محدوده پر است",507)
                fields=normalized["fields"]
                old_fields={f.field:{"value":json.loads(f.value_json),"state":f.state,"kind":f.kind,"path":f.path}
                            for f in db.scalars(select(FieldOrigin).where(FieldOrigin.snapshot_id==old.id)).all()} if old else {}
                values={name:fields[name]["value"] for name in TYPED}
                for name in NUMERIC:
                    values[name]=Decimal(values[name]) if values[name] is not None else None
                snapshot=Snapshot(id=uuid4().hex,advertisement_id=ad.id,revision=revision,
                    fingerprint=normalized["fingerprint"],observed_at=observed,ingested_at=now(),
                    source_created_at=None,source_updated_at=None,extractor_version=normalized["extractor_version"],
                    coverage=Decimal(normalized["coverage"]),
                    minimized_raw_json=encode({"payload":normalized["minimized_raw"],"original_reference_hash":normalized["raw_reference_hash"]}),**values)
                db.add(snapshot); db.flush()
                for name,field in fields.items():
                    db.add(FieldOrigin(snapshot_id=snapshot.id,field=name,kind=field["kind"],state=field["state"],
                        path=field["path"],value_json=encode(field["value"]),extractor_version=EXTRACTOR_VERSION))
                    previous=old_fields.get(name)
                    if previous!=field:
                        kind=("initial" if previous is None else "not_observed" if field["state"]=="not_observed" else
                              "source_value_missing" if field["state"]=="missing_from_source" else
                              "explicitly_unpublished" if name=="availability" and field["value"]=="unpublished" else "source_value_changed")
                        db.add(Change(snapshot_id=snapshot.id,field=name,change_type=kind,
                            before_json=encode(previous) if previous else None,after_json=encode(field)))
                        result["changes"].append({"field":name,"type":kind})
                ad.current_snapshot_id=snapshot.id
                result.update(snapshot_id=snapshot.id,revision=revision,changed=True)
                _possible_matches(db,ad,snapshot)
        elif observation["status"]!="not_observed":
            raise QueueError("وضعیت مشاهده نامعتبر است")
        task.result_json=encode(result); task.status="succeeded"; task.finished_at=now(); task.error_code=None
        task.duration_ms=max(0,int((now()-utc(task.started_at)).total_seconds()*1000))
        db.add(TaskEvent(task_id=task.id,attempt=task.attempts,code="succeeded",duration_ms=task.duration_ms))
        _release(db,task,terminal=True)
        return result


def _possible_matches(db,ad,snapshot):
    # Floor/area similarity is only a possible relation, NEVER a unit merge.
    if snapshot.area is None or snapshot.neighborhood is None or snapshot.floor is None: return
    candidates=db.execute(select(Advertisement,Snapshot).join(Snapshot,Advertisement.current_snapshot_id==Snapshot.id).where(
        Advertisement.scope_id==ad.scope_id,Advertisement.id!=ad.id,Snapshot.area==snapshot.area,
        Snapshot.neighborhood==snapshot.neighborhood,Snapshot.city==snapshot.city).order_by(Advertisement.id).limit(20)).all()
    for other,other_snapshot in candidates:
        if other_snapshot.floor is None: continue
        left,right=sorted((ad.id,other.id))
        relation="different_units" if snapshot.floor!=other_snapshot.floor else "possible_same_unit"
        if db.scalar(select(IdentityLink.id).where(IdentityLink.left_ad_id==left,IdentityLink.right_ad_id==right,IdentityLink.relationship==relation)): continue
        db.add(IdentityLink(left_ad_id=left,right_ad_id=right,relationship=relation,
            evidence_json=encode({"area":str(snapshot.area),"floors":[snapshot.floor,other_snapshot.floor],
                                  "snapshot_ids":[snapshot.id,other_snapshot.id],"building_identity":"unknown","automatic_merge":False})))


def snapshots(store,tenant_id,code,*,as_of=None,page=1,scope_fingerprint=None):
    if not 1<=page<=10000: raise QueueError("صفحه نامعتبر است")
    cutoff=utc(as_of) if as_of else now()
    with store.session() as db:
        query=select(Snapshot,Advertisement,Scope).join(Advertisement,Snapshot.advertisement_id==Advertisement.id).join(Scope,Advertisement.scope_id==Scope.id).where(
            Scope.tenant_id==tenant_id,Advertisement.code==code,Snapshot.observed_at<=cutoff,Snapshot.ingested_at<=cutoff)
        if scope_fingerprint: query=query.where(Scope.fingerprint==scope_fingerprint)
        rows=db.execute(query.order_by(Snapshot.observed_at.desc(),Snapshot.revision.desc()).offset((page-1)*20).limit(20)).all()
        result=[]
        for snap,ad,scope in rows:
            fields=db.scalars(select(FieldOrigin).where(FieldOrigin.snapshot_id==snap.id)).all()
            changes=db.scalars(select(Change).where(Change.snapshot_id==snap.id)).all()
            result.append({"id":snap.id,"code":ad.code,"unit_id":ad.unit_id,"source_id":scope.source_id,
                "source_version":scope.source_version,"scope_fingerprint":scope.fingerprint,"revision":snap.revision,
                "observed_at":utc(snap.observed_at).isoformat(),"ingested_at":utc(snap.ingested_at).isoformat(),
                "extractor_version":snap.extractor_version,"coverage":str(snap.coverage),
                "fields":{f.field:{"value":json.loads(f.value_json),"kind":f.kind,"state":f.state,"path":f.path,
                                  "verification":f.verification,"confidence":str(f.confidence) if f.confidence is not None else None} for f in fields},
                "changes":[{"field":c.field,"type":c.change_type} for c in changes]})
        return result
