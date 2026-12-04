import threading
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import admin, assistant, auth, projects
from app.core.config import get_settings
from app.core.errors import DomainError
from app.core.logging import configure_logging
from app.database.migrate import upgrade
from app.database.session import session_scope
from app.workers.worker import Worker

CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    settings = get_settings()
    if settings.is_production and not settings.encryption_key:
        raise RuntimeError("BIP_ENCRYPTION_KEY is required in production")
    upgrade()
    worker, thread = None, None
    if settings.embedded_worker:
        worker = Worker()
        thread = threading.Thread(target=worker.run_forever, daemon=True, name="worker")
        thread.start()
    yield
    if worker and thread:
        worker.stop_event.set()
        thread.join(timeout=5)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="BA Intelligence Platform API", version="0.1.0", lifespan=lifespan,
                  docs_url=None if settings.is_production else "/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["content-type", "authorization", "x-bip-request"])

    @app.middleware("http")
    async def protect(request: Request, call_next):
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > (settings.max_upload_mb + 2) * 1024 * 1024:
            return JSONResponse({"error": {"code": "too_large", "message": "The request is too large."}}, status_code=413)
        if "chunked" in request.headers.get("transfer-encoding", "").lower():
            return JSONResponse({"error": {"code": "length_required", "message": "Send a Content-Length header."}}, status_code=411)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if not request.url.path.startswith("/api/docs"):
            response.headers.setdefault("Content-Security-Policy", CSP)
        if settings.cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError):
        headers = {"Retry-After": str(exc.details["retry_after"])} if "retry_after" in exc.details else None
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, "details": exc.details}}, status_code=exc.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError):
        # Input values are left out: they may contain passwords or keys.
        errors = [{"field": ".".join(str(x) for x in e["loc"][1:]), "problem": e["msg"]} for e in exc.errors()]
        first = errors[0] if errors else {"field": "", "problem": "Invalid request"}
        return JSONResponse({"error": {"code": "invalid", "message": f"{first['field']}: {first['problem']}".strip(": "), "details": {"errors": errors}}},
                            status_code=422)

    api = APIRouter(prefix="/api/v1")
    for module in (auth, projects, assistant, admin):
        api.include_router(module.router)

    @api.get("/health", tags=["system"])
    def health() -> dict:
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(api)

    dist = settings.frontend_dist
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"error": {"code": "not_found", "message": "Not found"}}, status_code=404)
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
