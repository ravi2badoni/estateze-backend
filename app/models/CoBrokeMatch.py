from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, Text

from app.database import Base


class CoBrokeMatch(Base):
    __tablename__ = "cobroke_matches"

    id = Column(Integer, primary_key=True, index=True)
    cobroke_id = Column(Integer, nullable=False, index=True)
    clicked_on_post_user_id = Column(Integer, nullable=True, index=True)
    clicked_on_post_name = Column(String(120), nullable=True, default="")
    clicked_by_user_id = Column(Integer, nullable=True, index=True)
    clicked_by_name = Column(String(120), nullable=False, default="Broker")
    clicked_by_phone = Column(String(20), nullable=False, default="")
    clicked_note = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
