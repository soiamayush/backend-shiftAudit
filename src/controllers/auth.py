import os
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from schemas.auth import (
    LoginRequest,
    LoginResponse,
    MeResponse,
    SignupRequest,
    SignupResponse,
)
from services.auth import signup_service, login_service
from db.database import get_session
from db.models import User
from utils.jwt_bearer import get_current_user
from utils.jwt import create_access_token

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


async def _google_signin(credential: str, session: AsyncSession) -> dict:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GOOGLE_CLIENT_ID is not set on server",
        )

    try:
        idinfo = google_id_token.verify_oauth2_token(
            credential, google_requests.Request(), audience=client_id
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google credential",
        )

    email = idinfo.get("email")
    if not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google credential missing email",
        )

    name = idinfo.get("name")
    picture = idinfo.get("picture")
    email_verified = bool(idinfo.get("email_verified"))

    stmt = select(User).where(User.email == email)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if not user:
        user = User(
            email=email,
            name=name,
            image=picture,
            email_verified=datetime.utcnow() if email_verified else None,
            hashed_password=None,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    else:
        changed = False
        if name and not user.name:
            user.name = name
            changed = True
        if picture and not user.image:
            user.image = picture
            changed = True
        if email_verified and not user.email_verified:
            user.email_verified = datetime.utcnow()
            changed = True
        if changed:
            session.add(user)
            await session.commit()
            await session.refresh(user)

    token = create_access_token({"user_id": user.id})
    return {"token": token}


@router.post("/google")
async def google_auth(
    payload: dict,
    session: AsyncSession = Depends(get_session),
):
    credential = payload.get("credential")
    if not credential:
        raise HTTPException(status_code=400, detail="credential is required")
    return await _google_signin(credential, session)


@api_auth_router.post("/google")
async def google_auth_api_prefix(
    payload: dict,
    session: AsyncSession = Depends(get_session),
):
    credential = payload.get("credential")
    if not credential:
        raise HTTPException(status_code=400, detail="credential is required")
    return await _google_signin(credential, session)
