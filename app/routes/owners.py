"""
Owner/Seller API Routes
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.database import get_db
from app.models.Property import Property
from app.models.Owner import Owner
from app.schemas import OwnerCreateSchema, OwnerUpdateSchema, OwnerResponseSchema
from typing import List
from datetime import datetime

router = APIRouter(prefix="/owners", tags=["owners"])

VALID_CONTACT_STATUSES = ["Not Contacted", "Contacted Recently", "Follow Up Needed", "At Risk"]


@router.get("/", response_model=List[OwnerResponseSchema])
def get_all_owners(db: Session = Depends(get_db)):
    """Get all owners"""
    owners = db.query(Owner).all()
    return owners


@router.get("/records/", response_model=dict)
def get_owners_records(db: Session = Depends(get_db)):
    """Get owners records for dashboard"""
    owners = db.query(Owner).all()
    serialized_owners = [
        OwnerResponseSchema.model_validate(owner, from_attributes=True).model_dump()
        for owner in owners
    ]
    
    # Calculate contact status counts
    contacted_recently = len([o for o in owners if o.contact_status == "Contacted Recently"])
    follow_up_needed = len([o for o in owners if o.contact_status == "Follow Up Needed"])
    at_risk = len([o for o in owners if o.contact_status == "At Risk"])
    
    return {
        "owners": serialized_owners,
        "total": len(owners),
        "contacted_recently": contacted_recently,
        "follow_up_needed": follow_up_needed,
        "at_risk": at_risk,
    }


@router.get("/{owner_id}", response_model=OwnerResponseSchema)
def get_owner(owner_id: int, db: Session = Depends(get_db)):
    """Get a specific owner by ID"""
    owner = db.query(Owner).filter(Owner.id == owner_id).first()
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    return owner


@router.post("/", response_model=dict)
def create_owner(owner_data: OwnerCreateSchema, db: Session = Depends(get_db)):
    """Create a new owner"""
    normalized_phone = owner_data.phone_number.strip()
    normalized_address = owner_data.address.strip()

    if not owner_data.full_name.strip() or not normalized_phone or not normalized_address:
        raise HTTPException(status_code=400, detail="Full name, phone number and address are required")

    # Check if owner with same phone already exists
    existing_owner = db.query(Owner).filter(
        Owner.phone_number == normalized_phone
    ).first()
    
    if existing_owner:
        raise HTTPException(status_code=400, detail="Owner with this phone number already exists")

    existing_address = db.query(Owner).filter(
        func.lower(Owner.address) == normalized_address.lower()
    ).first()
    if existing_address:
        raise HTTPException(status_code=400, detail="Owner with this address already exists")
    
    requested_status = (owner_data.contact_status or "Not Contacted").strip()
    if requested_status not in VALID_CONTACT_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of {VALID_CONTACT_STATUSES}")

    # Create new owner
    new_owner = Owner(
        full_name=owner_data.full_name.strip(),
        phone_number=normalized_phone,
        address=normalized_address,
        whatsapp_number=owner_data.whatsapp_number,
        relationship=owner_data.relationship or "Owner",
        owner_type=owner_data.owner_type or "Individual",
        minimum_acceptable_price=owner_data.minimum_acceptable_price,
        available_for_site_visits=owner_data.available_for_site_visits or False,
        vacant_possession=owner_data.vacant_possession or False,
        notes=owner_data.notes,
        property_id=owner_data.property_id,
        contact_status=requested_status,
        last_contacted=datetime.utcnow() if requested_status != "Not Contacted" else None,
    )
    
    db.add(new_owner)
    db.commit()
    db.refresh(new_owner)
    
    return {
        "message": "Owner created successfully",
        "owner": OwnerResponseSchema.model_validate(new_owner, from_attributes=True).model_dump()
    }


@router.put("/{owner_id}", response_model=dict)
def update_owner(owner_id: int, owner_data: OwnerUpdateSchema, db: Session = Depends(get_db)):
    """Update an owner"""
    owner = db.query(Owner).filter(Owner.id == owner_id).first()
    
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    
    # Update fields if provided
    if owner_data.full_name is not None:
        owner.full_name = owner_data.full_name
    if owner_data.phone_number is not None:
        normalized_phone = owner_data.phone_number.strip()
        if not normalized_phone:
            raise HTTPException(status_code=400, detail="Phone number cannot be empty")
        phone_conflict = db.query(Owner).filter(
            Owner.phone_number == normalized_phone,
            Owner.id != owner_id,
        ).first()
        if phone_conflict:
            raise HTTPException(status_code=400, detail="Owner with this phone number already exists")
        owner.phone_number = normalized_phone
    if owner_data.address is not None:
        normalized_address = owner_data.address.strip()
        if not normalized_address:
            raise HTTPException(status_code=400, detail="Address cannot be empty")
        address_conflict = db.query(Owner).filter(
            func.lower(Owner.address) == normalized_address.lower(),
            Owner.id != owner_id,
        ).first()
        if address_conflict:
            raise HTTPException(status_code=400, detail="Owner with this address already exists")
        owner.address = normalized_address
    if owner_data.whatsapp_number is not None:
        owner.whatsapp_number = owner_data.whatsapp_number
    if owner_data.relationship is not None:
        owner.relationship = owner_data.relationship
    if owner_data.owner_type is not None:
        owner.owner_type = owner_data.owner_type
    if owner_data.minimum_acceptable_price is not None:
        owner.minimum_acceptable_price = owner_data.minimum_acceptable_price
    if owner_data.available_for_site_visits is not None:
        owner.available_for_site_visits = owner_data.available_for_site_visits
    if owner_data.vacant_possession is not None:
        owner.vacant_possession = owner_data.vacant_possession
    if owner_data.notes is not None:
        owner.notes = owner_data.notes
    if owner_data.property_id is not None:
        owner.property_id = owner_data.property_id
    if owner_data.contact_status is not None:
        if owner_data.contact_status not in VALID_CONTACT_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of {VALID_CONTACT_STATUSES}")
        owner.contact_status = owner_data.contact_status
    if owner_data.last_contacted is not None:
        owner.last_contacted = owner_data.last_contacted
    
    owner.updated_at = datetime.utcnow()
    
    db.commit()
    db.refresh(owner)
    
    return {
        "message": "Owner updated successfully",
        "owner": OwnerResponseSchema.model_validate(owner, from_attributes=True).model_dump()
    }


@router.delete("/{owner_id}", response_model=dict)
def delete_owner(owner_id: int, db: Session = Depends(get_db)):
    """Delete an owner"""
    owner = db.query(Owner).filter(Owner.id == owner_id).first()
    
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    
    owner_name = owner.full_name
    db.delete(owner)
    db.commit()
    
    return {
        "message": f"Owner '{owner_name}' deleted successfully"
    }


@router.patch("/{owner_id}/contact-status", response_model=dict)
def update_contact_status(
    owner_id: int,
    status: str,
    db: Session = Depends(get_db)
):
    """Update owner contact status"""
    owner = db.query(Owner).filter(Owner.id == owner_id).first()
    
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    
    if status not in VALID_CONTACT_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of {VALID_CONTACT_STATUSES}")
    
    owner.contact_status = status
    owner.last_contacted = datetime.utcnow()
    owner.updated_at = datetime.utcnow()
    
    db.commit()
    db.refresh(owner)
    
    return {
        "message": "Contact status updated",
        "owner": OwnerResponseSchema.model_validate(owner, from_attributes=True).model_dump()
    }


@router.get("/search/{search_term}", response_model=List[OwnerResponseSchema])
def search_owners(search_term: str, db: Session = Depends(get_db)):
    """Search owners by name or phone"""
    owners = db.query(Owner).filter(
        (Owner.full_name.ilike(f"%{search_term}%")) |
        (Owner.phone_number.ilike(f"%{search_term}%")) |
        (Owner.whatsapp_number.ilike(f"%{search_term}%"))
    ).all()
    
    return owners
