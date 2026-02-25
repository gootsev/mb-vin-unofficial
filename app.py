import os

import uvicorn
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

from api.routers import api_router
app = FastAPI()
api = FastAPI()
api.include_router(api_router)

app.mount("/mbvin_decoder", api, 'API')
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Authorization"]
)

if __name__ == "__main__":
    uvicorn.run(app)