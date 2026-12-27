import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import get_embedder, key_problem, router
from app.auth import authenticate
from app.config import settings
from app.ingest.extract import IngestionError
from app.llm.gemini import GeminiError


@asynccontextmanager
async def lifespan(app: FastAPI):
    with ConnectionPool(
        settings.database_url,
        min_size=2,
        max_size=4,
        kwargs=dict(autocommit=True, sslmode="require", connect_timeout=10),
    ) as pool:
        app.state.pool = pool
        get_embedder()
        yield


app = FastAPI(title="IntelliAssist AI", lifespan=lifespan)
app.include_router(router, dependencies=[Depends(authenticate)])
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
mimetypes.add_type("image/webp", ".webp")
app.mount("/web", StaticFiles(directory=WEB_DIR), name="web")


@app.get("/")
def frontend() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def config() -> dict[str, str]:
    if not settings.supabase_publishable_key.startswith("sb_publishable_"):
        raise StarletteHTTPException(503, "Account configuration is unavailable.")
    return {
        "url": settings.supabase_url,
        "publishableKey": settings.supabase_publishable_key,
    }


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


@app.exception_handler(GeminiError)
async def key_error(request: Request, error: GeminiError) -> JSONResponse:
    return JSONResponse(
        {"error": key_problem(request, error)},
        status_code=429 if str(error) == "quota" else 502,
    )
