from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agent.routers.devices import router as agent_devices_router
from app.agent.routers.pairing import router as agent_pairing_router
from app.agent.routers.ws import router as agent_ws_router
from app.api.auth import router as auth_router
from app.api.certificates import router as certificates_router
from app.api.common import router as common_router
from app.api.commerce import router as commerce_router
from app.api.courses import router as courses_router
from app.api.student import router as student_router
from app.api.student_learning import router as student_learning_router
from app.api.teacher import router as teacher_router
from app.api.teacher_classroom import router as teacher_classroom_router
from app.certificates.service import complete_missing_details
from app.core.config import settings
from app.db.database import Base, SessionLocal, engine
from app.db.migrate import run_additive_migrations
from app.learning.catalog import prepare_learning
from app.seeds.seed import seed_database
from app.studio.routers.projects import router as hardware_projects_router
from app.studio.routers.toolchain import router as studio_toolchain_router
from app.web_studio.routers.projects import router as web_projects_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    # create_all does not alter existing tables; reconcile additive columns.
    for statement in run_additive_migrations(engine):
        print(f"[migrate] {statement}")
    db = SessionLocal()
    try:
        if settings.demo_data_enabled:
            seed_database(db)
        # Courses are lists of projects; teachers get IDs; the old lessons go.
        prepare_learning(db)
        # Certificates issued before they had a verification code get one now.
        updated = complete_missing_details(db)
        if updated:
            print(f"[certificates] completed {updated} certificate(s)")
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version="2.0.0",
    description="Unified Thanthrajnana website, student dashboard, teacher dashboard, Arduino/ESP32 studio and web Scratch studio API.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "detail": "Request validation failed",
            "errors": [
                {"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
                for error in exc.errors()
            ],
        },
    )


app.include_router(auth_router, prefix=settings.api_prefix)
app.include_router(common_router, prefix=settings.api_prefix)
app.include_router(courses_router, prefix=settings.api_prefix)
app.include_router(commerce_router, prefix=settings.api_prefix)
app.include_router(student_router, prefix=settings.api_prefix)
app.include_router(student_learning_router, prefix=settings.api_prefix)
app.include_router(certificates_router, prefix=settings.api_prefix)
app.include_router(teacher_router, prefix=settings.api_prefix)
app.include_router(teacher_classroom_router, prefix=settings.api_prefix)
app.include_router(hardware_projects_router, prefix=f"{settings.api_prefix}/studio")
app.include_router(studio_toolchain_router, prefix=f"{settings.api_prefix}/studio")
app.include_router(web_projects_router, prefix=f"{settings.api_prefix}/studio")
app.include_router(agent_pairing_router, prefix=settings.api_prefix)
app.include_router(agent_devices_router, prefix=settings.api_prefix)
app.include_router(agent_ws_router, prefix=settings.api_prefix)


@app.get("/")
def root():
    return {
        "message": "Thanthrajnana Unified API is running",
        "docs": "/docs",
        "api_prefix": settings.api_prefix,
        "modules": ["website", "student-dashboard", "teacher-dashboard", "hardware-studio", "web-studio", "device-agent"],
    }


@app.get("/health")
@app.get("/api/v1/health", include_in_schema=False)
def health():
    return {"status": "healthy", "service": settings.app_name}
