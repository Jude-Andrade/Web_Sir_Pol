from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.rate_limit import AntiDoSMiddleware
from app.features.schedules.router import router as schedules_router
from app.features.schedules.service import seed_classrooms
from app.features.users.router import router as users_router
from app.features.users.service import seed_initial_accounts


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_initial_accounts(db)
        seed_classrooms(db)
    finally:
        db.close()
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

# Anti-DoS, rate limiting & security headers middleware
app.add_middleware(AntiDoSMiddleware)

# Static assets
app.mount("/static", StaticFiles(directory="app/static"), name="static")

# Feature routers
app.include_router(schedules_router)
app.include_router(users_router)