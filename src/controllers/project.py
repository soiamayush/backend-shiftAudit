from typing import List
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select


from schemas.project import CreateProjectRequest, ProjectResponse  
from services.project import (
    create_project_service,
    get_all_projects_service,
    get_project_details_service,
    delete_project_service,
)
from db.models import Project as ProjectModel
from task.process import process_project_analysis
from utils.analysis_logging import ANALYSIS_LOG_PATH
from utils.jwt_bearer import get_current_user
from db.database import get_session
import os

from schemas.auto_pr import AutoPullRequestRequest
from services.auto_pr.github_api import normalize_github_token
from utils.chroma_client import chroma_collection_key


def _get_analysis_queue():
    """
    Lazily build the RQ queue.
    This keeps module import working on Windows environments where RQ's fork-based
    scheduler can raise during import.
    """
    try:
        from redis import Redis
        from rq import Queue
    except Exception as e:  # pragma: no cover
        raise HTTPException(
            status_code=500,
            detail=(
                "Background queue unavailable in this environment. "
                f"Failed to import Redis/RQ: {type(e).__name__}: {e}"
            ),
        )

    redis_conn = Redis(
        host=os.getenv("REDIS_HOST", "redis"),
        port=int(os.getenv("REDIS_PORT", 6379)),
    )
    return Queue("analysis", connection=redis_conn)

router = APIRouter(prefix="/project", tags=["project"])


@router.post("/create", response_model=ProjectResponse)
async def create_project(
    payload: CreateProjectRequest,
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user), # depends -  handle clean up, and async generators like DB session , it also caches the result within a request
):
    # 1️⃣ create the DB record
    project = await create_project_service(payload, user_data["userId"], session)
    
    q = _get_analysis_queue()
    from rq import Retry
    job = q.enqueue( # it passes to the RQ job, 
        process_project_analysis,   # reference of our function 
        args=(project.id, project.name, project.website, payload.gitUrl),
        retry=Retry(max=3, interval=[5, 10, 20]),
        job_timeout="600s",
    )
    print(
        f"[sitesync] enqueued analysis job id={job.id} project_id={project.id}\n"
        f"  → Pipeline does NOT run in this terminal. Start worker: ./run-rq-worker.sh\n"
        f"  → Follow logs: tail -f {ANALYSIS_LOG_PATH}",
        flush=True,
    )

    # # 2️⃣ immediately fire off your route extractor
    # routes = await extract_all_routes(project.website)
    # # print to your logs so you can see it in `docker-compose logs`:
    # print(f"[route-extractor] for {project.website} → {routes}")

    # 3️⃣ return the newly created project as before    
    return project


@router.get("/list", response_model=List[ProjectResponse])
async def list_projects(
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user),
):
    return await get_all_projects_service(user_data["userId"], session)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project_details(
    project_id: str,
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user),
):
    proj = await get_project_details_service(
        project_id, user_data["userId"], session
    )
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    return proj


@router.delete("/{project_id}")
async def delete_project(
    project_id: str,
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user),
):
    try:
        await delete_project_service(project_id, user_data["userId"], session)
        return {"success": True}
    except ValueError:
        raise HTTPException(status_code=404, detail="Project not found")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Not authorized")



@router.post("/rerun")
async def rerun_analysis(
    projectId: str = Query(..., description="ID of the project to re-run analysis"),
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user),
):
    # 1️⃣ Verify project exists and belongs to this user
    stmt = select(ProjectModel).where(
        ProjectModel.id == projectId,
        ProjectModel.user_id == user_data["userId"],
    )
    
    result = await session.execute(stmt)
    proj: ProjectModel | None = result.scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    # 2️⃣ Mark pending and clear old analysis so GET /project/:id does not show stale
    #    "Internal error" / N/A while the new worker job is still running (PSI + LLM).
    proj.status = "pending"
    proj.analysis = []
    session.add(proj)
    await session.commit()

    q = _get_analysis_queue()
    from rq import Retry
    job = q.enqueue(
        process_project_analysis,
        args=(proj.id, proj.name, proj.website, proj.git_url),
        retry=Retry(max=3, interval=[5, 10, 20]),
        job_timeout="600s",
    )
    print(
        f"[sitesync] enqueued analysis job id={job.id} project_id={proj.id} (re-run)\n"
        f"  → Pipeline runs in RQ worker, not here. Start: ./run-rq-worker.sh\n"
        f"  → Follow logs: tail -f {ANALYSIS_LOG_PATH}",
        flush=True,
    )

    return {"message": "Re-run analysis initiated"}


@router.post("/auto-pr")
async def auto_pull_request(
    payload: AutoPullRequestRequest,
    session: AsyncSession = Depends(get_session),
    user_data: dict = Depends(get_current_user),
):
    """
    Detect issue (via PageSpeed for a specific route), generate a minimal fix, and open a GitHub PR.
    Requires the project to have a GitHub `gitUrl` and for the repo to have been indexed (Chroma).
    """
    from schemas.auto_pr import AutoPullRequestResponse
    from services.auto_pr.auto_pr_service import create_auto_pr

    # Load project and authorize
    stmt = select(ProjectModel).where(
        ProjectModel.id == payload.projectId,
        ProjectModel.user_id == user_data["userId"],
    )
    result = await session.execute(stmt)
    proj: ProjectModel | None = result.scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    if not proj.git_url:
        raise HTTPException(status_code=400, detail="Project has no gitUrl configured")

    body_token = normalize_github_token(payload.githubToken or "")
    env_token = normalize_github_token(os.getenv("GITHUB_TOKEN") or "")

    if not payload.dryRun:
        if not (body_token or env_token):
            raise HTTPException(
                status_code=400,
                detail="A GitHub token is required to open a PR: paste a personal access token in the modal, or set GITHUB_TOKEN on the server.",
            )

    chroma_key = chroma_collection_key(proj.name, proj.id)

    try:
        res = await create_auto_pr(
            website_route_url=payload.route,
            project_name=chroma_key,
            git_url=proj.git_url,
            metric=payload.metric,
            base_branch=payload.baseBranch,
            dry_run=payload.dryRun,
            github_token=body_token or None,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return AutoPullRequestResponse(
        dryRun=payload.dryRun,
        title=res.title,
        branch=res.branch,
        prUrl=res.pr_url,
        diff=res.diff,
        changedFiles=res.changed_files,
    )
