"""Synthetic job-posting feed with ground truth.

Each *job* has a true pay range. A job is posted 1-4 times (careers page + job boards) with
title variants ("Sr." / "Senior", "- Remote", "(m/w/d)"), board boilerplate and sometimes a
dropped salary. Salaries are rendered in local currency and in the period and format a
real posting in that market would use, with traps like "401(k)" and "40 hrs/week".

Disclosure is missing-not-at-random: US postings disclose more often (pay-transparency laws)
and better-paid jobs disclose less often. That matters for the estimator, and the synthetic
truth lets us measure it.

Ground truth goes to a separate file; the pipeline never reads it.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

from .fx import PERIODS_PER_YEAR, USD_PER_UNIT

FAMILIES = {
    # name: (base annual USD in a 1.0 location, hourly share, skills, responsibilities)
    "Software Engineer": (120_000, 0.0,
        ["python", "java", "go", "kubernetes", "aws", "react", "sql", "distributed systems", "typescript"],
        ["build and ship backend services", "review code and mentor peers", "own production reliability",
         "design APIs used by other teams", "improve build and test tooling", "work on our web frontend"]),
    "Data Engineer": (125_000, 0.0,
        ["spark", "airflow", "sql", "python", "kafka", "dbt", "aws", "snowflake"],
        ["build batch and streaming pipelines", "model the warehouse", "own data quality checks",
         "tune slow queries", "support analysts with clean datasets", "migrate legacy ETL jobs"]),
    "Data Analyst": (80_000, 0.0,
        ["sql", "excel", "tableau", "python", "looker", "statistics"],
        ["build dashboards for business teams", "run ad hoc analyses", "define KPIs",
         "present findings to leadership", "maintain reporting datasets", "analyse experiments"]),
    "Product Manager": (130_000, 0.0,
        ["roadmapping", "analytics", "sql", "a/b testing", "stakeholder management", "user research"],
        ["own the product roadmap", "write product requirements", "work with engineering and design",
         "talk to customers every week", "define success metrics", "prioritise the backlog"]),
    "UX Designer": (100_000, 0.0,
        ["figma", "user research", "prototyping", "design systems", "accessibility"],
        ["design end to end user flows", "run usability tests", "maintain the design system",
         "prototype new features", "partner with product managers", "audit accessibility"]),
    "DevOps Engineer": (130_000, 0.0,
        ["kubernetes", "terraform", "aws", "ci/cd", "linux", "prometheus"],
        ["run our cloud infrastructure", "automate deployments", "own on-call tooling",
         "reduce cloud spend", "harden security baselines", "build observability"]),
    "Marketing Manager": (95_000, 0.0,
        ["seo", "hubspot", "content strategy", "paid media", "analytics"],
        ["plan campaigns", "own the content calendar", "manage agency partners",
         "report on funnel metrics", "launch new products", "manage the paid media budget"]),
    "Accountant": (70_000, 0.0,
        ["cpa", "excel", "gaap", "sap", "reconciliation"],
        ["close the books each month", "prepare financial statements", "reconcile accounts",
         "support the annual audit", "manage accounts payable", "prepare tax filings"]),
    "Sales Representative": (65_000, 0.0,
        ["crm", "salesforce", "b2b", "negotiation", "cold calling"],
        ["build a pipeline of new accounts", "run product demos", "negotiate contracts",
         "hit quarterly targets", "manage existing accounts", "work trade shows"]),
    "Registered Nurse": (85_000, 0.7,
        ["icu", "bls", "acls", "patient care", "epic"],
        ["provide direct patient care", "administer medications", "work rotating shifts",
         "document care in the EHR", "educate patients and families", "coordinate with physicians"]),
    "Customer Support Specialist": (45_000, 0.5,
        ["zendesk", "crm", "troubleshooting", "live chat"],
        ["answer customer tickets", "troubleshoot account issues", "write help center articles",
         "escalate bugs to engineering", "handle live chat", "meet response time targets"]),
    "Warehouse Associate": (36_000, 0.9,
        ["forklift", "inventory", "rf scanner", "shipping"],
        ["pick and pack orders", "receive inbound freight", "run cycle counts",
         "operate a forklift safely", "load outbound trucks", "keep the floor organised"]),
}
HOT_SKILLS = {"kubernetes": 0.05, "spark": 0.05, "kafka": 0.04, "terraform": 0.04,
              "distributed systems": 0.06, "acls": 0.04, "cpa": 0.06, "snowflake": 0.03}
OFFICE_FAMILIES = {"Software Engineer", "Data Engineer", "Data Analyst", "Product Manager",
                   "UX Designer", "DevOps Engineer", "Marketing Manager"}

SENIORITY = [("Junior", 0.75), ("", 1.0), ("Senior", 1.3), ("Lead", 1.5), ("Principal", 1.75)]
SENIORITY_P = [0.18, 0.37, 0.28, 0.11, 0.06]

LOCATIONS = [
    # city, country, location factor (USD terms)
    ("San Francisco, CA", "US", 1.30), ("New York, NY", "US", 1.25), ("Austin, TX", "US", 1.05),
    ("Chicago, IL", "US", 1.00), ("Remote (US)", "US", 1.00),
    ("London", "GB", 0.80), ("Manchester", "GB", 0.62),
    ("Berlin", "DE", 0.68), ("Amsterdam", "NL", 0.70), ("Paris", "FR", 0.62),
    ("Toronto, ON", "CA", 0.78), ("Sydney, NSW", "AU", 0.78), ("Bangalore", "IN", 0.22),
]
LOCAL_CCY = {"US": "USD", "GB": "GBP", "DE": "EUR", "NL": "EUR", "FR": "EUR", "CA": "CAD",
             "AU": "AUD", "IN": "INR"}
REGIONS = {"US": ["US"], "GB": ["GB"], "EU": ["DE", "NL", "FR"], "CA": ["CA", "US"],
           "AU": ["AU"], "IN": ["IN"]}
SIZE_FACTOR = {"startup": 0.95, "mid": 1.0, "enterprise": 1.07}
TEAMS = ["payments", "growth", "platform", "search", "risk", "onboarding", "billing", "logistics",
         "mobile", "core", "analytics", "partnerships", "emergency", "pediatrics", "night shift"]
SOURCES = ["careers", "boardA", "boardB", "boardC"]
BOILER = {
    "careers": ("", "Apply on our careers site."),
    "boardA": ("Posted via JobBoard A.", "Easy apply in one click."),
    "boardB": ("Featured listing.", "Report this job if it looks wrong."),
    "boardC": ("New!", "Similar jobs are shown below."),
}
_SYL = ["nor", "vex", "tal", "quin", "bra", "zel", "mor", "kai", "lum", "dra", "fen", "sol",
        "tor", "ari", "pex", "ula", "gri", "hol", "ven", "cyr"]
_SUFFIX = {"US": ["Inc", "Labs", "Health", "Systems"], "GB": ["Ltd", "Group"], "EU": ["GmbH", "BV", "SAS"],
           "CA": ["Inc", "Corp"], "AU": ["Pty Ltd"], "IN": ["Pvt Ltd", "Technologies"]}
UNDISCLOSED_TEXT = ["", "", "", "Competitive", "DOE", "Salary negotiable", "Competitive salary + benefits"]


def _company_name(rng, region):
    name = "".join(rng.choice(_SYL, size=rng.integers(2, 4))).capitalize()
    return f"{name} {rng.choice(_SUFFIX[region])}"


def _fmt_int(x: float, sep: str = ",") -> str:
    return f"{int(round(x)):,}".replace(",", sep)


def _fmt_indian(x: float) -> str:
    s = str(int(round(x)))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def _k(x: float) -> str:
    v = x / 1000
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


def render_salary(rng, kind, lo, hi, ccy, period, country, family):
    """Render a salary in the way a posting in this market would. lo/hi are local per-period."""
    sym = {"USD": "$", "CAD": "$", "AUD": "$", "GBP": "£", "EUR": "€", "INR": "₹"}[ccy]
    sep = "." if country in ("DE", "NL") else (" " if country == "FR" else ",")

    def money(x, style):
        if ccy == "INR":
            return "₹" + _fmt_indian(x)
        if period in ("hour",) and x != int(x):
            return f"{sym}{x:.2f}"
        if style == "k":
            return f"{sym}{_k(x)}k"
        if ccy == "EUR":
            return f"€{_fmt_int(x, sep)}"
        return f"{sym}{_fmt_int(x)}"

    if period == "year":
        if ccy == "USD":
            opts = [f"{money(lo,'n')} - {money(hi,'n')}", f"{money(lo,'k')}–{money(hi,'k')}",
                    f"USD {_fmt_int(lo)}-{_fmt_int(hi)} per year", f"{money(lo,'k')} to {money(hi,'k')} a year",
                    f"{_k(lo)}-{_k(hi)}K USD", f"{money(lo,'n')}/yr - {money(hi,'n')}/yr"]
        elif ccy == "GBP":
            opts = [f"{money(lo,'n')} - {money(hi,'n')}", f"£{_k(lo)}k-{_k(hi)}k pa",
                    f"{money(lo,'n')}-{money(hi,'n')} per annum", f"GBP {_k(lo)}-{_k(hi)}K"]
        elif ccy == "EUR":
            if country == "DE":
                opts = [f"{_fmt_int(lo,'.')}-{_fmt_int(hi,'.')} € brutto/Jahr", f"€{_fmt_int(lo,'.')} – €{_fmt_int(hi,'.')}",
                        f"{_k(lo)}k-{_k(hi)}k €"]
            elif country == "FR":
                opts = [f"{_fmt_int(lo,' ')} € - {_fmt_int(hi,' ')} € par an", f"{_k(lo)}k-{_k(hi)}k €"]
            else:
                opts = [f"€{_fmt_int(lo,'.')} - €{_fmt_int(hi,'.')} per year", f"EUR {_fmt_int(lo)} - {_fmt_int(hi)} per year",
                        f"{_k(lo)}k-{_k(hi)}k €"]
        elif ccy == "CAD":
            opts = [f"{money(lo,'n')} - {money(hi,'n')} CAD", f"CA${_k(lo)}K-{_k(hi)}K", f"{money(lo,'k')}–{money(hi,'k')}"]
        elif ccy == "AUD":
            opts = [f"{money(lo,'n')} - {money(hi,'n')} + super", f"AU${_k(lo)}k-{_k(hi)}k", f"A{money(lo,'n')} - A{money(hi,'n')}"]
        else:  # INR
            opts = [f"{money(lo,'n')} - {money(hi,'n')} per annum", f"{lo/1e5:g}-{hi/1e5:g} LPA",
                    f"INR {lo/1e5:g} - {hi/1e5:g} Lakhs", f"₹{lo/1e5:g}L - ₹{hi/1e5:g}L"]
    elif period == "month":
        if ccy == "EUR" and country == "DE":
            opts = [f"{_fmt_int(lo,'.')}-{_fmt_int(hi,'.')} € brutto/Monat", f"€{_fmt_int(lo,'.')} - €{_fmt_int(hi,'.')} per month"]
        elif ccy == "EUR":
            opts = [f"€{_fmt_int(lo, sep)} - €{_fmt_int(hi, sep)} per month"]
        elif ccy == "INR":
            opts = [f"{money(lo,'n')} - {money(hi,'n')} per month", f"{money(lo,'n')} - {money(hi,'n')} monthly"]
        else:
            opts = [f"{money(lo,'n')} - {money(hi,'n')} pcm"]
    elif period == "day":
        opts = [f"{money(lo,'n')} - {money(hi,'n')} per day", f"{money(lo,'n')}-{money(hi,'n')}/day outside IR35"]
    else:  # hour
        opts = [f"{money(lo,'n')} - {money(hi,'n')} per hour", f"{money(lo,'n')}-{money(hi,'n')}/hr",
                f"{money(lo,'n')} - {money(hi,'n')} an hour"]
        if ccy == "USD":
            opts.append(f"{money(lo,'n')}-{hi:g}")  # no period at all: "$28-34"

    if kind == "range":
        text = str(rng.choice(opts))
    elif kind == "single":
        unit = {"year": " per year" if ccy != "GBP" else " per annum", "month": " per month",
                "day": " per day", "hour": " per hour"}[period]
        text = money(lo, "n") + unit
    elif kind == "up_to":
        word = "bis zu " if country == "DE" else "Up to "
        text = word + money(hi, "n") + ("" if period == "year" else {"month": " per month", "day": " per day", "hour": "/hr"}[period])
    else:  # from
        if period == "year" and ccy == "USD" and rng.random() < 0.5:
            text = f"{money(lo,'k')}+"
        else:
            word = "ab " if country == "DE" else "From "
            text = word + money(lo, "n") + ("" if period == "year" else {"month": " per month", "day": " per day", "hour": "/hr"}[period])

    # traps that look like pay but are not
    r = rng.random()
    if ccy == "USD" and r < 0.12:
        text += " + 401(k) match"
    elif r < 0.20:
        text += " + 10% bonus"
    elif period == "hour" and r < 0.35:
        text += ", 40 hrs/week"
    elif family == "Sales Representative" and r < 0.5:
        text = "OTE " + text
    return text


def _round_local(x: float, period: str, ccy: str) -> float:
    if period == "hour":
        return round(x * 2) / 2
    if period == "day":
        return round(x / 25) * 25
    if period == "month":
        return round(x / (1000 if ccy == "INR" else 100)) * (1000 if ccy == "INR" else 100)
    step = 100_000 if ccy == "INR" else 1_000
    return round(x / step) * step


def title_variant(rng, title: str, country: str) -> str:
    t = title
    if rng.random() < 0.4:
        t = t.replace("Senior ", "Sr. ").replace("Junior ", "Jr. ")
    if rng.random() < 0.2:
        t = t.replace("Engineer", "Eng.").replace("Manager", "Mgr")
    if country == "DE" and rng.random() < 0.6:
        t += " (m/w/d)"
    r = rng.random()
    if r < 0.15:
        t += " - Remote"
    elif r < 0.25:
        t += " | Hybrid"
    if rng.random() < 0.1:
        t = t.upper()
    return t


def generate(n_jobs: int = 1800, seed: int = 0, n_companies: int = 260):
    rng = np.random.default_rng(seed)
    region_of_country = {"US": "US", "GB": "GB", "DE": "EU", "NL": "EU", "FR": "EU", "CA": "CA", "AU": "AU", "IN": "IN"}
    regions = list(REGIONS)
    companies = []
    for i in range(n_companies):
        region = str(rng.choice(regions, p=[0.42, 0.14, 0.18, 0.08, 0.06, 0.12]))
        countries = REGIONS[region]
        locs = [l for l in LOCATIONS if l[1] in countries]
        k = int(min(len(locs), rng.integers(1, 4)))
        idx = rng.choice(len(locs), size=k, replace=False)
        companies.append({
            "name": _company_name(rng, region) + ("" if i % 7 else f" {i}"),
            "size": str(rng.choice(list(SIZE_FACTOR), p=[0.35, 0.4, 0.25])),
            "premium": float(np.exp(rng.normal(0, 0.10))),
            "locations": [locs[j] for j in idx],
            "families": list(rng.choice(list(FAMILIES), size=int(rng.integers(3, 8)), replace=False)),
        })

    postings, truth = [], {}
    start = dt.date(2026, 6, 1)
    pid = 0
    for job_id in range(n_jobs):
        c = companies[int(rng.integers(n_companies))]
        family = str(rng.choice(c["families"]))
        base, hourly_share, skills, resp = FAMILIES[family]
        city, country, loc_factor = c["locations"][int(rng.integers(len(c["locations"])))]
        allowed = SENIORITY if family in OFFICE_FAMILIES else SENIORITY[:4]
        p = np.array(SENIORITY_P[: len(allowed)])
        level = int(rng.choice(len(allowed), p=p / p.sum()))
        sen_word, sen_factor = allowed[level]
        title = (sen_word + " " + family).strip()
        job_skills = list(rng.choice(skills, size=min(len(skills), int(rng.integers(3, 6))), replace=False))
        skill_factor = math.prod(1 + HOT_SKILLS.get(s, 0) for s in job_skills)
        # hourly/trade jobs vary less across geographies than office jobs
        geo = loc_factor if family in OFFICE_FAMILIES else loc_factor ** 0.8
        mid_usd = base * sen_factor * geo * SIZE_FACTOR[c["size"]] * c["premium"] * skill_factor * float(np.exp(rng.normal(0, 0.07)))
        ccy = LOCAL_CCY[country]
        # pay period this posting would use
        if rng.random() < hourly_share and country in ("US", "GB", "CA", "AU"):
            period = "hour"
        elif country == "GB" and family in ("Software Engineer", "Data Engineer", "DevOps Engineer") and rng.random() < 0.2:
            period, mid_usd = "day", mid_usd * 1.25  # contractor premium
        elif country in ("DE", "FR", "NL", "IN") and rng.random() < 0.3:
            period = "month"
        else:
            period = "year"
        width = float(rng.uniform(0.08, 0.30))
        per = PERIODS_PER_YEAR[period] * USD_PER_UNIT[ccy]
        lo = _round_local(mid_usd * (1 - width / 2) / per, period, ccy)
        hi = _round_local(mid_usd * (1 + width / 2) / per, period, ccy)
        if hi <= lo:
            hi = lo + _round_local(lo * 0.1, period, ccy) or lo * 1.1
        kind = str(rng.choice(["range", "single", "up_to", "from"], p=[0.72, 0.10, 0.10, 0.08]))
        if kind == "single":
            lo = hi = _round_local((lo + hi) / 2, period, ccy)
        posted_mid_usd = (lo + hi) / 2 * per  # what the job pays, in annual USD (target)
        rel = math.log(mid_usd / (base * geo))
        p_disc = 1 / (1 + math.exp(-((1.4 if country == "US" else -0.1) - 2.0 * rel)))
        disclosed = rng.random() < p_disc
        salary_text = render_salary(rng, kind, lo, hi, ccy, period, country, family) if disclosed else ""

        team = str(rng.choice(TEAMS))
        picks = list(rng.choice(resp, size=3, replace=False))
        core = (f"{c['name']} is hiring a {title} to join the {team} team in {city}. "
                f"You will {picks[0]}, {picks[1]} and {picks[2]}. "
                f"We look for experience with {', '.join(job_skills)}.")
        n_posts = int(rng.choice([1, 2, 3, 4], p=[0.45, 0.30, 0.17, 0.08]))
        srcs = ["careers"] + list(rng.choice(SOURCES[1:], size=n_posts - 1, replace=False)) if n_posts > 1 else [str(rng.choice(SOURCES))]
        first_day = start + dt.timedelta(days=int(rng.integers(0, 150)))
        sentences = core.split(". ")
        for j, src in enumerate(srcs):
            head, foot = BOILER[src]
            body = core
            if src != "careers":
                r = rng.random()
                if r < 0.35:  # aggregator truncates the description
                    words = core.split()
                    body = " ".join(words[: int(len(words) * rng.uniform(0.45, 0.75))]) + " ..."
                elif r < 0.55:  # employer pasted the sections in a different order
                    body = ". ".join(sentences[i] for i in rng.permutation(len(sentences))).rstrip(".") + "."
            if disclosed and src != "careers" and rng.random() < 0.3:
                text, posted_disclosed = str(rng.choice(UNDISCLOSED_TEXT)), False
            elif not disclosed:
                text, posted_disclosed = str(rng.choice(UNDISCLOSED_TEXT)), False
            else:
                text, posted_disclosed = salary_text, True
            ptitle = title if (j == 0 and rng.random() < 0.7) else title_variant(rng, title, country)
            posting_id = f"p{seed}-{pid:05d}"
            pid += 1
            postings.append({
                "posting_id": posting_id,
                "source": src,
                "posted_date": (first_day + dt.timedelta(days=int(rng.integers(0, 10)) * j)).isoformat(),
                "company": c["name"] if rng.random() > 0.15 else c["name"].upper(),
                "company_size": c["size"],
                "title": ptitle,
                "location": city,
                "country": country,
                "description": " ".join(x for x in (head, body, foot) if x),
                "salary_text": text,
            })
            truth[posting_id] = {
                "job_id": f"j{seed}-{job_id:05d}",
                "salary_disclosed": posted_disclosed,
                "kind": kind if posted_disclosed else None,
                "min": (lo if kind in ("range", "single", "from") else None) if posted_disclosed else None,
                "max": (hi if kind in ("range", "single", "up_to") else None) if posted_disclosed else None,
                "currency": ccy if posted_disclosed else None,
                "period": period if posted_disclosed else None,
                "job_kind": kind,
                "job_mid_annual_usd": round(posted_mid_usd, 2),
                "family": family,
                "seniority": sen_word or "Mid",
            }
    order = rng.permutation(len(postings))
    postings = [postings[i] for i in order]
    return postings, truth


def write(out_dir: str | Path, n_jobs: int = 1800, seed: int = 0) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    postings, truth = generate(n_jobs=n_jobs, seed=seed)
    p_path, t_path = out / "postings.jsonl", out / "truth.json"
    with p_path.open("w", encoding="utf-8") as f:
        for p in postings:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    t_path.write_text(json.dumps(truth, ensure_ascii=False, indent=0), encoding="utf-8")
    return p_path, t_path
