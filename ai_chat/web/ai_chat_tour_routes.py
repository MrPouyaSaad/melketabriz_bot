"""Advisor-only Tour Studio endpoints, mounted by the existing CRM app."""
import hashlib
import os
import tempfile
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Query, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError

from ai_chat.core.ai_chat_crm_auth import AuthError, ROLE_MANAGER, ROLE_SUPER_ADMIN
from ai_chat.core.ai_chat_crm_authorization import require_permission
from ai_chat.core.ai_chat_crm_tours import Confirm, CreateTour, Draft, Reorder, Revision, Tours

PRIVATE_ROOT = Path(__file__).resolve().parents[2] / "apps/web/private_media/tours"
FORMATS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
           "video/mp4": "mp4", "video/webm": "webm"}


def store_media(tours, tour_id, file):
    tour = tours.get(tour_id)
    if tour["publication_status"] != "PRIVATE":
        raise AuthError(409, "tour is not editable")
    ext = FORMATS.get(file.content_type)
    if not ext:
        raise AuthError(415, "unsupported media")
    video = ext in ("mp4", "webm")
    if video and tour["tour_type"] != "VIDEO_TOUR":
        raise AuthError(422, "wrong tour type")
    limit = (256 if video else 64) * 1024 * 1024
    if not file.size or file.size > limit:
        raise AuthError(413, "invalid media size")
    # Container identification only. No transcoding or stitching here.
    if video:
        header = file.file.read(64)
        if not (header[4:8] == b"ftyp" if ext == "mp4" else
                header.startswith(b"\x1aE\xdf\xa3") and b"webm" in header):
            raise AuthError(415, "invalid container")
    else:
        try:
            with Image.open(file.file) as image:
                if image.format != ext.upper().replace("JPG", "JPEG") or image.width * image.height > 64000000:
                    raise AuthError(415, "invalid image")
                image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise AuthError(415, "invalid image") from None
    file.file.seek(0)
    tours.root.mkdir(parents=True, mode=0o700, exist_ok=True)
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=tours.root, delete=False) as tmp:
        try:
            while chunk := file.file.read(1024 * 1024):
                digest.update(chunk)
                tmp.write(chunk)
            tmp.close()
            key = digest.hexdigest() + "." + ext
            dest = tours.path(tour_id, key)
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            if not dest.exists():
                os.replace(tmp.name, dest)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)
    return {"key": key}


def install_tour_routes(app, current_session, csrf_session):

    def scope(context=Depends(current_session)):
        require_permission(context, "panel.advisor.access")
        accounts = app.state.crm_accounts
        actor = accounts.get_by_subject(context.subject)
        # CRM's existing team boundary is the assigning manager's subject.
        org = actor["manager_subject"] if actor else ""
        team = accounts.get_by_subject(org) if org else None
        if not team or team["subject"] != org or not team["enabled"] or team["role"] not in (ROLE_MANAGER, ROLE_SUPER_ADMIN):
            raise AuthError(403, "invalid team")
        return Tours(app.state.crm_repository.engine, org, context.subject, PRIVATE_ROOT, app.state.crm_clock)

    install_scoped_tours(app, scope, csrf_session)


def install_scoped_tours(app, scope, csrf_session):
    router = APIRouter(prefix="/api/advisor/tours")
    write = [Depends(csrf_session)]

    @router.post("", dependencies=write)
    def create(data: CreateTour, tours=Depends(scope)):
        return tours.create(data)

    @router.get("")
    def index(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0), tours=Depends(scope)):
        return tours.list(limit, offset)

    @router.get("/{tour_id}")
    def detail(tour_id: UUID, tours=Depends(scope)):
        return tours.get(tour_id)

    @router.post("/{tour_id}/draft", dependencies=write)
    def draft(tour_id: UUID, data: Draft, tours=Depends(scope)):
        return tours.change(tour_id, "draft", data)

    @router.post("/{tour_id}/order", dependencies=write)
    def order(tour_id: UUID, data: Reorder, tours=Depends(scope)):
        return tours.change(tour_id, "order", data)

    @router.post("/{tour_id}/confirm", dependencies=write)
    def confirm(tour_id: UUID, data: Confirm, tours=Depends(scope)):
        return tours.change(tour_id, "confirm", data)

    @router.post("/{tour_id}/disable", dependencies=write)
    def disable(tour_id: UUID, data: Revision, tours=Depends(scope)):
        return tours.change(tour_id, "disable", data)

    @router.post("/{tour_id}/media", dependencies=write)
    def upload(tour_id: UUID, file: UploadFile, tours=Depends(scope)):
        return store_media(tours, tour_id, file)

    def private_file(path):
        mime = next(kind for kind, ext in FORMATS.items() if path.suffix == "." + ext)
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, no-store",
                                                           "X-Content-Type-Options": "nosniff"})

    @router.get("/{tour_id}/media/{key}")
    def media(tour_id: UUID, key: str, tours=Depends(scope)):
        return private_file(tours.media(tour_id, key))

    @router.get("/{tour_id}/cover")
    def cover(tour_id: UUID, tours=Depends(scope)):
        return private_file(tours.media(tour_id))

    if getattr(app.state, "tour_stitch_enabled", False):
        from ai_chat.core.tour_jobs import Scan, submit, status

        @router.post("/{tour_id}/stitch", dependencies=write)
        def create_job(tour_id: UUID, data: Scan, tours=Depends(scope)):
            return submit(tours, tour_id, data)

        @router.get("/{tour_id}/stitch/{job}")
        def job_state(tour_id: UUID, job: UUID, tours=Depends(scope)):
            return status(tours, tour_id, job)

    app.include_router(router)
