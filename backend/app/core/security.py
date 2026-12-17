"""密码、访问令牌及员工开户 CLI。"""

import argparse
import warnings
from datetime import UTC, datetime, timedelta
from getpass import GetPassWarning, getpass

import jwt
from pwdlib import PasswordHash

passwords = PasswordHash.recommended()


def _secret() -> str:
    from app.core.config import settings

    if not settings.jwt_secret.strip():
        raise RuntimeError("请配置 JWT_SECRET")
    return settings.jwt_secret


def create_access_token(user_id: int) -> str:
    expires = datetime.now(UTC) + timedelta(minutes=30)
    return jwt.encode(
        {"sub": str(user_id), "exp": expires}, _secret(), algorithm="HS256"
    )


def decode_access_token(token: str) -> int:
    claims = jwt.decode(
        token, _secret(), algorithms=["HS256"], options={"require": ["sub", "exp"]}
    )
    subject = claims["sub"]
    if not subject.isascii() or not subject.isdecimal() or len(subject) > 19:
        raise jwt.InvalidTokenError("Invalid subject")
    user_id = int(subject)
    if not 0 < user_id < 2**63:
        raise jwt.InvalidTokenError("Invalid subject")
    return user_id


def main() -> None:
    parser = argparse.ArgumentParser(description="新建员工账号")
    parser.add_argument("username", type=str.strip)
    parser.add_argument("--can-upload", action="store_true", help="允许上传知识库文档")
    args = parser.parse_args()
    if not 1 <= len(args.username) <= 128:
        parser.error("用户名长度应为 1–128 个字符")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        password = getpass("密码: ")
        if not 12 <= len(password) <= 1024 or not password.strip():
            parser.error("密码长度应为 12–1024 个字符，且不能全为空白")
        if password != getpass("确认密码: "):
            parser.error("两次密码不一致")

    from app.core.db import connect

    password_hash = passwords.hash(password)
    with connect() as conn:
        row = conn.execute(
            """INSERT INTO users (username, password_hash, can_upload)
               VALUES (%s, %s, %s) ON CONFLICT (username) DO NOTHING
               RETURNING user_id""",
            (args.username, password_hash, args.can_upload),
        ).fetchone()
    if not row:
        parser.error("用户名已存在")
    print(f"已创建员工账号，user_id={row['user_id']}")


if __name__ == "__main__":
    main()
