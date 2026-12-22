"""A single versioned tour aggregate. Array order is the playback/capture order."""
import json
import re
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from .ai_chat_crm_auth import AuthError

IMAGE = r"^[a-f0-9]{64}\.(jpg|png|webp)$"
VIDEO = r"^[a-f0-9]{64}\.(mp4|webm)$"
ImageKey = Annotated[str, Field(pattern=IMAGE)]
VideoKey = Annotated[str, Field(pattern=VIDEO)]
Millis = Annotated[int, Field(strict=True, ge=0, le=86400000)]
Name = Annotated[str, Field(min_length=1, max_length=180)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class CreateTour(Input):
    request_id: UUID
    tour_type: Literal["VIDEO_TOUR", "PANORAMA_360"]
    title: Name | None = None


class Station(Input):
    id: UUID
    name: Name
    cover_key: ImageKey | None = None
    raw_frames: list[ImageKey] = Field(default_factory=list, max_length=120)
    panorama_key: ImageKey | None = None
    video_key: VideoKey | None = None
    duration_ms: Millis | None = None
    trim_start_ms: Millis = 0
    trim_end_ms: Millis | None = None

    @model_validator(mode="after")
    def validate_capture(self):
        if self.video_key:
            if self.raw_frames or self.panorama_key or not self.duration_ms:
                raise ValueError("invalid video capture")
            end = self.trim_end_ms if self.trim_end_ms is not None else self.duration_ms
            if not self.trim_start_ms < end <= self.duration_ms:
                raise ValueError("invalid trim range")
        elif self.duration_ms is not None or self.trim_start_ms or self.trim_end_ms is not None:
            raise ValueError("timing requires video")
        return self

    def keys(self):
        return [k for k in (self.cover_key, self.video_key, self.panorama_key, *self.raw_frames) if k]

    @property
    def status(self):
        if self.video_key or self.panorama_key:
            return "READY"
        return "PENDING" if self.raw_frames else "DRAFT"


class Transition(Input):
    source: UUID
    target: UUID
    yaw: float = Field(ge=-180, le=180)
    pitch: float = Field(ge=-90, le=90)


class Revision(Input):
    revision: int = Field(strict=True, ge=1)


class Draft(Revision):
    title: Name | None = None
    cover_key: ImageKey | None = None
    stations: list[Station] = Field(default_factory=list, max_length=100)
    links: list[Transition] = Field(default_factory=list, max_length=1000)


class Reorder(Revision):
    station_ids: list[UUID] = Field(max_length=100)


class Confirm(Revision):
    confirmed: bool = Field(strict=True)

    @model_validator(mode="after")
    def require_confirmation(self):
        if not self.confirmed:
            raise ValueError("confirmation required")
        return self


_SCOPE = "organization_id=:org AND owner_subject=:owner"
_TABLE = "ai_chat_crm_tours"


class Tours:
    def __init__(self, engine, org, owner, root, clock):
        self.engine = engine
        self.scope = {"org": org, "owner": owner}
        self.root = Path(root)
        self.clock = clock

    def create(self, data):
        params = dict(self.scope, id=str(uuid4()), request=str(data.request_id),
                      kind=data.tour_type, title=data.title, now=int(self.clock()),
                      manifest=json.dumps({"stations": [], "links": []}))
        with self.engine.begin() as db:
            db.execute(text(f"""INSERT INTO {_TABLE}
                (id,organization_id,owner_subject,request_id,tour_type,title,manifest,
                 processing_status,publication_status,created_at,updated_at)
                VALUES (:id,:org,:owner,:request,:kind,:title,:manifest,'DRAFT','PRIVATE',:now,:now)
                ON CONFLICT (organization_id,owner_subject,request_id) DO NOTHING"""), params)
            row = db.execute(text(f"SELECT id,tour_type FROM {_TABLE} WHERE {_SCOPE} AND request_id=:request"),
                             params).mappings().one()
            if row["tour_type"] != data.tour_type:
                raise AuthError(409, "request id already used")
            return self.get(row["id"], db)

    def list(self, limit, offset):
        with self.engine.connect() as db:
            rows = db.execute(text(f"""SELECT id,title,tour_type,revision,cover_key,processing_status,
                publication_status,listing_source,listing_id,created_at,updated_at,confirmed_at
                FROM {_TABLE} WHERE {_SCOPE} ORDER BY updated_at DESC,id LIMIT :limit OFFSET :offset"""),
                dict(self.scope, limit=limit, offset=offset)).mappings()
            return {"items": [dict(row, attached=row["listing_id"] is not None) for row in rows]}

    def get(self, tour_id, db=None):
        if db is None:
            with self.engine.connect() as conn:
                return self.get(tour_id, conn)
        row = db.execute(text(f"SELECT * FROM {_TABLE} WHERE {_SCOPE} AND id=:id"),
                         dict(self.scope, id=str(tour_id))).mappings().first()
        if not row:
            raise AuthError(404, "tour not found")
        result = dict(row)
        result.update(json.loads(result.pop("manifest")))
        result["attached"] = result["listing_id"] is not None
        return result

    def path(self, tour_id, key):
        if not (re.fullmatch(IMAGE, key) or re.fullmatch(VIDEO, key)):
            raise AuthError(404, "invalid media key")
        folder = self.root / str(UUID(str(tour_id)))
        path = folder / key
        if folder.is_symlink() or path.is_symlink():
            raise AuthError(404, "media unavailable")
        return path

    def media(self, tour_id, key=None):
        tour = self.get(tour_id)
        if tour["publication_status"] == "DISABLED":
            raise AuthError(404, "tour disabled")
        key = key if key is not None else tour["cover_key"]
        if not key:
            raise AuthError(404, "no cover")
        path = self.path(tour_id, key)
        if not path.is_file():
            raise AuthError(404, "media unavailable")
        return path

    def _manifest(self, tour, draft):
        captures = draft.stations if "stations" in draft.model_fields_set else [
            Station.model_validate({k: v for k, v in raw.items() if k != "status"}) for raw in tour["stations"]
        ]
        links = draft.links if "links" in draft.model_fields_set else [
            Transition.model_validate(raw) for raw in tour["links"]
        ]
        ids = {station.id for station in captures}
        if len(ids) != len(captures):
            raise AuthError(422, "duplicate station")
        edges = set()
        for edge in links:
            pair = (edge.source, edge.target)
            if edge.source == edge.target or not set(pair) <= ids or pair in edges:
                raise AuthError(422, "invalid station link")
            edges.add(pair)
        video = tour["tour_type"] == "VIDEO_TOUR"
        if video and edges:
            raise AuthError(422, "hotspots require panorama")
        stations = []
        keys = {draft.cover_key} if draft.cover_key else set()
        for station in captures:
            if (video and (station.panorama_key or station.raw_frames)) or (not video and station.video_key):
                raise AuthError(422, "wrong capture type")
            keys.update(station.keys())
            stations.append(dict(station.model_dump(mode="json"), status=station.status))
        if any(not self.path(tour["id"], key).is_file() for key in keys):
            raise AuthError(422, "media does not belong to tour")
        return stations, [link.model_dump(mode="json") for link in links]

    def change(self, tour_id, action, data):
        with self.engine.begin() as db:
            tour = self.get(tour_id, db)
            now = int(self.clock())
            if tour["publication_status"] == "DISABLED":
                if action == "disable":
                    return tour
                raise AuthError(409, "tour disabled")
            if action == "disable":
                tour["publication_status"] = "DISABLED"
            elif action == "confirm":
                if tour["confirmed_at"] is not None:
                    return tour
                if tour["processing_status"] != "READY":
                    raise AuthError(409, "preview not ready")
                if tour["cover_key"]:
                    self.media_check(tour_id, tour["cover_key"])
                for station in tour["stations"]:
                    self.media_check(tour_id, station["video_key"] or station["panorama_key"])
                    if station["cover_key"]:
                        self.media_check(tour_id, station["cover_key"])
                    for key in station["raw_frames"]:
                        self.media_check(tour_id, key)
                tour["confirmed_at"] = now
            else:
                if tour["publication_status"] != "PRIVATE":
                    raise AuthError(409, "unpublish before editing")
                before = (tour["title"], tour["cover_key"], tour["stations"], tour["links"])
                if action == "order":
                    index = {s["id"]: s for s in tour["stations"]}
                    order = list(map(str, data.station_ids))
                    if len(order) != len(index) or set(order) != set(index):
                        raise AuthError(422, "expected a permutation")
                    tour["stations"] = [index[key] for key in order]
                elif action == "draft":
                    if "title" in data.model_fields_set:
                        tour["title"] = data.title
                    if "cover_key" in data.model_fields_set:
                        tour["cover_key"] = data.cover_key
                    if "stations" in data.model_fields_set or "links" in data.model_fields_set:
                        tour["stations"], tour["links"] = self._manifest(tour, data)
                    if tour["cover_key"]:
                        self.media_check(tour_id, tour["cover_key"])
                else:
                    raise ValueError(action)
                if before == (tour["title"], tour["cover_key"], tour["stations"], tour["links"]):
                    return tour
                tour["confirmed_at"] = None
                statuses = {s["status"] for s in tour["stations"]}
                tour["processing_status"] = ("READY" if statuses == {"READY"} else
                                             "PENDING" if "PENDING" in statuses else "DRAFT")
            if data.revision != tour["revision"]:
                raise AuthError(409, "stale tour revision")
            params = {**tour, **self.scope, "expected": data.revision, "now": now,
                      "manifest": json.dumps({k: tour[k] for k in ("stations", "links")}, ensure_ascii=False)}
            updated = db.execute(text(f"""UPDATE {_TABLE} SET title=:title, cover_key=:cover_key,
                manifest=:manifest, processing_status=:processing_status, publication_status=:publication_status,
                confirmed_at=:confirmed_at, updated_at=:now, revision=revision+1
                WHERE {_SCOPE} AND id=:id AND revision=:expected"""), params)
            if not updated.rowcount:
                raise AuthError(409, "stale tour revision")
            return self.get(tour_id, db)

    def media_check(self, tour_id, key):
        if not key or not self.path(tour_id, key).is_file():
            raise AuthError(422, "missing media")
