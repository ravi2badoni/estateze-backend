from datetime import datetime

from sqlalchemy import Column, DateTime, Float, Integer, String, Text

from app.database import Base


class CoBroke(Base):
    __tablename__ = "cobroke"

    id = Column(Integer, primary_key=True, index=True)
    property_type = Column(String(50), nullable=False)
    listing_type = Column(String(50), nullable=False)
    location = Column(String(200), nullable=False)
    configuration = Column(String(50), nullable=False)
    status = Column(String(50), nullable=False)
    area_input = Column(Float, nullable=False)
    area_unit = Column(String(30), nullable=False, default="Sq Ft")
    area_sqft = Column(Float, nullable=False)
    price = Column(String(50), nullable=False)
    notes = Column(Text, nullable=False, default="")
    posted_by_user_id = Column(Integer, nullable=True)
    posted_by_name = Column(String(120), nullable=True, default="Co-Broke Broker")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
