from sqlalchemy import Boolean, CheckConstraint, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PasswordPolicy(Base):
    __tablename__ = 'password_policy'
    __table_args__ = (CheckConstraint('id = 1 AND min_length BETWEEN 8 AND 64 AND min_types BETWEEN 1 AND 4 AND version > 0',
                                      name='valid_policy'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(Boolean)
    min_length: Mapped[int] = mapped_column(Integer)
    min_types: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
