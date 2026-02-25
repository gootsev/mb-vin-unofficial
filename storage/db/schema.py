from sqlalchemy.orm import DeclarativeBase, mapped_column, Mapped
from sqlalchemy import String, Integer, Text, Boolean


class Base(DeclarativeBase):
    pass


class MercedesTable(Base):
    __tablename__ = "mercedes_table"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vin: Mapped[str] = mapped_column(String, unique=True)
    url_uuid: Mapped[str] = mapped_column(String, nullable=False)

    order: Mapped[str] = mapped_column(String, nullable=True)
    engine: Mapped[str] = mapped_column(String, nullable=True)
    transmission: Mapped[str] = mapped_column(String, nullable=True)
    color: Mapped[str] = mapped_column(String, nullable=True)
    upholstery: Mapped[str] = mapped_column(String, nullable=True)
    mileage: Mapped[str] = mapped_column(String, nullable=True)
    production: Mapped[str] = mapped_column(String, nullable=True)
    manufacturer: Mapped[str] = mapped_column(String, nullable=True)
    delivery_date: Mapped[str] = mapped_column(String, nullable=True)

    options: Mapped[str] = mapped_column(
        Text, nullable=True
    )  # через запятую по options_id

class OptionsTable(Base):
    __tablename__ = "mercedes_options"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    option_id: Mapped[str] = mapped_column(String, unique=True)
    value: Mapped[str] = mapped_column(String, nullable=True)
    rus_value: Mapped[str] = mapped_column(String, nullable=True)
    enable: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    header_column: Mapped[str] = mapped_column(String, nullable=True)