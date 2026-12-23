"""The FastAPI app. Same entry as the document agent: `python app.py` serves on :8080."""
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from src.services.terms_reader import pdf_text

from .routes import STATIC, router

# The page loads only its own files and calls only its own API; it may not be framed.
CSP = ("default-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


@asynccontextmanager
async def lifespan(app: FastAPI):
    warm = asyncio.create_task(asyncio.to_thread(pdf_text.warm_up))      # start the PDF workers without delaying startup
    yield
    warm.cancel()
    pdf_text.shutdown()


def create_app() -> FastAPI:
    # FUND_NAV_DOCS=0 switches the Swagger page off (it loads scripts from a CDN, which the page itself never does)
    docs = "/docs" if os.environ.get("FUND_NAV_DOCS", "1") == "1" else None
    app = FastAPI(title="Fund NAV Agent", version="0.4.0", docs_url=docs, redoc_url=None, lifespan=lifespan, openapi_url="/openapi.json" if docs else None)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith(("/docs", "/openapi")):      # Swagger needs its own scripts
            response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
