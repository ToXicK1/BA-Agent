from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.api.deps import COOKIE, Admin, Db, Me, client_ip, issue_token, token_hash
from app.core.config import get_settings
from app.core.errors import Conflict, Invalid, NotFound, Unauthorized
from app.database.base import now
from app.models import AuthToken, User
from app.security.passwords import hash_password, verify_password
from app.security.principal import Principal
from app.security.ratelimit import limiter
from app.services.audit import audit

router = APIRouter(tags=["auth"])
EMAIL = r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$"


class Credentials(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=320)
    password: str = Field(max_length=200)


class NewUser(Credentials):
    name: str = Field(min_length=1, max_length=200)
    role: str = Field("member", pattern="^(admin|member)$")


class UserChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    role: str | None = Field(None, pattern="^(admin|member)$")
    is_active: bool | None = None
    password: str | None = Field(None, max_length=200)


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    days: int = Field(90, ge=1, le=365)


def user_dict(u: User) -> dict[str, Any]:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active, "preferences": u.preferences,
            "created_at": u.created_at.isoformat()}


def _sign_in(db, response: Response, user: User) -> dict:
    hours = get_settings().session_hours
    secret, _ = issue_token(db, user.id, "session", "browser", timedelta(hours=hours))
    response.set_cookie(COOKIE, secret, max_age=hours * 3600, httponly=True, samesite="strict", secure=get_settings().cookie_secure, path="/")
    return user_dict(user)


@router.get("/auth/status")
def status(db: Db) -> dict:
    return {"needs_setup": db.scalar(select(func.count()).select_from(User)) == 0}


@router.post("/auth/setup", status_code=201)
def setup(body: NewUser, request: Request, response: Response, db: Db) -> dict:
    """Creates the first administrator. Closed as soon as one user exists."""
    limiter.check(f"setup:{client_ip(request)}", 10, 60)
    if db.scalar(select(func.count()).select_from(User)):
        raise Conflict("Setup is already complete. Sign in.")
    user = User(email=body.email.lower(), name=body.name.strip(), password_hash=hash_password(body.password), role="admin", preferences={"coach": True})
    db.add(user)
    db.flush()
    audit(db, Principal("user", user.id, user.name), "user.setup", entity_type="user", entity_id=user.id, summary=user.email)
    return _sign_in(db, response, user)


@router.post("/auth/login")
def login(body: Credentials, request: Request, response: Response, db: Db) -> dict:
    limiter.check(f"login:{client_ip(request)}", 10, 60)
    limiter.check(f"login:{body.email.lower()}", 10, 300)
    user = db.scalar(select(User).where(User.email == body.email.lower(), User.is_active))
    if not verify_password(user.password_hash if user else None, body.password):
        raise Unauthorized("The email or password is not correct.")
    db.execute(delete(AuthToken).where(AuthToken.expires_at < now()))
    audit(db, Principal("user", user.id, user.name), "user.login", entity_type="user", entity_id=user.id)
    return _sign_in(db, response, user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Db, me: Me) -> None:
    db.execute(delete(AuthToken).where(AuthToken.token_hash == token_hash(request.cookies.get(COOKIE, ""))))
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me")
def whoami(db: Db, me: Me) -> dict:
    return {**user_dict(db.get(User, me.id)), "projects": me.memberships}


@router.patch("/auth/preferences")
def preferences(body: dict[str, bool | str], db: Db, me: Me) -> dict:
    unknown = set(body) - {"coach", "theme"}
    if unknown:
        raise Invalid(f"Unknown preference: {', '.join(sorted(unknown))}")
    user = db.get(User, me.id)
    user.preferences = {**(user.preferences or {}), **body}
    return user_dict(user)


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, request: Request, db: Db, me: Me) -> None:
    me.require_human("Changing a password")
    limiter.check(f"password:{me.id}", 10, 300)
    user = db.get(User, me.id)
    if not verify_password(user.password_hash, body.current):
        raise Invalid("The current password is not correct.")
    user.password_hash = hash_password(body.new)
    db.execute(delete(AuthToken).where(AuthToken.user_id == me.id, AuthToken.token_hash != token_hash(request.cookies.get(COOKIE, ""))))
    audit(db, me, "user.password_changed", entity_type="user", entity_id=me.id)


@router.get("/auth/tokens")
def tokens(db: Db, me: Me) -> list[dict]:
    rows = db.scalars(select(AuthToken).where(AuthToken.user_id == me.id, AuthToken.kind == "api").order_by(AuthToken.created_at.desc()))
    return [{"id": t.id, "name": t.name, "created_at": t.created_at.isoformat(), "expires_at": t.expires_at.isoformat(),
             "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None} for t in rows]


@router.post("/auth/tokens", status_code=201)
def create_token(body: TokenIn, db: Db, me: Me) -> dict:
    me.require_human("Creating an API token")
    secret, row = issue_token(db, me.id, "api", body.name, timedelta(days=body.days))
    audit(db, me, "token.created", entity_type="auth_token", entity_id=row.id, summary=body.name)
    return {"id": row.id, "token": secret, "note": "Copy it now. It is not shown again."}


@router.delete("/auth/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, db: Db, me: Me) -> None:
    row = db.get(AuthToken, token_id)
    if row is None or row.user_id != me.id or row.kind != "api":
        raise NotFound("Token not found")
    db.delete(row)
    audit(db, me, "token.revoked", entity_type="auth_token", entity_id=token_id, summary=row.name)


@router.get("/users")
def users(db: Db, me: Admin) -> list[dict]:
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.created_at))]


@router.post("/users", status_code=201)
def add_user(body: NewUser, db: Db, me: Admin) -> dict:
    if db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise Conflict("A user with this email exists.")
    user = User(email=body.email.lower(), name=body.name.strip(), password_hash=hash_password(body.password), role=body.role, preferences={"coach": True})
    db.add(user)
    db.flush()
    audit(db, me, "user.created", entity_type="user", entity_id=user.id, summary=user.email)
    return user_dict(user)


@router.patch("/users/{user_id}")
def change_user(user_id: str, body: UserChange, db: Db, me: Admin) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    if user_id == me.id and (body.is_active is False or body.role == "member"):
        raise Conflict("You cannot remove your own administrator access.")
    changes = body.model_dump(exclude_none=True)
    if password := changes.pop("password", None):
        user.password_hash = hash_password(password)
    for k, v in changes.items():
        setattr(user, k, v)
    if password or body.is_active is False:
        db.execute(delete(AuthToken).where(AuthToken.user_id == user_id))
    audit(db, me, "user.updated", entity_type="user", entity_id=user_id, summary=", ".join([*changes, *(["password"] if password else [])]))
    return user_dict(user)
