"""Repository: persist the Fetch→Parse→Normalize→Deduplicate result safely.

All writes are idempotent and fenced by the worker lease (via queue.owned). The
post id is the dedup key; first_seen is preserved, last_seen advanced, price
changes recorded as observations, and important spec changes tracked. Missing
values stay NULL. No raw HTML is stored by default (metadata + hash only).
"""
from __future__ import annotations

from decimal import Decimal
import json
from uuid import uuid4

from sqlalchemy import func, select

from . import deduplicator, queue
from .models import DivarCrawlJob, DivarPost, DivarPostObservation, now
from .store import digest, encode


def _dec(value):
    return value if isinstance(value, Decimal) or value is None else value


def save_discovered_post(store, job, *, source_post_id, canonical_url,
                         parser_version, title_raw=None, price_text_raw=None,
                         thumbnail_url=None, fields=None, observed_at=None, card_only=False):
    """Create-or-update a post from a parsed card/detail. Idempotent by id.

    ``fields`` is the normalized map from detail_to_fields (optional on cards).
    Returns a summary including created flag and change classification.
    """
    fields = fields or {}
    seen = observed_at or now()
    price_amount = fields.get("price_amount")
    price_unit = fields.get("price_unit") or "unknown"
    with store.session() as db:
        task = queue.owned(db, job)  # fence stale workers; serialize the job budget
        row = db.get(DivarCrawlJob, task.job_id)
        limit = min(row.max_posts or store.limits.max_posts_per_job, store.limits.max_posts_per_job)
        already_observed = db.scalar(select(DivarPostObservation.id).where(
            DivarPostObservation.crawl_job_id == task.job_id,
            DivarPostObservation.source_post_id == source_post_id).limit(1))
        if already_observed is None:
            observed_count = db.scalar(select(func.count(func.distinct(DivarPostObservation.source_post_id))).where(
                DivarPostObservation.crawl_job_id == task.job_id))
            if observed_count >= limit:
                return {"created": False, "post_id": None, "limit_reached": True}
        post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == source_post_id))
        created = post is None
        previous = None
        if created:
            post = DivarPost(id=uuid4().hex,
                             source_post_id=source_post_id,
                             canonical_url=canonical_url,
                             parser_version=parser_version,
                             first_seen_at=seen, last_seen_at=seen)
            db.add(post)
            db.flush()
        else:
            previous = _snapshot(post)
            post.last_seen_at = seen
            if canonical_url:
                post.canonical_url = canonical_url

        previous_raw = post.raw_fields_json
        previous_detail_status = post.detail_status
        _apply_fields(post, fields, title_raw, price_text_raw)
        if card_only:
            # Card normalization is not a successful detail fetch. Preserve
            # detail evidence while retaining available card data in the
            # existing JSON field, without a schema change.
            raw = json.loads(previous_raw) if previous_raw else {}
            raw["card"] = _jsonable(fields)
            post.raw_fields_json = encode(raw)
            post.detail_status = previous_detail_status
            post.validation_status = fields.get("validation_status", post.validation_status)
        db.flush()

        detail_hash = digest(_stable_fields(fields)) if fields and not card_only else None
        db.add(DivarPostObservation(
            id=uuid4().hex, post_id=post.id,
            source_post_id=source_post_id, observed_at=seen,
            price_raw=price_text_raw,
            price_normalized=_dec(price_amount),
            detail_hash=detail_hash,
            availability_status="observed",
            crawl_job_id=job["job_id"],
        ))
        db.flush()
        current = _snapshot(post)
        change = deduplicator.classify_change(previous, current)
        return {
            "created": created,
            "post_id": post.id,
            "first_seen_at": queue.utc(post.first_seen_at).isoformat(),
            "last_seen_at": queue.utc(post.last_seen_at).isoformat(),
            "change": change,
        }


def record_card_observation(store, job, *, source_post_id, price_text_raw=None, price_normalized=None):
    return record_card_observations(store, job, observations=[dict(source_post_id=source_post_id,
        price_text_raw=price_text_raw, price_normalized=price_normalized)]).get(source_post_id)


def record_card_observations(store, job, *, observations):
    """One fenced transaction/query for unchanged cards in a DOM window."""
    observations = {item['source_post_id']: item for item in observations}
    if not observations:
        return {}
    seen = now()
    saved = {}
    with store.session() as db:
        queue.owned(db, job)
        posts = db.scalars(select(DivarPost).where(DivarPost.source_post_id.in_(observations))).all()
        for post in posts:
            item = observations[post.source_post_id]
            price = item.get('price_normalized')
            post.last_seen_at = seen
            db.add(DivarPostObservation(id=uuid4().hex, post_id=post.id, source_post_id=post.source_post_id,
                observed_at=seen, price_raw=item.get('price_text_raw'),
                price_normalized=Decimal(price) if price is not None else None,
                detail_hash=None, availability_status="observed", crawl_job_id=job['job_id']))
            saved[post.source_post_id] = dict(created=False, post_id=post.id,
                first_seen_at=queue.utc(post.first_seen_at).isoformat(), last_seen_at=queue.utc(seen).isoformat())
    return saved


def _apply_fields(post, fields, title_raw, price_text_raw):
    if title_raw is not None:
        post.title_raw = title_raw
    if price_text_raw is not None:
        post.price_text_raw = price_text_raw
    if fields.get("title_raw") is not None:
        post.title_raw = fields["title_raw"]
        post.title_normalized = " ".join(fields["title_raw"].split())
    if fields.get("area_sqm") is not None:
        post.area_sqm = fields["area_sqm"]
    if fields.get("build_year") is not None:
        post.build_year = fields["build_year"]
    if fields.get("rooms") is not None:
        post.rooms = fields["rooms"]
    if fields.get("floor") is not None:
        post.floor = fields["floor"]
    if fields.get("total_floors") is not None:
        post.total_floors = fields["total_floors"]
    if fields.get("price_amount") is not None:
        post.price_amount_normalized = fields["price_amount"]
    if fields.get("price_unit"):
        post.price_unit = fields["price_unit"]
    if fields.get("description_raw") is not None:
        post.description_text = fields["description_raw"]
    if fields.get("neighborhood") is not None:
        post.location_text_raw = fields["neighborhood"]
        post.location_candidate = fields["neighborhood"]
        post.location_confidence = "title_mention"
    amenities = fields.get("amenities") or {}
    if amenities.get("parking"):
        post.parking_status = amenities["parking"]
    if amenities.get("elevator"):
        post.elevator_status = amenities["elevator"]
    if amenities.get("storage"):
        post.storage_status = amenities["storage"]
    if amenities.get("balcony"):
        post.balcony_status = amenities["balcony"]
    post.detail_status = "available" if fields else post.detail_status
    post.raw_fields_json = encode(_jsonable(fields)) if fields else post.raw_fields_json


def _snapshot(post):
    return {name: getattr(post, name) for name in deduplicator.TRACKED_SPEC_FIELDS}


def _stable_fields(fields):
    return {k: (str(v) if v is not None else None) for k, v in fields.items()
            if k in deduplicator.TRACKED_SPEC_FIELDS}


def _jsonable(fields):
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in fields.items()}


def record_detail_unavailable(store, job, *, source_post_id, canonical_url,
                             parser_version):
    """Keep the card but mark detail_status=UNAVAILABLE (no fabrication)."""
    with store.session() as db:
        queue.owned(db, job)
        post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == source_post_id))
        if post is None:
            post = DivarPost(id=uuid4().hex, source_post_id=source_post_id,
                             canonical_url=canonical_url, parser_version=parser_version,
                             detail_status="unavailable")
            db.add(post)
        else:
            post.detail_status = "unavailable"
