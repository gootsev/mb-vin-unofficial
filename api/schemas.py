from enum import Enum

from fastapi import Query
from pydantic import BaseModel

class TaskStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    QUEUED = "queued"

class Decoder(BaseModel):
    vin: str

class DecoderResponse(BaseModel):
    vin:    str
    status: TaskStatus

class DecoderRequest(BaseModel):
    vin: str

