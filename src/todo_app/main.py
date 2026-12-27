import hashlib
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from . import db
from .auth import Auth, AuthUnavailable, is_own_page

STATIC = Path(__file__).parent / "static"
MAX_BODY = 2_000_000  # room for a full batch from store.js, with the longest notes
MAX_OPS = 500

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".png": "image/png",
}

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def error(status, message):
    return JSONResponse({"error": message}, status_code=status)


def create_app(db_path, auth: Auth) -> FastAPI:
    db.init(db_path)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    files = {f.name: f for f in sorted(STATIC.iterdir()) if f.suffix in TYPES}
    digest = hashlib.sha256()
    for f in files.values():
        digest.update(f.name.encode() + f.read_bytes())
    # A new version makes installed apps fetch all files again, together.
    worker = files["sw.js"].read_text().replace("__VERSION__", digest.hexdigest()[:16])

    @app.middleware("http")
    async def guard(request: Request, call_next):
        try:
            allowed = request.url.path == "/healthz" or await run_in_threadpool(
                auth.allows, request
            )
        except AuthUnavailable:
            allowed = None
        if request.url.path == "/healthz":
            response = Response("ok")
        elif allowed is None:
            response = error(503, "Can't check the login right now")
        elif not allowed:
            response = error(403, "This account does not have access")
        elif request.method not in ("GET", "HEAD") and not is_own_page(request):
            response = error(403, "Request from another website")
        else:
            response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.post("/api/sync")
    async def sync(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return error(413, "Too much data")
        try:
            data = json.loads(body)
            epoch, since, ops = data["epoch"], data["since"], data["ops"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return error(400, "Invalid request")
        if type(since) is not int or since < 0 or not isinstance(ops, list):
            return error(400, "Invalid request")
        if len(ops) > MAX_OPS:
            return error(413, "Too many changes")
        return JSONResponse(await run_in_threadpool(db.sync, db_path, epoch, since, ops))

    @app.get("/")
    async def index():
        return FileResponse(files["index.html"], media_type=TYPES[".html"])

    @app.get("/sw.js")
    async def service_worker():
        return Response(worker, media_type=TYPES[".js"])

    @app.get("/login")
    async def login():
        # The installed app opens from its own copy, so Cloudflare never gets to
        # show its login. This address is never stored, so it always does.
        return RedirectResponse("/", status_code=303)

    @app.get("/{name}")
    async def static(name: str):
        if name not in files:
            return error(404, "Not found")
        return FileResponse(files[name], media_type=TYPES[files[name].suffix])

    return app
