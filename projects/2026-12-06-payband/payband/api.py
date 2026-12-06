"""FastAPI service: parse salary text, estimate pay for a posting, inspect deduplicated jobs."""

from __future__ import annotations

import os
import sqlite3
from typing import Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from .dedupe import norm_company, norm_title, strip_boilerplate
from .model import SalaryModel
from .salary_parse import parse_salary
from .store import MIN_CONFIDENCE, connect, job_detail


class ParseRequest(BaseModel):
    text: str = ""
    country: Optional[str] = Field(default=None, min_length=2, max_length=2)


class EstimateRequest(BaseModel):
    company: str
    title: str
    location: str
    country: str = Field(min_length=2, max_length=2)
    description: str = ""
    company_size: str = "unknown"
    salary_text: str = ""


def create_app(db_path: str | None = None, model_path: str | None = None) -> FastAPI:
    db_path = db_path or os.environ.get("PAYBAND_DB", "data/payband.db")
    model_path = model_path or os.environ.get("PAYBAND_MODEL", "models/payband.pkl")
    app = FastAPI(title="payband", version="1.0.0")
    model = SalaryModel.load(model_path) if os.path.exists(model_path) else None

    def db() -> sqlite3.Connection:
        return connect(db_path)

    @app.get("/health")
    def health():
        conn = db()
        try:
            n = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        finally:
            conn.close()
        return {"status": "ok", "jobs": n, "model_loaded": model is not None,
                "interval_coverage_target": model.coverage if model else None}

    @app.post("/parse")
    def parse(req: ParseRequest):
        return parse_salary(req.text, req.country.upper() if req.country else None).to_dict()

    @app.post("/estimate")
    def estimate(req: EstimateRequest):
        parsed = parse_salary(req.salary_text, req.country.upper())
        usable = parsed.status == "parsed" and parsed.confidence >= MIN_CONFIDENCE
        if usable and parsed.kind in ("range", "single"):
            return {"source": "disclosed", "annual_usd": {"low": parsed.annual_usd_min, "mid": parsed.annual_usd_mid,
                                                         "high": parsed.annual_usd_max}, "parsed": parsed.to_dict()}
        if model is None:
            raise HTTPException(503, "no model loaded; run `python -m payband train` first")
        row = pd.DataFrame([{
            "title_norm": norm_title(req.title), "description": strip_boilerplate(req.description),
            "location": req.location, "country": req.country.upper(), "company_size": req.company_size,
            "company_norm": norm_company(req.company),
        }])
        p = model.predict(row).iloc[0]
        low, mid, high = float(p["lo"]), float(p["p50"]), float(p["hi"])
        source = "estimated"
        # A disclosed bound still constrains the estimate. If the interval crosses it, shift the
        # whole interval (same hi/lo ratio) so it sits on the bound instead of collapsing to a point.
        if usable and parsed.kind == "up_to" and high > parsed.annual_usd_max:
            k = parsed.annual_usd_max / high
            low, mid, high = low * k, mid * k, parsed.annual_usd_max
            source = "estimated_with_bound"
        elif usable and parsed.kind == "from" and low < parsed.annual_usd_min:
            k = parsed.annual_usd_min / low
            low, mid, high = parsed.annual_usd_min, mid * k, high * k
            source = "estimated_with_bound"
        return {"source": source,
                "annual_usd": {"low": round(low, 2), "mid": round(mid, 2), "high": round(high, 2)},
                "interval_coverage_target": model.coverage, "parsed": parsed.to_dict()}

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str):
        conn = db()
        try:
            out = job_detail(conn, job_id)
        finally:
            conn.close()
        if out is None:
            raise HTTPException(404, "job not found")
        return out

    @app.get("/jobs")
    def list_jobs(company: Optional[str] = None, disclosed: Optional[bool] = None,
                  limit: int = Query(50, ge=1, le=500)):
        sql = "SELECT job_id, company, title, location, n_postings, salary_kind, annual_usd_mid FROM jobs WHERE 1=1"
        args: list = []
        if company:
            sql += " AND company_norm = ?"
            args.append(norm_company(company))
        if disclosed is not None:
            sql += " AND salary_kind IS " + ("NOT NULL" if disclosed else "NULL")
        sql += " ORDER BY job_id LIMIT ?"
        args.append(limit)
        conn = db()
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        finally:
            conn.close()

    return app
