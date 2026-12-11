import asyncio
import hashlib
import json
import os
import tempfile
from datetime import UTC
from html import escape

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from jarvis.core.states import transition
from jarvis.db.models import (
    Company,
    Notification,
    Opportunity,
    OpportunitySource,
    Score,
)
from jarvis.llm.client import Unavailable, template, version
from jarvis.llm.schemas import FitAssessment
from jarvis.pipeline.normalize import normalize_company
from jarvis.pipeline.scoring import (
    INJECTION,
    evaluate,
    fingerprint,
    level,
    same_role,
    stipend,
)


def store_raw(root, job):
    folder = root / "data/raw"
    folder.mkdir(mode=0o700, exist_ok=True)
    name = hashlib.sha256((job.source + "\0" + job.url).encode()).hexdigest()
    target = folder / f"{name}.json"
    content = json.dumps(job.raw, ensure_ascii=False, sort_keys=True).encode()
    if target.exists() and target.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        temp.write(content)
    os.replace(temp.name, target)


async def save_job(rt, job, source_id, now):
    if job.raw and job.source not in {"greenhouse", "lever", "ashby"}:
        await asyncio.to_thread(store_raw, rt.root, job)
    watch = normalize_company(job.company) in rt.watched
    reasons, breakdown, found, end = evaluate(job, rt.profile, rt.cfg, now, watch)
    stamp = now.astimezone(UTC).isoformat()
    signature = hashlib.sha256(
        job.model_dump_json(exclude={"source", "source_id", "raw", "url"}).encode()
    ).hexdigest()
    pv = version("fit_assessment")
    fp = fingerprint(job)
    with Session(rt.db) as s:
        old = s.scalar(select(Opportunity).where(Opportunity.canonical_url == job.url))
        prior = (
            s.get(Score, old.current_score_id) if old and old.current_score_id else None
        )
        unchanged = prior and (
            prior.profile_version,
            prior.prompt_version,
            prior.text_hash,
        ) == (rt.profile_version, pv, signature)
        duplicates = (
            []
            if old
            else [
                x.id
                for x in s.scalars(
                    select(Opportunity).where(Opportunity.duplicate_of.is_(None))
                )
                if same_role(job, x)
            ]
        )
        duplicate = old.duplicate_of if old else next(iter(duplicates), None)
        promote = False
        if duplicate and job.source in {"greenhouse", "ashby", "lever"} and not old:
            primary = s.get(Opportunity, duplicate)
            from jarvis.db.models import Source

            kinds = s.scalars(
                select(Source.kind)
                .join(OpportunitySource)
                .where(OpportunitySource.opportunity_id == duplicate)
            ).all()
            promote = "ats" not in kinds and primary.status == "new"
        if promote:
            duplicate = None
    if duplicate:
        reasons["DUPLICATE"] = f"Duplicate of opportunity {duplicate}"
    fit = None
    suspected = bool(INJECTION.search(job.title + " " + job.description))
    if not unchanged and not reasons and not suspected:
        profile = rt.profile
        summary = {
            "roles": profile.targets.roles,
            "skills": profile.skills.model_dump(),
            "projects": [p.name for p in profile.projects],
            "locations": profile.targets.locations,
            "remote_ok": profile.targets.remote_ok,
        }
        prompt = template("fit_assessment").format(
            profile_summary=json.dumps(summary),
            dismiss_rules=profile.rules.dismiss_if,
            prefer_rules=profile.rules.prefer,
            today=now.date(),
            education=", ".join(
                f"{e.stage}, graduation {e.graduation_year}" for e in profile.education
            ),
            job_text=escape(
                f"{job.title} | {job.company} | {job.location}\n{job.description}"
            ),
        )
        try:
            fit = await asyncio.to_thread(
                rt.llm.complete_json,
                "fit_assessment",
                template("system"),
                prompt,
                FitAssessment,
            )
        except Unavailable:
            pass
    with Session(rt.db) as s, s.begin():
        company = s.scalar(
            select(Company).where(Company.norm_name == normalize_company(job.company))
        )
        if not company:
            company = Company(
                name=job.company, norm_name=normalize_company(job.company)
            )
            s.add(company)
            s.flush()
        company.watchlist = int(watch)
        opp = s.scalar(select(Opportunity).where(Opportunity.canonical_url == job.url))
        new = opp is None
        if new:
            opp = Opportunity(canonical_url=job.url, first_seen_at=stamp)
            s.add(opp)
        opp.last_seen_at = stamp
        if new or not unchanged:
            opp.company_id = company.id
            opp.title, opp.company, opp.location = job.title, job.company, job.location
            opp.description, opp.description_hash = job.description, signature
            opp.fingerprint, opp.duplicate_of = fp, duplicate
            opp.is_remote = int(
                "remote" in (job.location or "").lower()
                or "work from home" in (job.location or "").lower()
            )
            opp.employment_type = job.employment_type
            posted = job.posted_at
            if posted and not posted.tzinfo:
                posted = posted.replace(tzinfo=rt.zone)
            opp.posted_at = posted.astimezone(UTC).isoformat() if posted else None
            opp.deadline_at = end.astimezone(UTC).isoformat() if end else None
            opp.deadline_text = job.deadline_text
            opp.stipend_text, opp.stipend_inr_month = (
                job.stipend_text,
                stipend(job.stipend_text),
            )
            opp.skills_json = json.dumps(found)
            opp.injection_suspected = int(
                bool(INJECTION.search(job.title + " " + job.description))
            )
        s.flush()
        if promote:
            for oid in duplicates[:1]:
                original = s.get(Opportunity, oid)
                original.duplicate_of = opp.id
                if original.notified_at:
                    opp.notified_at = original.notified_at
                s.execute(
                    update(Opportunity)
                    .where(Opportunity.duplicate_of == oid)
                    .values(duplicate_of=opp.id)
                )
                s.execute(
                    update(Notification)
                    .where(
                        Notification.ref_id == oid,
                        Notification.ref_table == "opportunities",
                    )
                    .values(ref_id=opp.id)
                )
        statement = insert(OpportunitySource).values(
            opportunity_id=opp.id,
            source_id=source_id,
            url=job.url,
            source_ref=job.source_id,
            seen_at=stamp,
        )
        s.execute(
            statement.on_conflict_do_update(
                index_elements=["source_id", "url"], set_={"seen_at": stamp}
            )
        )
        if unchanged:
            return new
        days = (end.date() - now.date()).days if end else None
        boosts = rt.cfg.scoring.deadline_boost
        boost = (
            (
                boosts.within_days_3
                if days <= 3
                else boosts.within_days_7
                if days <= 7
                else 0
            )
            if days is not None and end > now
            else 0
        )
        rule = sum(breakdown.values())
        weights = rt.cfg.scoring.weights
        score = max(
            0,
            min(
                100,
                weights.rule * rule + weights.llm * fit.fit_score + boost
                if fit
                else rule,
            ),
        )
        if fit and fit.qualifies == "no":
            reasons["LLM_INELIGIBLE"] = next(
                iter(fit.reasons_against), "Model marked posting ineligible"
            )
        assessment = Score(
            opportunity_id=opp.id,
            profile_version=rt.profile_version,
            prompt_version=pv,
            text_hash=signature,
            rule_score=rule,
            rule_breakdown_json=json.dumps(breakdown),
            llm_score=fit.fit_score if fit else None,
            deadline_boost=boost if fit else 0,
            final_score=score,
            level=level(score, days, rt.cfg.notifications),
            assessment_json=fit.model_dump_json() if fit else None,
            filter_reasons_json=json.dumps(reasons),
            llm_failed=int(not reasons and not fit and not suspected),
            created_at=stamp,
        )
        s.add(assessment)
        s.flush()
        opp.current_score_id, opp.current_score, opp.current_level = (
            assessment.id,
            score,
            assessment.level,
        )
        if opp.status == "new" and reasons:
            transition(
                opp,
                "dismissed",
                " | ".join(f"{k}: {v}" for k, v in reasons.items()),
                "system",
            )
        return new
