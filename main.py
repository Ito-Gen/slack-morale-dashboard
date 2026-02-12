from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    # スケジューラ起動
    from services.scheduler_service import start_scheduler

    scheduler = start_scheduler()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Slack Team Morale Dashboard", lifespan=lifespan)

app.mount("/static", StaticFiles(directory="static"), name="static")

from routers.api import router as api_router  # noqa: E402
from routers.dashboard import router as dashboard_router  # noqa: E402

app.include_router(api_router)
app.include_router(dashboard_router)
