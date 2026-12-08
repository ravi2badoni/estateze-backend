from sqlalchemy import Column,Integer,String
from app.database import Base

class Signup(Base):
    __tablename__="Signup"

    id=Column(Integer,primary_key=True,index=True)
    name=Column(String(80), nullable=False)
    phone_number=Column(String(20), unique=True, index=True, nullable=False)
    email=Column(String(50),unique=True,index=True)
    company_name=Column(String(120), default="")
    rera_number=Column(String(120), default="")
    cities_operated_in=Column(String(255), default="")
    referral_code=Column(String(50), default="")
    password=Column(String(100))