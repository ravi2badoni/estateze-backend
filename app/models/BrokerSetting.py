from sqlalchemy import Column, Integer, String, Text
from app.database import Base


class BrokerSetting(Base): 
    __tablename__ = "broker_settings"

    id = Column(Integer, primary_key=True, index=True)
    account_email = Column(String(150), default="")
    name = Column(String(120), default="")
    phone = Column(String(30), default="")
    tagline = Column(String(255), default="")
    office_address = Column(String(255), default="")
    signature_mark = Column(String(120), default="")
    notes = Column(Text, default="")
