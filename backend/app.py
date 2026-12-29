"""The web app: the API under /api, and the built React app everywhere else."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from . import admin, auth, db, matches, players, review, watch

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


class ReactApp(StaticFiles):
    """Serves built files, and index.html for client-side routes such as /match/ABC123."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as error:
            if error.status_code != 404 or path.startswith("assets"):
                raise
            path = "index.html"
            response = await super().get_response(path, scope)
        # Files in /assets have a content hash in their name. The rest must be rechecked.
        hashed = path.startswith("assets")
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if hashed else "no-cache"
        return response


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    matches.resume_all()
    yield
    await matches.stop_all()


app = FastAPI(title="Random Chess", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
app.include_router(auth.router)
app.include_router(matches.router)
app.include_router(players.router)
app.include_router(watch.router)
app.include_router(review.router)
app.include_router(admin.router)


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def unknown_api_route(path: str) -> None:
    raise HTTPException(404, "Not found.")


app.mount("/", ReactApp(directory=DIST, html=True, check_dir=False))
