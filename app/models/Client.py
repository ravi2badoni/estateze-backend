# from sqlalchemy import Column, Integer, String, Text
# from app.database import Base


# class Client(Base):
#     __tablename__ = "clients"

#     id = Column(Integer, primary_key=True, index=True)
#     name = Column(String(120), nullable=False)
#     phone = Column(String(30), nullable=False)
#     property_type = Column(String(60), default="Any type")
#     configuration = Column(String(60), default="Any")
#     preferred_location = Column(String(200), default="")
#     budget_min = Column(String(40), default="")
#     budget_max = Column(String(40), default="")
#     status = Column(String(40), default="New Lead")
#     notes = Column(Text, default="")


from sqlalchemy import Column,Integer,String,Text
from app.database import Base

class Client(Base):
    __tablename__="Clients"
    id=Column(Integer,primary_key=True,index=True)
    name=Column(String(120),nullable=False)
    phone=Column(String(30),nullable=False)
    address=Column(String(255),nullable=False,default="")
    property_type=Column(String(60),default="Any type")
    configuration=Column(String(60),default="Any")
    preferred_location=Column(String(200),default="")
    budget_min=Column(String(40),default="")
    budget_max = Column(String(40), default="")
    status=Column(String(100),default="New Lead")
    notes=Column(Text,default="")
                   