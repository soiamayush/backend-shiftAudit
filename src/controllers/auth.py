from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from schemas.auth import SignupRequest, LoginRequest, SignupResponse, LoginResponse, MeResponse
from services.auth import signup_service, login_service
from db.database import get_session
from db.models import User
from utils.jwt_bearer import get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])
# Same paths as many reverse proxies / frontends expect (e.g. /api/auth/*)
api_auth_router = APIRouter(prefix="/api/auth", tags=["auth"])


async def _me_response(
    current: dict,
    session: AsyncSession,
) -> MeResponse:
    user_id = current["userId"]
    stmt = select(User).where(User.id == user_id)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return MeResponse(user_id=user.id, email=user.email, name=user.name)


@router.post("/signup", response_model=SignupResponse)
async def signup(
    payload: SignupRequest,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await signup_service(payload, session)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await login_service(payload, session)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))


@router.get("/me", response_model=MeResponse)
async def me(
    current: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await _me_response(current, session)


@api_auth_router.get("/me", response_model=MeResponse)
async def me_api_prefix(
    current: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await _me_response(current, session)
