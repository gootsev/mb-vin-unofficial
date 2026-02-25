import mimetypes
import os
from urllib.request import Request

from fastapi.responses import FileResponse
from fastapi import APIRouter, HTTPException, status, Query

from api.schemas import DecoderResponse, DecoderRequest, TaskStatus
from api.task_manager import task_manager

from loguru import logger

from config.config import MEDIA_DIR
from storage.redis.redis_interface import rb

api_router = APIRouter()

@api_router.post("/")
async def decode_vin(vin: str = Query(..., description='VIN')) -> DecoderResponse:
    try:
        task_id = await task_manager.create_task(vin.lower())

        task_data = await task_manager.get_task_status(task_id)
        if not task_data:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                detail="Failed to create task")
        return DecoderResponse(
            vin=task_data.vin,
            status=task_data.status,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=f"Internal Server Error. Error: {e}")

@api_router.get("/")
async def get_status_vin(vin: str = Query(..., description='VIN')) -> DecoderResponse:
    try:
        task_data = await rb.get_by_vin(vin.lower())
        if not task_data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="VIN not found or not processed")
        return DecoderResponse(
            vin=task_data['vin'],
            status=task_data['status'],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting VIN status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        )

@api_router.get("/media/{path:path}")
async def get_media_handler(path: str):
    path = path.lower()
    try:
        file_path = os.path.join(MEDIA_DIR, path)
        logger.info(f"{file_path=}")

        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="File not found")

        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="Path is not a file")

        mime_type, _ = mimetypes.guess_type(file_path)

        return FileResponse(
            file_path
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error serving file {path}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")