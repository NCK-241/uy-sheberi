import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from .api import router as api_router
from .auth import current_user
from .database import SessionLocal, engine, initialize_schema
from .models import User
from .security import secret_key, secure_cookies
from .seed import seed_catalog, seed_demo
from .staff import router as staff_router
from .views import render
from .web import router as web_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_schema()
    with SessionLocal() as db:
        seed_catalog(db)
        if os.environ.get("UY_SHEBERI_DEMO") == "1":
            seed_demo(db)
    yield
    engine.dispose()


app = FastAPI(
    title="Үй Шебері API",
    summary="Тұрмыстық техниканы жөндеуге өтінім беру жүйесі",
    version="1.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=secret_key(),
    session_cookie="uy_sheberi_session",
    max_age=7 * 24 * 60 * 60,
    same_site="lax",
    https_only=secure_cookies(),
)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(web_router)
app.include_router(staff_router)
app.include_router(api_router)


@app.get("/health", include_in_schema=False)
def health():
    return {"app": "uy-sheberi", "demo": os.environ.get("UY_SHEBERI_DEMO") == "1"}


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code in {301, 302, 303, 307, 308} and exc.headers and exc.headers.get("Location"):
        return RedirectResponse(exc.headers["Location"], status_code=exc.status_code)
    if request.url.path.startswith("/api/") or request.url.path == "/openapi.json":
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    headings = {
        400: "Сұранысты тексеріңіз",
        403: "Қолжетімсіз",
        404: "Бет табылмады",
        405: "Әрекет қолжетімсіз",
        422: "Деректерді тексеріңіз",
    }
    default = {
        400: "Бетті жаңартып, әрекетті қайталаңыз.",
        403: "Бұл бетке кіруге рұқсат жоқ.",
        404: "Сілтемені тексеріңіз немесе басты бетке өтіңіз.",
        405: "Әрекетті сайттағы тиісті беттен орындаңыз.",
        422: "Өрістерді тексеріп, қайта жіберіңіз.",
    }
    raw = str(exc.detail)
    return render(
        request, "error.html", status_code=exc.status_code,
        heading=headings.get(exc.status_code, "Сұраныс орындалмады"),
        message=raw if any(ord(character) > 127 for character in raw) else default.get(
            exc.status_code, "Кейінірек қайталап көріңіз."
        ),
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith("/api/"):
        return render(
            request, "error.html", status_code=422, heading="Деректерді тексеріңіз",
            message="Мекенжайдағы немесе нысандағы деректерді тексеріңіз.",
        )
    issues = []
    for err in exc.errors():
        message = str(err["msg"]).removeprefix("Value error, ")
        issues.append({
            "loc": err["loc"],
            "msg": message if any(ord(character) > 127 for character in message) else "Өрістің мәнін және пішімін тексеріңіз.",
            "type": err["type"],
        })
    return JSONResponse({"detail": issues}, status_code=422)


def docs_permission(request: Request, user: User | None):
    if not user:
        return RedirectResponse("/login", status_code=303)
    if user.role != "admin":
        return render(
            request, "error.html", user, 403,
            heading="Әкімші бөлімі", message="API құжаттамасын әкімші аша алады.",
        )
    return None


@app.get("/docs", include_in_schema=False)
def swagger(request: Request, user: User | None = Depends(current_user)):
    denied = docs_permission(request, user)
    if denied is not None:
        return denied
    response = get_swagger_ui_html(
        openapi_url="/openapi.json", title="Үй Шебері – Swagger UI",
        oauth2_redirect_url="/docs/oauth2-redirect",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/docs/oauth2-redirect", include_in_schema=False)
def swagger_redirect(request: Request, user: User | None = Depends(current_user)):
    denied = docs_permission(request, user)
    return denied if denied is not None else get_swagger_ui_oauth2_redirect_html()


@app.get("/redoc", include_in_schema=False)
def redoc(request: Request, user: User | None = Depends(current_user)):
    denied = docs_permission(request, user)
    if denied is not None:
        return denied
    response = get_redoc_html(openapi_url="/openapi.json", title="Үй Шебері – ReDoc")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/openapi.json", include_in_schema=False)
def open_api(user: User | None = Depends(current_user)):
    headers = {"Cache-Control": "no-store"}
    if not user or user.role != "admin":
        return JSONResponse({"detail": "API құжаттамасын әкімші аша алады."}, status_code=403, headers=headers)
    return JSONResponse(app.openapi(), headers=headers)
