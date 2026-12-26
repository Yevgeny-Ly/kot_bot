from sqlalchemy.orm import DeclarativeBase

class BaseModel(DeclarativeBase):
    ...


from .daily_message import DailyMessage
