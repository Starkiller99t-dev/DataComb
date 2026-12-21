from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select

from backend.api.deps import current_user, get_ctx, ready_dataset
from backend.api.schemas import AskIn, PlanIn, ReportIn, ReportOut
from backend.db import AppContext
from backend.models.orm import Dataset, SavedReport, User
from backend.services.analyst import service
from backend.services.datasets import escape_cell

router = APIRouter(prefix="/api", tags=["analyst"])


@router.post("/datasets/{dataset_id}/ask")
def ask(body: AskIn, ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return service.ask(ctx, ds, body.question, body.hints)


@router.post("/datasets/{dataset_id}/query")
def query(body: PlanIn, ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return service.run_plan(ctx, ds, body.plan)


def _csv(result: dict) -> Response:
    if result.get("status") != "ok":
        raise HTTPException(422, detail={"code": result.get("code", "invalid_plan"),
                                         "message": result.get("message", "Query could not be run.")})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(result["columns"])
    for r in result["rows"]:
        w.writerow([escape_cell(v) if isinstance(v, str) else v for v in r])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="report.csv"'})


@router.post("/datasets/{dataset_id}/query/export")
def export_query(body: PlanIn, ds: Dataset = Depends(ready_dataset), ctx: AppContext = Depends(get_ctx)):
    return _csv(service.run_plan(ctx, ds, body.plan))


@router.post("/datasets/{dataset_id}/reports", response_model=ReportOut, status_code=201)
def save_report(body: ReportIn, ds: Dataset = Depends(ready_dataset), user: User = Depends(current_user),
                ctx: AppContext = Depends(get_ctx)):
    check = service.run_plan(ctx, ds, body.plan)  # never store a plan that wouldn't validate
    if check.get("status") != "ok":
        raise HTTPException(422, detail={"code": "invalid_plan", "message": check.get("message", "Invalid plan.")})
    with ctx.session() as s:
        rep = SavedReport(owner_id=user.id, dataset_id=ds.id, title=body.title, question=body.question, plan=body.plan)
        s.add(rep)
        s.commit()
        return rep


@router.get("/datasets/{dataset_id}/reports", response_model=list[ReportOut])
def list_reports(ds: Dataset = Depends(ready_dataset), user: User = Depends(current_user),
                 ctx: AppContext = Depends(get_ctx)):
    with ctx.session() as s:
        return s.scalars(select(SavedReport).where(SavedReport.dataset_id == ds.id, SavedReport.owner_id == user.id)
                         .order_by(SavedReport.created_at.desc())).all()


def _owned_report(ctx: AppContext, user: User, report_id: int) -> SavedReport:
    with ctx.session() as s:
        rep = s.get(SavedReport, report_id)
    if rep is None or rep.owner_id != user.id:
        raise HTTPException(404, detail={"code": "not_found", "message": "Report not found."})
    return rep


@router.get("/reports/{report_id}/run")
def run_report(report_id: int, user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)):
    rep = _owned_report(ctx, user, report_id)
    with ctx.session() as s:
        ds = s.get(Dataset, rep.dataset_id)
    out = service.run_plan(ctx, ds, rep.plan)
    out["title"] = rep.title
    return out


@router.get("/reports/{report_id}/export.csv")
def export_report(report_id: int, user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)):
    rep = _owned_report(ctx, user, report_id)
    with ctx.session() as s:
        ds = s.get(Dataset, rep.dataset_id)
    return _csv(service.run_plan(ctx, ds, rep.plan))


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(report_id: int, user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)):
    _owned_report(ctx, user, report_id)
    with ctx.session() as s:
        s.delete(s.get(SavedReport, report_id))
        s.commit()
