from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from backend.api.deps import current_user, get_ctx, owned_dataset, ready_dataset
from backend.api.schemas import ChangeOut, ChangePage, DatasetDetail, DatasetOut, DecideIn, EventOut
from backend.db import AppContext
from backend.models.orm import Dataset, User
from backend.processing.ingest import IngestError, file_type_for
from backend.services import datasets as svc
from backend.services.jobs import enqueue_processing

router = APIRouter(prefix="/api/datasets", tags=["datasets"])
CHUNK = 1024 * 1024


@router.post("", response_model=DatasetOut, status_code=202)
async def upload(file: UploadFile = File(...), user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)):
    try:
        file_type_for(file.filename or "")
    except IngestError as e:
        raise HTTPException(415, detail={"code": e.code, "message": str(e)}) from None
    limit = ctx.settings.max_upload_bytes
    buf = bytearray()
    while chunk := await file.read(CHUNK):  # stop reading as soon as the cap is exceeded
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, detail={"code": "too_large",
                                             "message": f"Files are limited to {limit // (1024 * 1024)} MB."})
    try:
        ds = svc.create_dataset(ctx, user.id, file.filename or "upload", bytes(buf))
    except IngestError as e:
        raise HTTPException(422, detail={"code": e.code, "message": str(e)}) from None
    enqueue_processing(ctx, ds.id)
    with ctx.session() as s:
        return s.get(Dataset, ds.id)


@router.get("", response_model=list[DatasetOut])
def list_datasets(user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)):
    with ctx.session() as s:
        return s.scalars(select(Dataset).where(Dataset.owner_id == user.id).order_by(Dataset.created_at.desc())).all()


@router.get("/{dataset_id}", response_model=DatasetDetail)
def detail(ds: Dataset = Depends(owned_dataset), ctx: AppContext = Depends(get_ctx)):
    if ds.status == "ready":
        ds = svc.ensure_fresh(ctx, ds.id)  # rebuilds the cleaned table if decisions changed since last read
    out = DatasetDetail.model_validate(ds)
    if ds.status == "ready":
        out.summary = svc.summary(ctx, ds)
    return out


@router.delete("/{dataset_id}", status_code=204)
def delete(ds: Dataset = Depends(owned_dataset), ctx: AppContext = Depends(get_ctx)):
    svc.delete_dataset(ctx, ds)


@router.get("/{dataset_id}/rows")
def rows(view: str = Query("clean", pattern="^(raw|clean)$"), limit: int = Query(50, ge=1, le=500),
         offset: int = Query(0, ge=0), ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return svc.page_rows(ctx, ds, view, limit, offset)


@router.get("/{dataset_id}/rows/{row_id}")
def row_detail(row_id: int, ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    try:
        out = svc.get_row(ctx, ds, row_id)
    except svc.NotFound:
        raise HTTPException(404, detail={"code": "not_found", "message": "Row not found."}) from None
    out["changes"] = [ChangeOut.model_validate(c) for c in out["changes"]]
    return out


@router.get("/{dataset_id}/changes", response_model=ChangePage)
def changes(kind: str | None = None, status: str | None = Query(None, pattern="^(pending|accepted|rejected)$"),
            column: str | None = None, min_confidence: float | None = Query(None, ge=0, le=1),
            group_key: str | None = None, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
            ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    total, items = svc.list_changes(ctx, ds.id, kind=kind, status=status, column=column,
                                    min_confidence=min_confidence, group_key=group_key, limit=limit, offset=offset)
    return ChangePage(total=total, items=[ChangeOut.model_validate(i) for i in items])


@router.post("/{dataset_id}/changes/decide")
def decide(body: DecideIn, ds: Dataset = Depends(ready_dataset), user: User = Depends(current_user),
           ctx: AppContext = Depends(get_ctx)):
    """Accept / reject / revert (set back to pending). Works on any change in any state, so decisions are reversible."""
    try:
        n = svc.decide(ctx, ds.id, user.id, body.status, change_ids=body.change_ids, kinds=body.kinds,
                       min_confidence=body.min_confidence, group_key=body.group_key, column=body.column,
                       note=body.note, select_all=body.select_all, from_status=body.from_status)
    except ValueError as e:
        raise HTTPException(422, detail={"code": "invalid_request", "message": str(e)}) from None
    with ctx.session() as s:
        fresh = s.get(Dataset, ds.id)
    return {"updated": n, "summary": svc.summary(ctx, fresh)}


@router.get("/{dataset_id}/changes/{change_id}/history", response_model=list[EventOut])
def history(change_id: int, ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    try:
        return svc.change_history(ctx, ds.id, change_id)
    except svc.NotFound:
        raise HTTPException(404, detail={"code": "not_found", "message": "Change not found."}) from None


def _csv_response(gen, filename: str) -> StreamingResponse:
    return StreamingResponse(gen, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/{dataset_id}/export/clean.csv")
def export_clean(ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return _csv_response(svc.iter_clean_csv(ctx, ds), f"{ds.id[:8]}_clean.csv")


@router.get("/{dataset_id}/export/audit.csv")
def export_audit(ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return _csv_response(svc.iter_audit_csv(ctx, ds), f"{ds.id[:8]}_audit.csv")
