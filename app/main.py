import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import router
from app.config import settings
from app.ingest.extract import IngestionError

app = FastAPI(title="IntelliAssist AI")
app.include_router(router)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
app.mount("/web", StaticFiles(directory=WEB_DIR), name="web")


@app.get("/")
def frontend() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.middleware("http")
async def session_cookie(request: Request, call_next):
    session_id = request.cookies.get("intelliassist_session")
    if not session_id or len(session_id) > 128:
        session_id = secrets.token_urlsafe(32)
    request.state.session_id = session_id
    response = await call_next(request)
    response.set_cookie(
        "intelliassist_session",
        session_id,
        httponly=True,
        samesite="lax",
        secure=settings.environment.lower() == "production",
    )
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": f"http_{error.status_code}", "message": str(error.detail)}},
        status_code=error.status_code,
    )


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "invalid_request", "message": "Request data is invalid."}},
        status_code=422,
    )


@app.exception_handler(IngestionError)
async def ingestion_error(_: Request, error: IngestionError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "invalid_document", "message": str(error)}},
        status_code=400,
    )


@app.exception_handler(Exception)
async def unexpected_error(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": "internal_error",
                "message": "The request could not be completed.",
            }
        },
        status_code=500,
    )
