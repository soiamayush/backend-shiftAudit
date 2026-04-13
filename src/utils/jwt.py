import os
import jwt
from datetime import datetime, timedelta

SECRET = os.getenv("JWT_SECRET", "change-me")
ALGORITHM = "HS256"
# Default 2 days; override with JWT_EXPIRE_DAYS (e.g. "2" or "7")
ACCESS_TOKEN_EXPIRE_DAYS = float(os.getenv("JWT_EXPIRE_DAYS", "2"))


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET, algorithm=ALGORITHM)

def verify_token(token: str) -> dict:
    return jwt.decode(token, SECRET, algorithms=[ALGORITHM])
