import hashlib
import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Forbidden, NotFound, Unauthorized
from app.database.base import now
from app.database.session import session_scope
from app.models import AuthToken, ProjectMember, User
from app.security.principal import Principal
from app.security.ratelimit import limiter

COOKIE = "bip_session"


def get_db():
    with session_scope() as db:
        yield db


# "function" scope commits before the response is sent, so the next request always sees this one's changes.
Db = Annotated[Session, Depends(get_db, scope="function")]


def token_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def issue_token(db: Session, user_id: str, kind: str, name: str, lifetime: timedelta) -> tuple[str, AuthToken]:
    secret = ("bip_" if kind == "api" else "") + secrets.token_urlsafe(32)
    row = AuthToken(user_id=user_id, kind=kind, name=name, token_hash=token_hash(secret), expires_at=now() + lifetime)
    db.add(row)
    db.flush()
    return secret, row


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy_headers and (forwarded := request.headers.get("x-forwarded-for")):
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def current_principal(request: Request) -> Principal:
    """Uses its own short session, so endpoints that call the network hold no database transaction."""
    header = request.headers.get("authorization", "")
    bearer = header[7:].strip() if header.lower().startswith("bearer ") else ""
    secret = bearer or request.cookies.get(COOKIE, "")
    if not secret:
        raise Unauthorized("Sign in to continue.")
    # SameSite cookies plus a header a cross-site form cannot set.
    if not bearer and request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-bip-request") != "1":
        raise Forbidden("Missing request header.")
    with session_scope() as db:
        row = db.execute(select(AuthToken, User).join(User, User.id == AuthToken.user_id).where(
            AuthToken.token_hash == token_hash(secret), AuthToken.expires_at > now(), User.is_active)).first()
        if row is None or (row[0].kind == "api") != bool(bearer):
            raise Unauthorized("Your session has ended. Sign in again.")
        token, user = row
        limiter.check(f"user:{user.id}", 900, 60)
        if token.last_used_at is None or now() - token.last_used_at > timedelta(minutes=5):
            token.last_used_at = now()
        memberships = {m.project_id: m.role for m in db.scalars(select(ProjectMember).where(ProjectMember.user_id == user.id))}
        return Principal("api_token" if bearer else "user", user.id, user.name, user.role == "admin", memberships)


Me = Annotated[Principal, Depends(current_principal)]


def admin(me: Me) -> Principal:
    if not me.is_admin:
        raise Forbidden("Only an administrator can do this.")
    me.require_human("Administration")
    return me


Admin = Annotated[Principal, Depends(admin)]


def project_access(permission: str):
    def check(project_id: str, me: Me) -> Principal:
        # Someone else's project is indistinguishable from one that does not exist.
        if not me.can(project_id, "read"):
            raise NotFound("Project not found")
        if not me.can(project_id, permission):
            raise Forbidden("Your role on this project does not allow this.")
        return me

    return Depends(check)


Reader = Annotated[Principal, project_access("read")]
Writer = Annotated[Principal, project_access("write")]
Submitter = Annotated[Principal, project_access("submit")]
Runner = Annotated[Principal, project_access("run_agents")]
Approver = Annotated[Principal, project_access("approve")]
Owner = Annotated[Principal, project_access("manage")]
