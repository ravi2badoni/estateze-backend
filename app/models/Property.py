from datetime import date as dt_date

from sqlalchemy import Column, Integer, String, Float, Text, Date
from sqlalchemy.orm import relationship
from app.database import Base

class Property(Base):
    __tablename__="properties"

    id=Column(Integer,primary_key=True,index=True)
    property_type=Column(String(50))
    listing_type=Column(String(50))
    location=Column(String(200))
    configuration=Column(String(50))
    status=Column(String(50))
    area=Column(Float)
    area_input=Column(Float)
    area_unit=Column(String(30), default="Sq Ft")
    area_sqft=Column(Float)
    owner_name=Column(String(120), default="")
    owner_phone=Column(String(30), default="")
    owner_notes=Column(Text, default="")
    owner_email=Column(String(120), default="")
    owner_address=Column(String(255), default="")
    media_images=Column(Text, default="[]")
    media_videos=Column(Text, default="[]")
    price = Column(String(50))   # store as string like "50L" or "1.5Cr"
    notes = Column(Text)
    date = Column(Date, default=dt_date.today, nullable=False)
    owners = relationship("Owner", back_populates="property")
    
