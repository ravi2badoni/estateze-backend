# # from sqlalchemy import Column,Integer,String,Float,Text
# # from app.database import Base

# class Property(Base):
#     __tablename__="properties"

#     id=Column(Integer,primary_key=True,index=True)
#     property_type=Column(String(50))
#     listing_type=Column(String(50))
#     location=Column(String(200))
#     configuration=Column(String(50))
#     status=Column(String(50))
#     area=Column(Float)
#     area_input=Column(Float)
#     area_unit=Column(String(30), default="Sq Ft")
#     area_sqft=Column(Float)
#     owner_name=Column(String(120), default="")
#     owner_phone=Column(String(30), default="")
#     owner_notes=Column(Text, default="")
#     owner_email=Column(String(120), default="")
#     owner_address=Column(String(255), default="")
#     price = Column(String(50))   # store as string like "50L" or "1.5Cr"
#     notes = Column(Text)
    
import enum

from sqlalchemy import Column, Integer, String, Date, Enum as SQLEnum
from app.database import Base



# Enum for status

class StatusEnum(enum.Enum):
    pending = "Pending"
    completed = "Completed"
    cancelled = "Cancelled"


class FollowUp(Base):
    __tablename__ = "followUps"

    id = Column(Integer, primary_key=True, index=True)
    client_name = Column(String(120), nullable=False)
    phone = Column(String(30), nullable=False)
    note = Column(String(500), nullable=False)
    reminder_date = Column(Date, nullable=False)
    status = Column(SQLEnum(StatusEnum), default=StatusEnum.pending)