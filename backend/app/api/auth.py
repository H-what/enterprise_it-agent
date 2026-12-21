"""员工登录和请求身份校验。"""

import secrets
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, SecretStr

from app.core.security import create_access_token, decode_access_token, passwords

router = APIRouter(prefix="/auth")
_bearer = HTTPBearer(auto_error=False)
# 未知用户也执行一次密码验证。
_dummy_hash = passwords.hash(secrets.token_urlsafe(32))


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")
    password: SecretStr = Field(min_length=1, max_length=1024)


def _unauthorized() -> HTTPException:
    return HTTPException(401, "认证失败", headers={"WWW-Authenticate": "Bearer"})


@router.post("/login")
def login(body: Login) -> dict:
    from app.core.db import connect

    with connect() as conn:
        row = conn.execute(
            """SELECT user_id, username, can_upload, role, password_hash
               FROM users WHERE username = %s AND is_active""",
            (body.username.strip(),),
        ).fetchone()
    stored_hash = row.pop("password_hash") if row else _dummy_hash
    if not passwords.verify(body.password.get_secret_value(), stored_hash) or not row:
        raise _unauthorized()
    return {
        "access_token": create_access_token(row["user_id"]),
        "token_type": "bearer",
        "user": row,
    }


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if not credentials:
        raise _unauthorized()
    try:
        user_id = decode_access_token(credentials.credentials)
    except jwt.InvalidTokenError:
        raise _unauthorized() from None

    from app.core.db import connect

    with connect() as conn:
        user = conn.execute(
            """SELECT user_id, username, can_upload, role FROM users
               WHERE user_id = %s AND is_active""",
            (user_id,),
        ).fetchone()
    if not user:
        raise _unauthorized()
    return user


CurrentUser = Annotated[dict, Depends(current_user)]


@router.get("/me")
def me(user: CurrentUser) -> dict:
    return user
