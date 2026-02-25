import asyncio
import json
import uuid
from asyncio import Task
from contextlib import suppress
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from loguru import logger
from redis import asyncio as aioredis

from config.config import (
    REDIS_URL,
    TASK_DONE_TTL_SECONDS,
    TASK_TTL_SECONDS,
)


class RedisBase:
    host = REDIS_URL.split('//')[1].split(':')[0]
    port = int(REDIS_URL.split(':')[2])

    def __init__(self):
        self.redis_base = aioredis.Redis(host=self.host, port=self.port, db=0, decode_responses=True)
        self.redis_stream = aioredis.Redis(host=self.host, port=self.port, db=1, decode_responses=True)
        self.namespace = 'vin_decoder'

    def _get_key(self, key: str) -> str:
        return f"{self.namespace}:{key}"

    def _get_vin_key(self, vin: str) -> str:
        return self._get_key(f"vin:{vin}")


    def _get_task_key(self, task_id: str) -> str:
        return self._get_key(f"task:{task_id}")

    def _get_cooldown_key(self) -> str:
        return self._get_key("cooldown_until")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()


    async def get(self, val, default=None):
        res = await self.redis_base.get(str(val))
        if res:
            return res
        return default

    async def create_task(self, vin: str) -> str:
        """Создание новой задачи для VIN"""
        task_id = str(uuid.uuid4())

        now = self._now_iso()
        task_data = {
            "vin": vin,
            "status": "pending",
            "task_id": task_id,
            "result": None,
            "created_at": now,
            "updated_at": now,
        }

        await self.redis_base.set(
            self._get_vin_key(vin),
            json.dumps(task_data),
            ex=TASK_TTL_SECONDS,
        )
        await self.redis_base.set(
            self._get_task_key(task_id),
            json.dumps(task_data),
            ex=TASK_TTL_SECONDS,
        )

        return task_id


    async def get_by_vin(self, vin: str) -> Optional[Dict[str, Any]]:
        """Получение статуса по VIN"""
        data = await self.redis_base.get(self._get_vin_key(vin))
        logger.debug(f"get data from redis: {data}")
        if data:
            return json.loads(data)
        return None

    async def get_by_task_id(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Получение статуса по task_id"""
        data = await self.redis_base.get(self._get_task_key(task_id))
        if data:
            return json.loads(data)
        return None

    async def update_status(
        self,
        vin: str,
        status: str,
        result: Optional[Dict] = None,
        error: Optional[str] = None
    ):
        """Обновление статуса задачи"""
        current_data = await self.get_by_vin(vin)
        if not current_data:
            return None

        updated_data = {
            **current_data,
            "status": status,
            "updated_at": self._now_iso(),
        }
        if not updated_data.get("created_at"):
            updated_data["created_at"] = updated_data["updated_at"]

        if result is not None:
            updated_data["result"] = result
        if error is not None:
            updated_data["error"] = error

        is_final = status in {"completed", "failed"} or error is not None
        expire = TASK_DONE_TTL_SECONDS if is_final else TASK_TTL_SECONDS

        await self.redis_base.set(
            self._get_vin_key(vin),
            json.dumps(updated_data),
            ex=expire
        )
        await self.redis_base.set(
            self._get_task_key(current_data["task_id"]),
            json.dumps(updated_data),
            ex=expire
        )

        return updated_data

    async def delete_by_vin(self, vin: str) -> None:
        current_data = await self.get_by_vin(vin)
        if not current_data:
            return
        task_id = current_data.get("task_id")
        await self.redis_base.delete(self._get_vin_key(vin))
        if task_id:
            await self.redis_base.delete(self._get_task_key(task_id))

    async def get_cooldown_remaining(self) -> int:
        """Shared cooldown for the whole service (seconds)."""
        raw = await self.redis_base.get(self._get_cooldown_key())
        if not raw:
            return 0
        try:
            until_ts = float(raw)
        except (TypeError, ValueError):
            return 0
        now = datetime.now(timezone.utc).timestamp()
        remaining = int(until_ts - now)
        return remaining if remaining > 0 else 0

    async def set_cooldown(self, seconds: int) -> None:
        """Set/extend shared cooldown."""
        if seconds <= 0:
            return
        key = self._get_cooldown_key()
        now = datetime.now(timezone.utc).timestamp()
        new_until = now + seconds
        raw = await self.redis_base.get(key)
        if raw:
            try:
                cur_until = float(raw)
                new_until = max(cur_until, new_until)
            except (TypeError, ValueError):
                pass
        ttl = int(max(1, new_until - now))
        await self.redis_base.set(key, str(new_until), ex=ttl)


    async def setdefault(self, key, default=None):
        await self.redis_base.setnx(str(key), json.dumps(default))

    async def _set_all(self, data: dict):
        for key, val in data.items():
            await self.redis_base.set(str(key), json.dumps(val))

    async def set_one(self, key, val: int | str | dict, **kwargs):
        if isinstance(val, dict):
            val = json.dumps(val)
        await self.redis_base.set(str(key), val, **kwargs)

    async def _clean(self):
        await self.redis_base.flushdb(asynchronous=True)

    async def delete(self, key):
        await self.redis_base.delete(str(key))

    async def close(self):
        await self.redis_base.close()
        await self.redis_stream.close()

    async def delete_namespace(self, namespace: str):
        keys = [key async for key in self.redis_base.scan_iter(match=f"{namespace}:*")]

        if keys:
            await self.redis_base.unlink(*keys)



rb = RedisBase()



async def main():
    # print(await redis.redis_base.ping())
    ...



if __name__ == '__main__':
    asyncio.run(main())
