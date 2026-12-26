"""FastAPI application entry point for DoorbellCentral."""

from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import AsyncIterator, Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.internal import router as internal_router
from app.api.mobile import router as mobile_router
from app.config import Settings
from app.db import Database
from app.fsm import CallCoordinator
from app.gate_hub import GateConnectionHub
from app.push import UnifiedPushDispatcher
from app.webrtc import LiveKitService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


def create_app(
    settings: Optional[Settings] = None,
    *,
    seed_defaults: bool = True,
    push_dispatcher: Optional[UnifiedPushDispatcher] = None,
) -> FastAPI:
    """Application factory enabling clean isolated test instances and production startup."""
    cfg = settings or Settings()

    @asynccontextmanager
    async def lifespan(app_internal: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.database_path)
        await db.connect(cfg, seed_defaults=seed_defaults)

        push = push_dispatcher or UnifiedPushDispatcher()
        await push.start()

        gate_hub = GateConnectionHub()
        livekit = LiveKitService(
            api_key=cfg.livekit_api_key,
            api_secret=cfg.livekit_api_secret,
            ws_url=cfg.effective_livekit_ws_url,
        )
        coordinator = CallCoordinator(
            settings=cfg,
            db=db,
            gate_hub=gate_hub,
            push=push,
            livekit=livekit,
        )
        await coordinator.start()

        app_internal.state.settings = cfg
        app_internal.state.db = db
        app_internal.state.push = push
        app_internal.state.gate_hub = gate_hub
        app_internal.state.livekit = livekit
        app_internal.state.coordinator = coordinator

        try:
            yield
        finally:
            await coordinator.stop()
            await push.close()
            await db.close()

    fastAPI_app = FastAPI(
        title="DoorbellCentral",
        version="2.1.0",
        lifespan=lifespan,
    )

    @fastAPI_app.get("/healthz", tags=["health"])
    async def healthcheck() -> dict[str, str]:
        """Lightweight liveness probe used by container orchestrators and diagnostics."""
        return {"status": "ok"}

    fastAPI_app.include_router(internal_router)
    fastAPI_app.include_router(mobile_router)
    fastAPI_app.include_router(admin_router)

    static_root = Path(cfg.static_dir).resolve()
    assets_dir = static_root / "assets"
    if assets_dir.is_dir():
        fastAPI_app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @fastAPI_app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        """Serves static assets and falls back to `index.html` for the bundled React Admin SPA."""
        if full_path.startswith(("api/", "internal/")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if static_root.is_dir():
            candidate = (static_root / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and static_root in candidate.parents
            ):
                return FileResponse(str(candidate))
            index_file = static_root / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
        return JSONResponse(
            {
                "service": "DoorbellCentral",
                "status": "running",
                "admin_ui": "not_built_in_static_dir",
            }
        )

    return fastAPI_app


app = create_app()
