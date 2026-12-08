from pydantic import BaseModel
from typing import Optional
from datetime import date, datetime


# ============= PROPERTY SCHEMAS =============

# Schema for creating a property (all required)
class PropertyCreateSchema(BaseModel):
    property_type: str
    listing_type: str
    location: str
    configuration: Optional[str] = None
    status: Optional[str] = "Available"
    area: Optional[float] = None
    area_input: Optional[float] = None
    area_unit: Optional[str] = "Sq Ft"
    area_sqft: Optional[float] = None
    owner_name: Optional[str] = ""
    owner_phone: Optional[str] = ""
    owner_notes: Optional[str] = ""
    owner_email: Optional[str] = ""
    owner_address: Optional[str] = ""
    media_images: Optional[str] = "[]"
    media_videos: Optional[str] = "[]"
    price: Optional[str] = None
    notes: Optional[str] = None
    date: Optional[date] = None

    class Config:
        from_attributes = True


# Schema for updating a property (all optional)
class PropertyUpdateSchema(BaseModel):
    property_type: Optional[str] = None
    listing_type: Optional[str] = None
    location: Optional[str] = None
    configuration: Optional[str] = None
    status: Optional[str] = None
    area: Optional[float] = None
    area_input: Optional[float] = None
    area_unit: Optional[str] = None
    area_sqft: Optional[float] = None
    owner_name: Optional[str] = None
    owner_phone: Optional[str] = None
    owner_notes: Optional[str] = None
    owner_email: Optional[str] = None
    owner_address: Optional[str] = None
    media_images: Optional[str] = None
    media_videos: Optional[str] = None
    price: Optional[str] = None
    notes: Optional[str] = None
    date: Optional[date] = None

    class Config:
        from_attributes = True


# Schema for response (optional, cleaner API responses)
class PropertyResponseSchema(BaseModel):
    id: int
    property_type: str
    listing_type: str
    location: str
    configuration: Optional[str]
    status: str
    area: Optional[float]
    area_input: Optional[float]
    area_unit: Optional[str]
    area_sqft: Optional[float]
    owner_name: Optional[str]
    owner_phone: Optional[str]
    owner_notes: Optional[str]
    owner_email: Optional[str]
    owner_address: Optional[str]
    media_images: Optional[str]
    media_videos: Optional[str]
    price: Optional[str]
    notes: Optional[str]
    date: Optional[date]

    class Config:
        from_attributes = True


# ============= OWNER SCHEMAS =============

class OwnerCreateSchema(BaseModel):
    full_name: str
    phone_number: str
    address: str
    whatsapp_number: Optional[str] = None
    contact_status: Optional[str] = "Not Contacted"
    relationship: Optional[str] = "Owner"
    owner_type: Optional[str] = "Individual"
    minimum_acceptable_price: Optional[float] = None
    available_for_site_visits: Optional[bool] = False
    vacant_possession: Optional[bool] = False
    notes: Optional[str] = None
    property_id: Optional[int] = None

    class Config:
        from_attributes = True


class OwnerUpdateSchema(BaseModel):
    full_name: Optional[str] = None
    phone_number: Optional[str] = None
    address: Optional[str] = None
    whatsapp_number: Optional[str] = None
    relationship: Optional[str] = None
    owner_type: Optional[str] = None
    minimum_acceptable_price: Optional[float] = None
    available_for_site_visits: Optional[bool] = None
    vacant_possession: Optional[bool] = None
    notes: Optional[str] = None
    property_id: Optional[int] = None
    contact_status: Optional[str] = None
    last_contacted: Optional[datetime] = None

    class Config:
        from_attributes = True


class OwnerResponseSchema(BaseModel):
    id: int
    full_name: str
    phone_number: str
    address: str
    whatsapp_number: Optional[str]
    relationship: str
    owner_type: str
    minimum_acceptable_price: Optional[float]
    available_for_site_visits: bool
    vacant_possession: bool
    notes: Optional[str]
    property_id: Optional[int]
    contact_status: str
    last_contacted: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
