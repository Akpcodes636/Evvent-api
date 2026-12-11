import asyncio
import time
from contextlib import asynccontextmanager, suppress
from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware

from admin.controller import organizer_router, router as admin_router
from auth.controller import router as auth_router
from booking.controller import cart_router, router as booking_router
from booking.services import reconcile_recent_orders
from checkin.controller import router as checkin_router, staff_events_router, staff_invites_router, tickets_router
from contact.controller import admin_router as admin_messages_router, router as contact_router
from core.config import settings
from core.exceptions import AppError
from event.controller import categories_router, router as event_router
from logger import logger
from utils.uploads import UPLOAD_ROOT
from fastapi.middleware.gzip import GZipMiddleware


async def _reconcile_payments_forever() -> None:
    """Confirm paid orders whose webhook was missed. Needs no Celery worker."""
    while True:
        try:
            await asyncio.to_thread(reconcile_recent_orders)
        except Exception:
            logger.exception("Periodic Paystack check failed")
        await asyncio.sleep(settings.PAYSTACK_RECONCILE_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    reconcile_task = None
    if settings.PAYSTACK_SECRET_KEY and settings.PAYSTACK_RECONCILE_INTERVAL_SECONDS > 0:
        reconcile_task = asyncio.create_task(_reconcile_payments_forever())
    logger.info("Application startup complete")
    yield
    if reconcile_task:
        reconcile_task.cancel()
        with suppress(asyncio.CancelledError):
            await reconcile_task
    logger.info("Application shutdown")


app = FastAPI(
    title="Event Ticketing API",
    description="Backend API for an event ticketing platform",
    version="1.0.0",
    lifespan=lifespan,
)


# GZip compression middleware
app.add_middleware(
    GZipMiddleware,
    minimum_size=1000,
    compresslevel=5,
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://evvnt-ticketer.netlify.app",
        "http://localhost:4200",
        "http://localhost:4300",
        # "https://myevvnt-ng.netlify.app",
        # "https://myevvnt-admin.netlify.app",
        "https://myevvnt-admin.netlify.app/"
        "https://myevvnt.netlify.app"
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s %s -> %s (%.1fms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


UPLOAD_ROOT.mkdir(exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_ROOT), name="uploads")

app.include_router(auth_router)
app.include_router(checkin_router)
app.include_router(tickets_router)
app.include_router(staff_events_router)
app.include_router(staff_invites_router)
app.include_router(event_router)
app.include_router(categories_router)
app.include_router(booking_router)
app.include_router(cart_router)
app.include_router(admin_router)
app.include_router(organizer_router)
app.include_router(contact_router)
app.include_router(admin_messages_router)


@app.get("/")
async def read_root():
    return {
        "message": "Event Ticketing API is running"
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy"
    }


@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
)
async def catch_all(request: Request, path: str):
    return JSONResponse(
        status_code=404,
        content={"message": f"Can't find {path} on this server!"}
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
):
    """
    Override FastAPI's default 422 handler so it never tries to
    JSON-encode raw binary input (e.g. uploaded image bytes), which
    would crash with a UnicodeDecodeError.
    """
    safe_errors = []
    for error in exc.errors():
        entry = {k: v for k, v in error.items() if k not in ("input", "ctx")}

        # Only include input if it's safely serialisable
        raw = error.get("input")
        if isinstance(raw, (str, int, float, bool, type(None), list, dict)):
            entry["input"] = raw

        # ctx can contain Exception objects (e.g. ValueError) — stringify them
        ctx = error.get("ctx")
        if ctx:
            entry["ctx"] = {
                k: str(v) if not isinstance(v, (str, int, float, bool, type(None))) else v
                for k, v in ctx.items()
            }

        safe_errors.append(entry)

    return JSONResponse(
        status_code=422,
        content={"detail": safe_errors},
    )


@app.exception_handler(AppError)
async def app_error_handler(
    request: Request,
    exc: AppError,
):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "fail",
            "message": exc.message,
        },
    )


@app.exception_handler(SQLAlchemyError)
async def database_exception_handler(
    request: Request,
    exc: SQLAlchemyError,
):
    logger.exception("Database error on %s %s: %s", request.method, request.url.path, exc)

    return JSONResponse(
        status_code=500,
        content={
            "status": "error",
            "message": "A database error occurred",
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(
    request: Request,
    exc: Exception,
):
    logger.exception("Unexpected error on %s %s: %s", request.method, request.url.path, exc)

    return JSONResponse(
        status_code=500,
        content={
            "status": "error",
            "message": "Internal server error",
        },
    )