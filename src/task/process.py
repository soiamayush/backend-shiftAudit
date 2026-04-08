# src/task/process.py
import asyncio
from sqlalchemy.future import select
from sqlalchemy.exc import NoResultFound

from db.database import get_sync_session
from db.models import Project
from services.analysis_service import analyze_website
from utils.analysis_logging import (
    analysis_log,
    analysis_log_exception,
    ensure_analysis_logging,
)


def process_project_analysis(
    project_id: str, name: str, website: str, gitUrl: str | None = None
):
    """
    RQ task: run the full PSI→Gemini pipeline, then update `project.analysis`
    all at once and mark the project complete (or error).
    """

    ensure_analysis_logging()
    analysis_log(project_id, "RQ task started (website=%r name=%r gitUrl=%r)", website, name, gitUrl)

    # 1) Run the async analysis pipeline outside of the DB session
    try:
        insights = asyncio.run(analyze_website(website, name, gitUrl, project_id=project_id))
        analysis_log(
            project_id,
            "analyze_website finished; %d insight row(s)",
            len(insights) if insights else 0,
        )

    except Exception:
        analysis_log_exception(project_id, "analyze_website failed; marking project error")
        with get_sync_session() as session:
            try:
                proj = session.exec(
                    select(Project).where(Project.id == project_id)
                ).scalar_one()
                proj.status = "error"
                session.add(proj)
                session.commit()
            except NoResultFound:
                pass
        raise

    # 2) Open a purely‑sync session and overwrite the entire analysis list   -- the worker is a separate process - it has no reference to the object from API. 
    with get_sync_session() as session:  
        try:
            proj = session.exec(
                select(Project).where(Project.id == project_id)
            ).scalar_one()
        except NoResultFound:
            analysis_log(project_id, "project row not found in DB; aborting without save")
            return

        proj.analysis = insights
        proj.status = "complete"
        session.add(proj)
        session.commit()

    analysis_log(project_id, "RQ task complete; status=complete saved to DB")
