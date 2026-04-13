from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from db.database import init_db
from controllers.auth import api_auth_router, router as auth_router
from controllers.project import router as project_router

app = FastAPI()


@app.get("/")
async def root():
    return {"ok": True, "docs": "/docs", "openapi": "/openapi.json"}


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],                      # GET, POST, PUT, DELETE, etc.
    allow_headers=["*"],                      # Authorization, Content-Type, etc.
)

@app.on_event("startup")
async def on_startup():
    await init_db()

app.include_router(auth_router)
app.include_router(api_auth_router)
app.include_router(project_router)


if __name__ == "__main__":
    import os

    import uvicorn

    port = int(os.getenv("PORT", "8081"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)
