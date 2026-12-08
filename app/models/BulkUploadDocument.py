from datetime import datetime

from sqlalchemy import Column, Integer, String, LargeBinary, DateTime

from app.database import Base


class BulkUploadDocument(Base):
    __tablename__ = "bulk_upload_documents"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), nullable=False)
    mime_type = Column(String(100), default="application/pdf")
    file_size = Column(Integer, nullable=False)
    file_data = Column(LargeBinary, nullable=False)
    uploaded_by_user_id = Column(Integer, nullable=True)
    uploaded_by_name = Column(String(120), nullable=True, default="Broker")
    uploaded_at = Column(DateTime, default=datetime.utcnow, nullable=False)