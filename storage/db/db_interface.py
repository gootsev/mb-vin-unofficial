import asyncio
from typing import List

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from config.config import DB_POOL_SIZE, DB_POOL_TIMEOUT, DB_MAX_OVERFLOW, DB_URL
from storage.db.schema import Base, OptionsTable, MercedesTable

from loguru import logger

from utils.tools import extract_codes
from utils.translator import TranslateOption


class BaseInterface:
    def __init__(self, db_url: str):
        self.engine = create_async_engine(db_url,
                                          pool_timeout=DB_POOL_TIMEOUT,
                                          pool_size=DB_POOL_SIZE,
                                          max_overflow=DB_MAX_OVERFLOW)
        self.async_session = async_sessionmaker(bind=self.engine,
                                                class_=AsyncSession,
                                                expire_on_commit=False)
        self.base = Base


    async def find_option(self, option_names: list):
        async with self.async_session() as session:
            option_names_upper = [name.upper() for name in option_names]

            stmt = select(OptionsTable).where(
                OptionsTable.option_id.in_(option_names_upper)
            )
            result = await session.execute(stmt)
            return result.scalars().all()

    async def insert_mercedes_car(self, car_data, options_info):
        # logger.debug(car_data)
        async with self.async_session() as session:
            vin_lower = car_data['vin'].lower()

            stmt = select(MercedesTable).where(
                MercedesTable.vin == vin_lower
            )
            result =  await session.execute(stmt)
            existing_car = result.scalar_one_or_none()

            mileage_value = None if car_data['Mileage'] == 'Show mileage of this vehicle' else car_data['Mileage']
            options = []

            for option in options_info:
                options.append(option['code'].upper())

            if existing_car is None:
                new_car = MercedesTable(
                    vin=car_data['vin'].lower(),
                    url_uuid=car_data['url_uuid'],
                    order=car_data['Order'],
                    engine=car_data['Engine'],
                    transmission=car_data['Transmission'],
                    color=extract_codes(car_data['Color']) if car_data['Color'] else None,
                    upholstery=extract_codes(car_data['Upholstery']),
                    mileage=mileage_value,
                    production=car_data['model'],
                    manufacturer=car_data['Manufacturer'].lower(),
                    delivery_date=car_data['Delivery Date'],
                    options=', '.join(options),
                )

                session.add(new_car)
                await session.commit()
                await session.refresh(new_car)
                return new_car
            else:
                logger.info(f'Car {existing_car} already exists')
                return existing_car

    async def insert_option(self, options_data):
        async with self.async_session() as session:
            if not options_data:
                return []

            option_ids = [opt['code'].upper() for opt in options_data]

            existing_option = await self.find_option(option_ids)
            existing_option_ids = {opt.option_id for opt in existing_option}

            new_options_data = [
                opt for opt in options_data if opt['code'].upper() not in existing_option_ids
            ]

            if not new_options_data:
                return existing_option

            translated_options = await translator.translate_options_batch(new_options_data)

            stmt = insert(OptionsTable).values([
                {
                    "option_id": opt['code'].upper(),
                    "value": opt.get('description'),
                    "rus_value": opt.get('rus_value'),
                    "enable": opt.get('enable', True),
                    "position": opt.get('position', 0),
                    "header_column": opt.get('header_column')
                }
                for opt in translated_options
            ]).on_conflict_do_nothing(
                index_elements=['option_id']
            ).returning(OptionsTable)
            result = await session.execute(stmt)
            await session.commit()

            return result.scalars().all()



    async def initial(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(self.base.metadata.create_all)

    async def _drop_all(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(self.base.metadata.drop_all)

translator = TranslateOption()
db = BaseInterface(DB_URL)

async def main():
    db = BaseInterface(DB_URL)
    await db.initial()

if __name__ == '__main__':
    asyncio.run(main())

