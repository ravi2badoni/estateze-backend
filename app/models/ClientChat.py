from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint

from app.database import Base


class ClientChatAccount(Base):
    __tablename__ = "client_chat_accounts"
    __table_args__ = (
        UniqueConstraint("client_id", "broker_user_id", name="uq_client_chat_client_broker"),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("Clients.id"), nullable=False, index=True)
    broker_user_id = Column(Integer, ForeignKey("Signup.id"), nullable=False, index=True)
    password_hash = Column(String(255), nullable=True)
    invite_token_hash = Column(String(64), nullable=True, unique=True, index=True)
    invite_expires_at = Column(DateTime, nullable=True)
    token_version = Column(Integer, nullable=False, default=0)
    failed_login_attempts = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ClientChatMessage(Base):
    __tablename__ = "client_chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(
        Integer,
        ForeignKey("client_chat_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_type = Column(String(12), nullable=False)
    sender_user_id = Column(Integer, nullable=True)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
