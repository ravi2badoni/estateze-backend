"""
Owner/Seller Model for the Broker App
"""
from sqlalchemy import Column, Integer, String, Float, Boolean, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship as orm_relationship
from datetime import datetime
from app.database import Base


class Owner(Base):
    __tablename__ = "owners"

    id = Column(Integer, primary_key=True, index=True)
    
    # Basic Information
    full_name = Column(String(255), nullable=False, index=True)
    phone_number = Column(String(20), nullable=False)
    address = Column(String(255), nullable=False, default="")
    whatsapp_number = Column(String(20), nullable=True)
    
    # Relationship Details
    relationship = Column(String(50), default="Owner")  # Owner, Co-owner, Relative, Power of Attorney, Agent/Builder
    owner_type = Column(String(50), default="Individual")  # Individual, Company, Builder
    
    # Property Details
    minimum_acceptable_price = Column(Float, nullable=True)
    available_for_site_visits = Column(Boolean, default=False)
    vacant_possession = Column(Boolean, default=False)
    
    # Additional Info
    notes = Column(Text, nullable=True)
    last_contacted = Column(DateTime, nullable=True)
    contact_status = Column(String(50), default="Not Contacted")  # Not Contacted, Contacted Recently, Follow Up Needed, At Risk
    
    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Foreign Key
    property_id = Column(Integer, ForeignKey("properties.id"), nullable=True)
    
    # Relationships
    property = orm_relationship("Property", back_populates="owners")

    class Config:
        from_attributes = True
