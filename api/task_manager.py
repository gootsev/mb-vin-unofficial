import asyncio
import uuid
from datetime import datetime
from typing import Dict, Optional, Any
from loguru import logger

from config.config import (
    COOLDOWN_SECONDS_ON_429,
    MAX_WORKERS,
    TASK_TIMEOUT_SECONDS,
)
from mb_vin_decoder.core.decoder import MBVinDecoder
from mb_vin_decoder.models.exceptions import ParsingError
from storage.db.db_interface import db
from storage.redis.redis_interface import rb
from utils.logger import setup_logger
from .schemas import TaskStatus, DecoderResponse


async def decode_vin_async(vin: str) -> Dict[str, Any]:
    """
    Асинхронная функция декодирования VIN с использованием MBVinDecoder
    """
    setup_logger("INFO")
    logger.info(f"Starting VIN decoding for: {vin}")

    try:
        await rb.update_status(vin, "processing")

        async with MBVinDecoder() as decoder:
            # Do NOT wrap this in `asyncio.wait_for(...)`: captcha resolution is done
            # via `asyncio.to_thread(...)`, which cannot be cancelled. A wait_for
            # timeout would "leak" background threads and keep hammering external
            # services after the task is marked failed.
            result = await decoder.decode_vin(vin)

            if result:
                logger.success(f"VIN decoding successful for: {vin}")

                result_dict = result.to_dict()
                main_info = result_dict["main_info"]
                options_info = result_dict["options"]

                try:
                    await db.insert_mercedes_car(main_info, options_info)

                except Exception as e:
                    logger.error(f"Failed to insert mercedes car: {e}")

                try:
                    asyncio.create_task(_insert_options_task(options_info))
                except Exception as e:
                    logger.error(f"Failed to insert options info: {e}")

                await rb.update_status(vin, "completed", result_dict)

                return result_dict
            else:
                logger.error(f"Failed to decode VIN: {vin}")
                if getattr(decoder, "saw_429", False):
                    await rb.set_cooldown(COOLDOWN_SECONDS_ON_429)
                    await rb.update_status(
                        vin,
                        "failed",
                        error=f"Rate limited (429). Cooldown {COOLDOWN_SECONDS_ON_429}s",
                    )
                else:
                    await rb.update_status(vin, "failed", error="VIN decoding failed")
                return {}
    except ParsingError as e:
        await rb.update_status(vin, TaskStatus.FAILED, error=str(e))
    except Exception as e:
        logger.error(f"Error in VIN decoding for {vin}: {e}")
        await rb.update_status(vin, "failed", error=str(e))
        return {}

async def _insert_options_task(options_info):
    try:
        await db.insert_option(options_info)
        logger.success("Options inserted successfully")
    except Exception as e:
        logger.error(f"Failed to insert options info: {e}")

class TaskManager:
    def __init__(self):
        self.tasks: Dict[str, DecoderResponse] = {}
        self.lock = asyncio.Lock()
        self.max_workers = MAX_WORKERS
        self.active_vins = set()
        self.queue = asyncio.Queue()

    async def create_task(self, vin: str) -> str:
        """Создание новой задачи"""
        existing_task = await rb.get_by_vin(vin)
        if existing_task:
            status = (existing_task.get("status") or "").lower()
            updated_at = existing_task.get("updated_at")

            def _is_stale() -> bool:
                if not updated_at:
                    return True
                try:
                    last = datetime.fromisoformat(updated_at)
                except Exception:
                    return True
                age_s = (datetime.now(last.tzinfo) - last).total_seconds()
                # If a task did not move for longer than the decode timeout, treat it
                # as stuck and allow recreating the task.
                return age_s > (TASK_TIMEOUT_SECONDS + 60)

            if status == "completed":
                return existing_task["task_id"]
            if status in {"pending", "queued", "processing"} and not _is_stale():
                return existing_task["task_id"]

            # failed or stale -> recreate task
            await rb.delete_by_vin(vin)

        task_id = await rb.create_task(vin)

        async with self.lock:
            if len(self.active_vins) < self.max_workers:
                self.active_vins.add(vin)
                asyncio.create_task(self._process_task(vin))
            else:
                await self.queue.put(vin)
                await rb.update_status(vin, "queued")

        return task_id

    async def _process_task(self, vin: str):
        """Обработка задачи в фоновом режиме"""
        try:
            cooldown_s = await rb.get_cooldown_remaining()
            if cooldown_s > 0:
                logger.warning(f"Global cooldown active, sleeping {cooldown_s}s before decoding vin={vin}")
                await rb.update_status(vin, "queued")
                await asyncio.sleep(cooldown_s)
            await decode_vin_async(vin)
        except Exception as e:
            logger.error(f"Task for VIN {vin} failed: {e}")
        finally:
            async with self.lock:
                if vin in self.active_vins:
                    self.active_vins.remove(vin)

                if not self.queue.empty():
                    next_vin = await self.queue.get()
                    self.active_vins.add(next_vin)
                    asyncio.create_task(self._process_task(next_vin))
                    await rb.update_status(next_vin, "processing")


    async def get_task_status(self, task_id: str) -> Optional[DecoderResponse]:
        """Получение статуса задачи по task_id"""
        task_data = await rb.get_by_task_id(task_id)
        if task_data:
            return DecoderResponse(**task_data)
        return None


    async def get_all_tasks(self) -> Dict[str, DecoderResponse]:
        """Получение всех задач"""
        all_vins = await rb.get_all_vins()
        return {vin: DecoderResponse(**data) for vin, data in all_vins.items()}


    async def cleanup_old_tasks(self, hours: int = 24):
        """Очистка старых задач (опционально)"""
        async with self.lock:
            current_time = datetime.now()
            tasks_to_remove = []

            for task_id, task_data in self.tasks.items():
                created_at = datetime.fromisoformat(task_data.created_at)
                if (current_time - created_at).total_seconds() > hours * 3600:
                    tasks_to_remove.append(task_id)

            for task_id in tasks_to_remove:
                del self.tasks[task_id]

            logger.info(f"Cleaned up {len(tasks_to_remove)} old tasks")


task_manager = TaskManager()
