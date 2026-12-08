import os
import json
import re
import asyncio
import hashlib
import fitz  # PyMuPDF
import openai
import secrets
import jwt
from uuid import uuid4
from datetime import date as dt_date, timedelta, datetime
from fastapi import FastAPI,Depends,HTTPException,UploadFile,File,Form,Request,WebSocket,WebSocketDisconnect,Query
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse,StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import text, or_, String, cast, func, inspect
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from app.database import Base,engine,SessionLocal
from app.models.Signup import Signup
from app.models.ClientChat import ClientChatAccount, ClientChatMessage
from app.models.Property import Property
from app.models.Client import Client
from app.models.CoBroke import CoBroke
from app.models.CoBrokeMatch import CoBrokeMatch
from app.models.BrokerSetting import BrokerSetting
from app.models.FollowUp import FollowUp as FollowUpModel, StatusEnum
from app.models.Owner import Owner
from app.models.BulkUploadDocument import BulkUploadDocument
from app.models.RevokedToken import RevokedToken
from app.routes import owners
from app import models,database
from pydantic import BaseModel
from passlib.context import CryptContext
from passlib.exc import UnknownHashError
from app.schemas import PropertyUpdateSchema
from app.schemas import PropertyResponseSchema

from typing import Optional, List, Dict, Set, Tuple
OPENAI_API_KEY = (
    os.getenv("OPENAI_API_KEY")
    or os.getenv("OPENAI_KEY")
    or os.getenv("OPENAI_API_TOKEN")
    or getattr(openai, "api_key", "")
    or ""
).strip()
openai_client = openai.OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
OPENAI_EXTRACT_MODEL = os.getenv("OPENAI_EXTRACT_MODEL", "gpt-4o-mini")
app=FastAPI()

JWT_ALGORITHM = "HS256"


def load_jwt_secret_key() -> str:
    configured_key = os.getenv("JWT_SECRET_KEY", "").strip()
    if configured_key:
        return configured_key

    if os.getenv("APP_ENV", "development").strip().lower() in {"prod", "production"}:
        raise RuntimeError("JWT_SECRET_KEY must be set in production")

    user_data_dir = os.getenv("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    secret_dir = os.path.join(user_data_dir, "BrokerApp")
    secret_path = os.path.join(secret_dir, "jwt_secret")
    try:
        os.makedirs(secret_dir, exist_ok=True)
        try:
            with open(secret_path, "x", encoding="ascii") as secret_file:
                secret_file.write(secrets.token_urlsafe(48))
        except FileExistsError:
            pass

        with open(secret_path, "r", encoding="ascii") as secret_file:
            secret_key = secret_file.read().strip()
        if not secret_key:
            raise RuntimeError("The saved development JWT secret is empty")
        return secret_key
    except OSError as exc:
        raise RuntimeError(
            "Could not load a persistent development JWT secret. Set JWT_SECRET_KEY "
            "in the environment and restart the backend."
        ) from exc


JWT_SECRET_KEY = load_jwt_secret_key()

JWT_ACCESS_TOKEN_EXPIRE_MINUTES = max(1, int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")))
JWT_REMEMBER_ME_EXPIRE_DAYS = max(1, int(os.getenv("JWT_REMEMBER_ME_EXPIRE_DAYS", "30")))


def create_access_token(user_id: int, remember_me: bool = True) -> str:
    expires_delta = (
        timedelta(days=JWT_REMEMBER_ME_EXPIRE_DAYS)
        if remember_me
        else timedelta(minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    now = datetime.utcnow()
    return jwt.encode(
        {
            "sub": str(user_id),
            "jti": str(uuid4()),
            "iat": now,
            "exp": now + expires_delta,
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )


def parse_csv_env(name: str, default: str = "") -> List[str]:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        raw = default
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]


def env_flag(name: str, default: bool = False) -> bool:
    value = str(os.getenv(name, "1" if default else "0")).strip().lower()
    return value in {"1", "true", "yes", "on"}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOADS_DIR = os.path.join(BASE_DIR, "..", "uploads")
EXTRACT_UPLOADS_DIR = os.path.join(UPLOADS_DIR, "extract-properties")
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(EXTRACT_UPLOADS_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOADS_DIR), name="uploads")

# DB readiness flag used by startup and health checks.
DB_READY = True


def initialize_database() -> bool:
    try:
        Base.metadata.create_all(bind=engine)
        Property.metadata.create_all(bind=engine)
        return True
    except SQLAlchemyError as exc:
        print(f"[DB INIT] Database unavailable during startup: {exc}")
        return False


DB_READY = initialize_database()

# Include Owner Router
app.include_router(owners.router)


PropertyUpdateSchema.model_rebuild()

AREA_CONVERSION_TO_SQFT = {
    "Sq Ft": 1,
    "Sq Yards": 9,
    "Gaj": 9,
    "Marla": 272.25,
    "Kanal": 5445,
    "Bigha": 27225,
}


def convert_area_to_sqft(area_value, area_unit):
    try:
        numeric_area = float(area_value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid area value")

    if numeric_area <= 0:
        raise HTTPException(status_code=400, detail="Area must be greater than 0")

    factor = AREA_CONVERSION_TO_SQFT.get(area_unit, 1)
    return round(numeric_area * factor, 2)


def ensure_property_columns():
    inspector = inspect(engine)
    if "properties" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("properties")}
    statements = []

    if "area_input" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN area_input DOUBLE PRECISION")
    if "area_unit" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN area_unit VARCHAR(30) DEFAULT 'Sq Ft'")
    if "area_sqft" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN area_sqft DOUBLE PRECISION")
    if "owner_name" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN owner_name VARCHAR(120) DEFAULT ''")
    if "owner_phone" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN owner_phone VARCHAR(30) DEFAULT ''")
    if "owner_notes" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN owner_notes TEXT DEFAULT ''")
    if "owner_email" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN owner_email VARCHAR(120) DEFAULT ''")
    if "owner_address" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN owner_address VARCHAR(255) DEFAULT ''")
    if "media_images" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN media_images TEXT DEFAULT '[]'")
    if "media_videos" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN media_videos TEXT DEFAULT '[]'")
    if "date" not in existing_columns:
        statements.append("ALTER TABLE properties ADD COLUMN date DATE DEFAULT CURRENT_DATE")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))

        # Backfill date safely for old rows; wrapped for compatibility across SQL dialects.
        try:
            connection.execute(text("UPDATE properties SET date = CURRENT_DATE WHERE date IS NULL"))
        except Exception:
            pass


def ensure_client_columns():
    inspector = inspect(engine)
    if "Clients" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("Clients")}
    statements = []

    if "budget_min" not in existing_columns:
        statements.append("ALTER TABLE Clients ADD COLUMN budget_min VARCHAR(40) DEFAULT ''")
    if "budget_max" not in existing_columns:
        statements.append("ALTER TABLE Clients ADD COLUMN budget_max VARCHAR(40) DEFAULT ''")
    if "address" not in existing_columns:
        statements.append("ALTER TABLE Clients ADD COLUMN address VARCHAR(255) DEFAULT ''")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))


def ensure_owner_columns():
    inspector = inspect(engine)
    if "owners" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("owners")}
    statements = []

    if "address" not in existing_columns:
        statements.append("ALTER TABLE owners ADD COLUMN address VARCHAR(255) DEFAULT ''")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))


def ensure_signup_columns():
    inspector = inspect(engine)
    if "Signup" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("Signup")}
    statements = []

    if "phone_number" not in existing_columns:
        statements.append("ALTER TABLE Signup ADD COLUMN phone_number VARCHAR(20)")
    if "company_name" not in existing_columns:
        statements.append("ALTER TABLE Signup ADD COLUMN company_name VARCHAR(120) DEFAULT ''")
    if "rera_number" not in existing_columns:
        statements.append("ALTER TABLE Signup ADD COLUMN rera_number VARCHAR(120) DEFAULT ''")
    if "cities_operated_in" not in existing_columns:
        statements.append("ALTER TABLE Signup ADD COLUMN cities_operated_in VARCHAR(255) DEFAULT ''")
    if "referral_code" not in existing_columns:
        statements.append("ALTER TABLE Signup ADD COLUMN referral_code VARCHAR(50) DEFAULT ''")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))


def ensure_cobroke_columns():
    inspector = inspect(engine)
    if "cobroke" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("cobroke")}
    statements = []

    if "created_at" not in existing_columns:
        statements.append("ALTER TABLE cobroke ADD COLUMN created_at DATETIME")
    if "posted_by_user_id" not in existing_columns:
        statements.append("ALTER TABLE cobroke ADD COLUMN posted_by_user_id INTEGER")
    if "posted_by_name" not in existing_columns:
        statements.append("ALTER TABLE cobroke ADD COLUMN posted_by_name VARCHAR(120) DEFAULT 'Co-Broke Broker'")
    if "notes" not in existing_columns:
        statements.append("ALTER TABLE cobroke ADD COLUMN notes TEXT DEFAULT ''")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))

        if "created_at" not in existing_columns:
            try:
                connection.execute(text("UPDATE cobroke SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
            except Exception:
                pass
        if "posted_by_name" not in existing_columns:
            try:
                connection.execute(text("UPDATE cobroke SET posted_by_name = 'Co-Broke Broker' WHERE posted_by_name IS NULL OR posted_by_name = ''"))
            except Exception:
                pass
        if "notes" not in existing_columns:
            try:
                connection.execute(text("UPDATE cobroke SET notes = '' WHERE notes IS NULL"))
            except Exception:
                pass


def ensure_cobroke_match_columns():
    inspector = inspect(engine)
    if "cobroke_matches" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("cobroke_matches")}
    statements = []

    if "clicked_note" not in existing_columns:
        statements.append("ALTER TABLE cobroke_matches ADD COLUMN clicked_note TEXT DEFAULT ''")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))

        if "clicked_note" not in existing_columns:
            try:
                connection.execute(text("UPDATE cobroke_matches SET clicked_note = '' WHERE clicked_note IS NULL"))
            except Exception:
                pass


def ensure_bulk_upload_document_columns():
    inspector = inspect(engine)
    if "bulk_upload_documents" not in inspector.get_table_names():
        return

    existing_columns = {column["name"] for column in inspector.get_columns("bulk_upload_documents")}
    statements = []

    if "uploaded_by_user_id" not in existing_columns:
        statements.append("ALTER TABLE bulk_upload_documents ADD COLUMN uploaded_by_user_id INTEGER")
    if "uploaded_by_name" not in existing_columns:
        statements.append("ALTER TABLE bulk_upload_documents ADD COLUMN uploaded_by_name VARCHAR(120) DEFAULT 'Broker'")

    with engine.begin() as connection:
        for stmt in statements:
            connection.execute(text(stmt))

        if "uploaded_by_name" not in existing_columns:
            try:
                connection.execute(text("UPDATE bulk_upload_documents SET uploaded_by_name = 'Broker' WHERE uploaded_by_name IS NULL OR uploaded_by_name = ''"))
            except Exception:
                pass


@app.on_event("startup")
def startup_tasks():
    global DB_READY
    if not DB_READY:
        DB_READY = initialize_database()
    if not DB_READY:
        print("[DB INIT] Skipping migration helpers because database is unavailable.")
        return
    try:
        ensure_property_columns()
        ensure_client_columns()
        ensure_client_chat_demo_records()
        ensure_owner_columns()
        ensure_signup_columns()
        ensure_cobroke_columns()
        ensure_cobroke_match_columns()
        ensure_bulk_upload_document_columns()
    except SQLAlchemyError as exc:
        DB_READY = False
        print(f"[DB INIT] Startup migration helpers failed: {exc}")


def ensure_client_chat_demo_records():
    db = SessionLocal()
    try:
        if db.query(Client.id).first() is not None:
            return

        db.add_all(
            [
                Client(
                    name="Demo Client 1",
                    phone="0000000001",
                    address="Demo address 1",
                    property_type="Apartment",
                    configuration="2 BHK",
                    preferred_location="Central District",
                    budget_min="5000000",
                    budget_max="8000000",
                    status="New Lead",
                    notes="Sample record for testing live client chat.",
                ),
                Client(
                    name="Demo Client 2",
                    phone="0000000002",
                    address="Demo address 2",
                    property_type="House",
                    configuration="3 BHK",
                    preferred_location="North District",
                    budget_min="9000000",
                    budget_max="14000000",
                    status="Looking",
                    notes="Sample record for testing live client chat.",
                ),
                Client(
                    name="Demo Client 3",
                    phone="0000000003",
                    address="Demo address 3",
                    property_type="Plot",
                    configuration="Any",
                    preferred_location="West District",
                    budget_min="3000000",
                    budget_max="6000000",
                    status="New Lead",
                    notes="Sample record for testing live client chat.",
                ),
            ]
        )
        db.commit()
        print("[CLIENT CHAT] Added sample clients because the client list was empty.")
    except SQLAlchemyError:
        db.rollback()
        raise
    finally:
        db.close()
#Password hashing setup
pwd_context=CryptContext(schemes=["bcrypt_sha256"],deprecated="auto")

class PropertyUpdateSchema(BaseModel):
    property_type: Optional[str] = None
    listing_type: Optional[str] = None
    location: Optional[str] = None
    configuration: Optional[str] = None
    area: Optional[float] = None
    area_input: Optional[float] = None
    area_unit: Optional[str] = None
    area_sqft: Optional[float] = None
    owner_name: Optional[str] = None
    owner_phone: Optional[str] = None
    owner_full_name: Optional[str] = None
    owner_phone_number: Optional[str] = None
    owner_whatsapp_number: Optional[str] = None
    owner_relationship: Optional[str] = None
    owner_type: Optional[str] = None
    owner_minimum_acceptable_price: Optional[float] = None
    owner_available_for_site_visits: Optional[bool] = None
    owner_vacant_possession: Optional[bool] = None
    owner_contact_status: Optional[str] = None
    owner_notes: Optional[str] = None
    owner_email: Optional[str] = None
    owner_address: Optional[str] = None
    media_images: Optional[str] = None
    media_videos: Optional[str] = None
    price: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    date: Optional[dt_date] = None

    class Config:
        from_attributes = True   
def hash_password(password:str):
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        raise HTTPException(
            status_code=400,
            detail="Password too long. Use 72 bytes or fewer when encoded as UTF-8.",
        )
    return pwd_context.hash(password)


cors_origins = parse_csv_env("CORS_ALLOWED_ORIGINS", "*")
default_lan_origin_regex = (
    r"^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|"
    r"192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})(:\d+)?$"
)
cors_origin_regex = str(
    os.getenv("CORS_ALLOWED_ORIGIN_REGEX", default_lan_origin_regex)
).strip() or default_lan_origin_regex
cors_is_wildcard = "*" in cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if cors_is_wildcard else cors_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=False if cors_is_wildcard else env_flag("CORS_ALLOW_CREDENTIALS", True),
    allow_methods=parse_csv_env("CORS_ALLOW_METHODS", "*"),
    allow_headers=parse_csv_env("CORS_ALLOW_HEADERS", "*"),
)


class ClientChatConnectionManager:
    def __init__(self):
        self.connections: Dict[int, Set[WebSocket]] = {}
        self.client_connections: Dict[int, int] = {}
        self.connection_roles: Dict[WebSocket, bool] = {}
        self.socket_tickets: Dict[str, Tuple[int, str, int, int, datetime]] = {}

    def issue_ticket(
        self,
        account_id: int,
        role: str,
        user_id: int,
        token_version: int,
    ) -> str:
        ticket = secrets.token_urlsafe(32)
        ticket_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        self.socket_tickets[ticket_hash] = (
            account_id,
            role,
            user_id,
            token_version,
            datetime.utcnow() + timedelta(seconds=60),
        )
        return ticket

    def consume_ticket(self, ticket: str) -> Optional[Tuple[int, str, int, int]]:
        ticket_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        now = datetime.utcnow()
        for expired_hash, value in list(self.socket_tickets.items()):
            if value[4] <= now:
                del self.socket_tickets[expired_hash]

        value = self.socket_tickets.pop(ticket_hash, None)
        if value is None or value[4] <= now:
            return None
        return value[0], value[1], value[2], value[3]

    async def connect(self, websocket: WebSocket, account_id: int, is_client: bool):
        await websocket.accept()
        self.connections.setdefault(account_id, set()).add(websocket)
        self.connection_roles[websocket] = is_client
        if is_client:
            self.client_connections[account_id] = self.client_connections.get(account_id, 0) + 1
        await self.broadcast(
            account_id,
            {"type": "presence", "online": self.client_connections.get(account_id, 0) > 0},
        )

    def disconnect(self, websocket: WebSocket, account_id: int):
        self.connections.get(account_id, set()).discard(websocket)
        if account_id in self.connections and not self.connections[account_id]:
            del self.connections[account_id]
        if self.connection_roles.pop(websocket, False):
            remaining = self.client_connections.get(account_id, 0) - 1
            if remaining > 0:
                self.client_connections[account_id] = remaining
            else:
                self.client_connections.pop(account_id, None)

    def is_client_online(self, account_id: int) -> bool:
        return self.client_connections.get(account_id, 0) > 0

    async def broadcast(self, account_id: int, payload: dict):
        for connection in list(self.connections.get(account_id, set())):
            try:
                await connection.send_json(payload)
            except (OSError, RuntimeError, WebSocketDisconnect):
                self.disconnect(connection, account_id)


client_chat_manager = ClientChatConnectionManager()


@app.middleware("http")
async def require_jwt_authentication(request: Request, call_next):
    path = request.url.path
    public_paths = {
        "/",
        "/login/",
        "/signup/",
        "/client-chat/activate",
        "/client-chat/login",
        "/docs",
        "/openapi.json",
        "/redoc",
    }
    if (
        request.method == "OPTIONS"
        or path in public_paths
        or path.startswith(("/docs/", "/redoc/", "/uploads/"))
        or path == "/uploads"
    ):
        return await call_next(request)

    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return JSONResponse(
            status_code=401,
            content={"detail": "Authentication required"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or expired authentication token"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    if claims.get("token_type") == "client_chat":
        if not path.startswith("/client-chat/"):
            return JSONResponse(
                status_code=403,
                content={"detail": "Client chat tokens cannot access broker endpoints"},
            )

        try:
            account_id = int(claims["client_chat_account_id"])
            token_version = int(claims["token_version"])
        except (KeyError, TypeError, ValueError):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or expired authentication token"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        db = SessionLocal()
        try:
            account = (
                db.query(ClientChatAccount)
                .filter(ClientChatAccount.id == account_id)
                .first()
            )
        except SQLAlchemyError:
            return JSONResponse(
                status_code=503,
                content={"detail": "Authentication service temporarily unavailable"},
            )
        finally:
            db.close()

        if (
            account is None
            or not account.is_active
            or account.password_hash is None
            or account.token_version != token_version
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or expired authentication token"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        request.state.chat_role = "client"
        request.state.client_chat_account_id = account.id
        request.state.user_id = account.broker_user_id
        return await call_next(request)

    try:
        user_id = int(claims["sub"])
        token_id = str(claims["jti"])
        if user_id <= 0:
            raise ValueError("Invalid user id")
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or expired authentication token"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    db = SessionLocal()
    try:
        is_revoked = db.query(RevokedToken).filter(RevokedToken.jti == token_id).first() is not None
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"detail": "Authentication service temporarily unavailable"},
        )
    finally:
        db.close()

    if is_revoked:
        return JSONResponse(
            status_code=401,
            content={"detail": "Authentication token has been revoked"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    request.state.user_id = user_id
    request.state.jwt_id = token_id
    request.state.jwt_exp = claims["exp"]
    request.state.chat_role = "broker"
    return await call_next(request)

def get_db():
    db=SessionLocal()
    try:
        yield db
    finally:
        db.close()

#Verfify Password...
def verify_password(plain_password,hashed_password):
    try:
        return pwd_context.verify(plain_password,hashed_password)
    except (UnknownHashError, TypeError):
        return False

# Pydantic schema for signup
class SignupCreate(BaseModel):
    name:str
    phone_number:str
    email:str
    password:str
    company_name: Optional[str] = ""
    rera_number: Optional[str] = ""
    cities_operated_in: Optional[str] = ""
    referral_code: Optional[str] = ""

# Pydantic schema for Login
class LoginRequest(BaseModel):
    email:str
    password:str
    remember_me: bool = True


class ClientChatActivationRequest(BaseModel):
    invite_token: str
    password: str


class ClientChatLoginRequest(BaseModel):
    account_id: int
    password: str


def create_client_chat_token(account: ClientChatAccount) -> str:
    now = datetime.utcnow()
    return jwt.encode(
        {
            "token_type": "client_chat",
            "client_chat_account_id": account.id,
            "token_version": account.token_version,
            "iat": now,
            "exp": now + timedelta(hours=12),
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )


class ClientCreateSchema(BaseModel):
    name: str
    phone: str
    address: str
    property_type: Optional[str] = "Any type"
    configuration: Optional[str] = "Any"
    preferred_location: Optional[str] = ""
    budget_min: Optional[str] = ""
    budget_max: Optional[str] = ""
    status: Optional[str] = "New Lead"
    notes: Optional[str] = ""


class FollowUpCreateSchema(BaseModel):
    client_name: str
    phone: str
    note: Optional[str] = ""
    reminder_date: Optional[dt_date] = None
    status: Optional[str] = "Pending"


class FollowUpUpdateSchema(BaseModel):
    client_name: Optional[str] = None
    phone: Optional[str] = None
    note: Optional[str] = None
    reminder_date: Optional[dt_date] = None
    status: Optional[str] = None


class CoBrokeCreateSchema(BaseModel):
    property_type: str
    listing_type: str
    location: str
    configuration: str
    status: str
    area_input: float
    area_unit: str = "Sq Ft"
    area_sqft: float
    price: str
    notes: Optional[str] = ""
    posted_by_user_id: Optional[int] = None
    posted_by_name: Optional[str] = None


class CoBrokeMatchClickSchema(BaseModel):
    clicked_by_user_id: Optional[int] = None
    clicked_by_name: Optional[str] = None
    clicked_by_phone: Optional[str] = None
    clicked_note: Optional[str] = ""


def normalize_phone_digits(value: Optional[str]) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def resolve_signup_user(
    db: Session,
    user_id: Optional[int] = None,
    name: Optional[str] = None,
    phone: Optional[str] = None,
) -> Optional[Signup]:
    if user_id:
        by_id = db.query(Signup).filter(Signup.id == user_id).first()
        if by_id:
            return by_id

    normalized_name = (name or "").strip()
    if normalized_name:
        by_name = db.query(Signup).filter(func.lower(Signup.name) == normalized_name.lower()).first()
        if by_name:
            return by_name

    normalized_phone = normalize_phone_digits(phone)
    if normalized_phone:
        by_phone = db.query(Signup).filter(Signup.phone_number == normalized_phone).first()
        if by_phone:
            return by_phone

    return None


def resolve_clicker_signup_user(
    db: Session,
    user_id: Optional[int] = None,
    name: Optional[str] = None,
    phone: Optional[str] = None,
) -> Optional[Signup]:
    db_user = resolve_signup_user(db, user_id=user_id, name=name, phone=phone)
    if db_user:
        return db_user

    normalized_name = (name or "").strip().lower()
    normalized_phone = normalize_phone_digits(phone)
    # Legacy fallback: generic clicker rows with no identity should show signup defaults.
    if not normalized_phone and normalized_name in {"", "broker", "co-broke broker"}:
        return db.query(Signup).order_by(Signup.id.desc()).first()

    return None
    



class ClientUpdateSchema(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    property_type: Optional[str] = None
    configuration: Optional[str] = None
    preferred_location: Optional[str] = None
    budget_min: Optional[str] = None
    budget_max: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class BrokerSettingSchema(BaseModel):
    account_email: Optional[str] = ""
    name: Optional[str] = ""
    phone: Optional[str] = ""
    tagline: Optional[str] = ""
    office_address: Optional[str] = ""
    signature_mark: Optional[str] = ""
    notes: Optional[str] = ""


class AiMatcherSearchSchema(BaseModel):
    query: str

# Root endpoint
@app.get("/")
def root():
    return {"message":"FastAPI is running"}


def _chunk_text(text: str, chunk_size: int = 18):
    for index in range(0, len(text), chunk_size):
        yield text[index : index + chunk_size]


def _strip_json_code_fences(text: str) -> str:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()

    if cleaned.startswith("[") or cleaned.startswith("{"):
        return cleaned

    match = re.search(r"(\[.*\]|\{.*\})", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()

    return cleaned


def _extract_phone_from_text(text: str) -> str:
    content = str(text or "")
    # Prefer Indian 10-digit mobile-like numbers starting 6-9.
    match = re.search(r"\b([6-9]\d{9})\b", content)
    if match:
        return match.group(1)
    # Fallback: collect digits from any long pattern.
    alt = re.search(r"\b(\d{10,12})\b", re.sub(r"\D", " ", content))
    return alt.group(1) if alt else ""


def _extract_area_sqft_from_text(text: str):
    content = str(text or "").lower()
    # Matches: 2200sqft, 2200 sq ft, 2200 sqft.
    match = re.search(r"\b(\d{2,6}(?:\.\d+)?)\s*(sq\.?\s*ft|sqft)\b", content)
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def _extract_amenities_from_text(text: str):
    content = str(text or "").lower()
    known_amenities = [
        "gym",
        "pool",
        "club",
        "park",
        "lift",
        "parking",
        "security",
        "power backup",
        "modular kitchen",
    ]
    found = []
    for amenity in known_amenities:
        if re.search(rf"\b{re.escape(amenity)}\b", content):
            found.append(amenity)
    return found


def _postprocess_extracted_properties(data, source_text: str):
    if not isinstance(data, list):
        return data

    default_area_sqft = _extract_area_sqft_from_text(source_text)
    default_phone = _extract_phone_from_text(source_text)
    default_amenities = _extract_amenities_from_text(source_text)

    normalized = []
    for item in data:
        if not isinstance(item, dict):
            normalized.append(item)
            continue

        phone = str(item.get("owner_phone") or item.get("contact_number") or "").strip()
        if not phone:
            phone = default_phone

        area_sqft = item.get("area_sqft")
        if area_sqft in (None, "", 0):
            area_sqft = default_area_sqft

        amenities = item.get("amenities")
        if isinstance(amenities, str):
            amenities = [a.strip() for a in amenities.split(",") if a.strip()]
        if not isinstance(amenities, list) or not amenities:
            amenities = default_amenities

        item["owner_phone"] = phone
        item["contact_number"] = phone
        item["area_sqft"] = area_sqft
        item["amenities"] = amenities
        normalized.append(item)

    return normalized


def _validate_extracted_properties(data):
    if not isinstance(data, list):
        return data, {"total": 0, "valid": 0, "invalid": 0}

    required_fields = ["owner_name", "owner_phone", "location", "area_sqft"]
    validated = []
    valid_count = 0

    for item in data:
        if not isinstance(item, dict):
            validated.append(item)
            continue

        owner_name = str(item.get("owner_name") or "").strip()
        owner_phone = str(item.get("owner_phone") or item.get("contact_number") or "").strip()
        location = str(item.get("location") or "").strip()
        area_sqft = item.get("area_sqft")

        missing_fields = []
        if not owner_name:
            missing_fields.append("owner_name")
        if not owner_phone:
            missing_fields.append("owner_phone")
        if not location:
            missing_fields.append("location")
        if area_sqft in (None, "", 0):
            missing_fields.append("area_sqft")

        item["missing_fields"] = missing_fields
        item["is_valid"] = len(missing_fields) == 0
        if item["is_valid"]:
            valid_count += 1
        validated.append(item)

    total = len([entry for entry in validated if isinstance(entry, dict)])
    summary = {
        "total": total,
        "valid": valid_count,
        "invalid": max(total - valid_count, 0),
        "required_fields": required_fields,
    }
    return validated, summary


def _extract_properties_without_llm(text_content: str):
    content = str(text_content or "")
    if not content.strip():
        return []

    # Split into loose blocks and parse each block as one candidate record.
    chunks = [
        chunk.strip()
        for chunk in re.split(r"\n\s*\n+", content)
        if chunk.strip() and not chunk.strip().startswith("### File:")
    ]

    property_type_rules = [
        ("Industrial", r"\b(factory|manufacturing|warehouse|godown|industrial|cold\s*storage|shed)\b"),
        ("Commercial", r"\b(shop|office|showroom|sco|hall|hotel|restaurant|complex|retail|booth)\b"),
        ("Land / Plot", r"\b(plot|land|farm\s*land|agricultural)\b"),
        ("Residential", r"\b(apartment|flat|kothi|villa|house|duplex|bungalow|penthouse|pg|studio|bhk)\b"),
    ]
    configuration_pattern = re.compile(
        r"\b(studio|\d\s*bhk(?:\s*\+\s*\d\s*servant)?|single\s*unit|double\s*unit|triple\s*unit|corner\s*unit|other|small|medium|large)\b",
        flags=re.IGNORECASE,
    )
    floor_pattern = re.compile(r"\b(?:floor|flr)\s*[:\-]?\s*([a-z0-9+\- ]+)\b", flags=re.IGNORECASE)
    location_hint_pattern = re.compile(
        r"\b(sector\s*\d+[a-z-]*|phase\s*\d+[a-z-]*|mohali|chandigarh|zirakpur|kharar|panchkula|chamba|aerocity|banikhet|baltana)\b",
        flags=re.IGNORECASE,
    )
    area_pattern = re.compile(r"\b(\d{2,7}(?:\.\d+)?)\s*(sq\.?\s*ft|sqft)\b", flags=re.IGNORECASE)
    price_pattern = re.compile(r"(?:₹|rs\.?\s*)\s*([\d,.]+\s*(?:l|lac|lakh|cr|crore)?(?:\s*/\s*mo)?)", flags=re.IGNORECASE)
    phone_pattern = re.compile(r"\b([6-9]\d{9})\b")
    owner_with_phone_pattern = re.compile(r"([A-Za-z][A-Za-z .]{1,80})\s+([6-9]\d{9})")

    records = []
    for chunk in chunks:
        lowered = chunk.lower()

        property_type = "Residential"
        for label, pattern in property_type_rules:
            if re.search(pattern, lowered):
                property_type = label
                break

        config_match = configuration_pattern.search(chunk)
        configuration = config_match.group(1).strip().upper().replace("  ", " ") if config_match else ""

        floor_match = floor_pattern.search(chunk)
        floor = floor_match.group(1).strip() if floor_match else ""

        area_match = area_pattern.search(chunk)
        area_sqft = None
        if area_match:
            try:
                area_sqft = float(area_match.group(1))
            except (TypeError, ValueError):
                area_sqft = None

        amenities = _extract_amenities_from_text(chunk)

        price_match = price_pattern.search(chunk)
        price = price_match.group(1).strip() if price_match else ""

        negotiable = bool(re.search(r"\b(negotiable|flexible|nego)\b", lowered))

        owner_phone = ""
        owner_name = ""

        owner_line_match = owner_with_phone_pattern.search(chunk)
        if owner_line_match:
            owner_name = owner_line_match.group(1).strip(" :-")
            owner_phone = owner_line_match.group(2).strip()

        if not owner_phone:
            phone_match = phone_pattern.search(chunk)
            if phone_match:
                owner_phone = phone_match.group(1)

        if not owner_name:
            named_owner = re.search(r"\bowner\s*[:\-]\s*([A-Za-z][A-Za-z .]{1,80})", chunk, flags=re.IGNORECASE)
            if named_owner:
                owner_name = named_owner.group(1).strip()

        location = ""
        explicit_location = re.search(r"\blocation\s*[:\-]\s*([^\n,]{3,120})", chunk, flags=re.IGNORECASE)
        if explicit_location:
            location = explicit_location.group(1).strip()
        else:
            hint = location_hint_pattern.search(chunk)
            if hint:
                location = hint.group(0).strip()

        status_note = ""
        status_match = re.search(r"\b(hold|sold|rented|vacant|urgent)\b", lowered)
        if status_match:
            status_note = status_match.group(1).upper()

        record = {
            "property_type": property_type,
            "configuration": configuration,
            "location": location,
            "floor": floor,
            "area_sqft": area_sqft,
            "amenities": amenities,
            "price": price,
            "negotiable": negotiable,
            "owner_name": owner_name,
            "owner_phone": owner_phone,
            "status_note": status_note,
        }

        # Keep only chunks that look like at least one property signal.
        has_signal = bool(
            record["owner_phone"]
            or record["area_sqft"]
            or record["location"]
            or record["price"]
        )
        if has_signal:
            records.append(record)

    return records


async def _openai_extract_with_retry(prompt: str, max_attempts: int = 3):
    if openai_client is None:
        raise HTTPException(status_code=500, detail="OPENAI_API_KEY is not configured on server")

    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            return openai_client.chat.completions.create(
                model=OPENAI_EXTRACT_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                timeout=45,
            )
        except openai.OpenAIError as exc:
            last_exc = exc
            status_code = getattr(exc, "status_code", None)
            is_retryable = status_code in (408, 429, 500, 502, 503, 504) or status_code is None
            if attempt < max_attempts and is_retryable:
                await asyncio.sleep(0.7 * attempt)
                continue
            break

    if last_exc is not None:
        status_code = getattr(last_exc, "status_code", None)
        request_id = getattr(last_exc, "request_id", None)
        if status_code and 400 <= status_code < 500 and status_code != 429:
            raise HTTPException(
                status_code=400,
                detail=f"OpenAI request rejected ({status_code}): {last_exc}",
            )

        detail = f"OpenAI request failed after retries: {last_exc}"
        if request_id:
            detail = f"{detail} | request_id={request_id}"
        raise HTTPException(status_code=502, detail=detail)

    raise HTTPException(status_code=502, detail="OpenAI request failed unexpectedly")


def _build_llc_answer(query: str) -> str:
    return (
        f"Here is a fast structured answer for: {query}. "
        "I reviewed the request, grouped the important points, and turned them into a clean response. "
        "Use this pattern for broker workflows: state the answer first, add the key details, then end with a clear next step. "
        "If you want, I can also adapt this into a shorter WhatsApp reply or a more formal client note."
    )


@app.post("/llc/stream")
async def llc_stream(payload: dict):
    query = str(payload.get("query") or payload.get("message") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Query is required")

    answer = _build_llc_answer(query)
    sources = ["LLC Stream Demo", "BrokerApp Query Formatter"]

    async def event_generator():
        progress_steps = [
            {
                "event": "progress",
                "data": {
                    "status": "running",
                    "step": 1,
                    "total_steps": 5,
                    "code": "ROUTING",
                    "label": "Classifying the question",
                    "topic": "broker_query",
                    "agent": "router_agent",
                    "steps_executed": ["route_query"],
                    "agent_making_in_background": ["router_agent"],
                },
            },
            {
                "event": "progress",
                "data": {
                    "status": "running",
                    "step": 2,
                    "total_steps": 5,
                    "code": "ROUTED",
                    "label": "Matched query to response shape",
                    "topic": "broker_query",
                    "agent": "retrieval_agent",
                    "steps_executed": ["route_query", "retrieval_planning"],
                    "agent_making_in_background": ["retrieval_agent"],
                },
            },
            {
                "event": "progress",
                "data": {
                    "status": "running",
                    "step": 3,
                    "total_steps": 5,
                    "code": "PLANNED",
                    "label": "Retrieval scope planned",
                    "topic": "broker_query",
                    "agent": "retrieval_agent",
                    "steps_executed": ["route_query", "retrieval_planning"],
                    "agent_making_in_background": ["retrieval_agent", "policy_agent"],
                },
            },
            {
                "event": "progress",
                "data": {
                    "status": "running",
                    "step": 4,
                    "total_steps": 5,
                    "code": "AGENT_STARTED",
                    "label": "Policy agent is working on the answer",
                    "topic": "broker_query",
                    "agent": "policy_agent",
                    "steps_executed": ["route_query", "retrieval_planning", "agent_execution"],
                    "agent_making_in_background": ["policy_agent"],
                },
            },
            {
                "event": "progress",
                "data": {
                    "status": "running",
                    "step": 5,
                    "total_steps": 5,
                    "code": "FINALIZING",
                    "label": "Validating answer and attaching sources",
                    "topic": "broker_query",
                    "agent": "policy_agent",
                    "steps_executed": ["route_query", "retrieval_planning", "agent_execution", "finalize"],
                    "agent_making_in_background": ["policy_agent"],
                },
            },
        ]

        for step in progress_steps:
            yield f"data: {json.dumps(step)}\n\n"
            await asyncio.sleep(0.08)

        for chunk in _chunk_text(answer, 14):
            yield f"data: {json.dumps({'event': 'token', 'data': {'chunk': chunk}})}\n\n"
            await asyncio.sleep(0.03)

        final_payload = {
            "event": "done",
            "data": {
            "answer": answer,
                "source": sources[0],
                "sources": sources,
                "context": "broker_query",
                "progress_feedback": [
                    "steps_executed",
                    "route_query",
                    "retrieval_planning",
                    "agent_execution",
                    "finalize",
                ],
                "agents_working_in_background": ["router_agent", "retrieval_agent", "policy_agent"],
                "time_taken_seconds": round(len(answer) / 80, 2),
            },
        }
        yield f"data: {json.dumps(final_payload)}\n\n"
        yield 'data: {"event":"done","data":{"message":"stream_completed"}}\n\n'

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

#FollowUp Endpoint


def serialize_followup(record):
    status_value = record.status.value if hasattr(record.status, "value") else str(record.status)
    return {
        "id": record.id,
        "client_name": record.client_name,
        "phone": record.phone,
        "note": record.note,
        "reminder_date": record.reminder_date.isoformat() if record.reminder_date else "",
        "status": status_value,
    }


def normalize_followup_status(status: Optional[str]) -> StatusEnum:
    status_map = {
        "pending": StatusEnum.pending,
        "today": StatusEnum.pending,
        "overdue": StatusEnum.pending,
        "done": StatusEnum.completed,
        "completed": StatusEnum.completed,
        "cancelled": StatusEnum.cancelled,
        "canceled": StatusEnum.cancelled,
    }
    status_key = (status or "Pending").strip().lower()
    return status_map.get(status_key, StatusEnum.pending)


VALID_OWNER_CONTACT_STATUSES = ["Not Contacted", "Contacted Recently", "Follow Up Needed", "At Risk"]


def _to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "on"}
    return bool(value)


def _to_float_or_none(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _upsert_owner_for_property(db: Session, property_id: int, payload: dict):
    owner_full_name = str(payload.get("owner_full_name") or payload.get("owner_name") or "").strip()
    owner_phone_number = str(payload.get("owner_phone_number") or payload.get("owner_phone") or "").strip()
    owner_address = str(payload.get("owner_address") or payload.get("address") or "").strip()

    if not owner_full_name or not owner_phone_number or not owner_address:
        return

    owner_record = (
        db.query(Owner)
        .filter(Owner.property_id == property_id)
        .order_by(Owner.id.desc())
        .first()
    )
    is_new_owner = owner_record is None
    if is_new_owner:
        owner_record = Owner(property_id=property_id)

    owner_record.full_name = owner_full_name
    owner_record.phone_number = owner_phone_number
    owner_record.address = owner_address
    owner_record.whatsapp_number = str(payload.get("owner_whatsapp_number") or "").strip() or None
    owner_record.relationship = str(payload.get("owner_relationship") or "Owner").strip() or "Owner"
    owner_record.owner_type = str(payload.get("owner_type") or "Individual").strip() or "Individual"
    owner_record.minimum_acceptable_price = _to_float_or_none(payload.get("owner_minimum_acceptable_price"))
    owner_record.available_for_site_visits = _to_bool(payload.get("owner_available_for_site_visits"), False)
    owner_record.vacant_possession = _to_bool(payload.get("owner_vacant_possession"), False)
    owner_record.notes = str(payload.get("owner_notes") or "").strip() or None

    requested_status = str(payload.get("owner_contact_status") or owner_record.contact_status or "Not Contacted").strip()
    if requested_status not in VALID_OWNER_CONTACT_STATUSES:
        requested_status = "Not Contacted"
    owner_record.contact_status = requested_status
    owner_record.last_contacted = datetime.utcnow() if requested_status != "Not Contacted" else None

    if is_new_owner:
        db.add(owner_record)


@app.get("/followups/")
def get_followups(db: Session = Depends(get_db)):
    records = db.query(FollowUpModel).order_by(FollowUpModel.id.desc()).all()
    return {"followups": [serialize_followup(record) for record in records]}

@app.post("/followups/")
def create_followup(followup: FollowUpCreateSchema, db: Session = Depends(get_db)):
    if not followup.client_name.strip() or not followup.phone.strip():
        raise HTTPException(status_code=400, detail="Client name and phone are required fields")

    status_value = normalize_followup_status(followup.status)

    new_followup = FollowUpModel(
        client_name=followup.client_name.strip(),
        phone=followup.phone.strip(),
        note=followup.note or "",
        reminder_date=followup.reminder_date or dt_date.today(),
        status=status_value,
    )

    db.add(new_followup)
    db.commit()
    db.refresh(new_followup)
    return {"message": "Follow-up created successfully", "followup": serialize_followup(new_followup)}


@app.put("/followups/{followup_id}")
def update_followup(followup_id: int, followup_data: FollowUpUpdateSchema, db: Session = Depends(get_db)):
    record = db.query(FollowUpModel).filter(FollowUpModel.id == followup_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Follow-up not found")

    update_data = followup_data.dict(exclude_unset=True)

    if "client_name" in update_data:
        client_name = (update_data.get("client_name") or "").strip()
        if not client_name:
            raise HTTPException(status_code=400, detail="Client name cannot be empty")
        record.client_name = client_name

    if "phone" in update_data:
        phone = (update_data.get("phone") or "").strip()
        if not phone:
            raise HTTPException(status_code=400, detail="Phone cannot be empty")
        record.phone = phone

    if "note" in update_data:
        record.note = (update_data.get("note") or "").strip()

    if "reminder_date" in update_data and update_data.get("reminder_date"):
        record.reminder_date = update_data.get("reminder_date")

    if "status" in update_data:
        record.status = normalize_followup_status(update_data.get("status"))

    db.commit()
    db.refresh(record)
    return {"message": "Follow-up updated successfully", "followup": serialize_followup(record)}


@app.delete("/followups/{followup_id}")
def delete_followup(followup_id: int, db: Session = Depends(get_db)):
    record = db.query(FollowUpModel).filter(FollowUpModel.id == followup_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Follow-up not found")

    db.delete(record)
    db.commit()
    return {"message": "Follow-up deleted successfully"}



    
    

#Signup Endpoint...

@app.post("/signup/")
def signup(user:SignupCreate,db:Session=Depends(get_db)):
    # Check if email already exists
    normalized_email = user.email.strip().lower()
    existing_user=db.query(Signup).filter(func.lower(Signup.email)==normalized_email).first()
    print("Existing user object:", existing_user)
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")

    phone_number = user.phone_number.strip()
    if not phone_number:
        raise HTTPException(status_code=400, detail="Phone number is required")

    normalized_phone = "".join(ch for ch in phone_number if ch.isdigit())
    if len(normalized_phone) != 10:
        raise HTTPException(status_code=400, detail="Phone number must be 10 digits")

    existing_phone = db.query(Signup).filter(Signup.phone_number == normalized_phone).first()
    if existing_phone:
        raise HTTPException(status_code=400, detail="Phone number already registered")

    if len((user.password or "").strip()) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    # Hash password before saving
    hashed_pw = hash_password(user.password)
    new_user=Signup(
        name=user.name.strip(),
        phone_number=normalized_phone,
        email=normalized_email,
        company_name=(user.company_name or "").strip(),
        rera_number=(user.rera_number or "").strip(),
        cities_operated_in=(user.cities_operated_in or "").strip(),
        referral_code=(user.referral_code or "").strip(),
        password=hashed_pw,
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    

    return {"message":"User Created sucessfully","user_id":new_user.id, "name": new_user.name}


@app.post("/login/")
def login(user:LoginRequest,db:Session=Depends(get_db)):

    db_user=db.query(Signup).filter(Signup.email==user.email.strip().lower()).first()
    if not db_user:
        raise HTTPException(status_code=400,detail="Invalid email or password")
    if not verify_password(user.password,db_user.password):
        raise HTTPException(status_code=400,detail="Invalid email or password")

    access_token = create_access_token(db_user.id, user.remember_me)
    expires_in = (
        JWT_REMEMBER_ME_EXPIRE_DAYS * 24 * 60 * 60
        if user.remember_me
        else JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60
    )
    return {
        "message": "Login Sucessfully",
        "user_id": db_user.id,
        "name": db_user.name,
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
    }


@app.post("/logout/")
def logout(request: Request, db: Session = Depends(get_db)):
    token_id = request.state.jwt_id
    db.query(RevokedToken).filter(RevokedToken.expires_at < datetime.utcnow()).delete(synchronize_session=False)
    revoked_token = db.query(RevokedToken).filter(RevokedToken.jti == token_id).first()
    if revoked_token is None:
        db.add(
            RevokedToken(
                jti=token_id,
                expires_at=datetime.utcfromtimestamp(request.state.jwt_exp),
            )
        )
        db.commit()

    return {"message": "Logged out successfully"}


@app.get("/dashboard/profile/{user_id}")
def get_dashboard_profile(user_id: int, db: Session = Depends(get_db)):
    db_user = db.query(Signup).filter(Signup.id == user_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    return {
        "user_id": db_user.id,
        "name": db_user.name,
        "phone_number": db_user.phone_number,
        "email": db_user.email,
        "company_name": db_user.company_name,
        "rera_number": db_user.rera_number,
        "cities_operated_in": db_user.cities_operated_in,
    }


@app.get("/signup/records")
def get_signup_records(db: Session = Depends(get_db)):
    users = db.query(Signup).order_by(Signup.id.desc()).all()
    return {
        "records": [
            {
                "user_id": user.id,
                "name": (user.name or "").strip(),
                "phone_number": (user.phone_number or "").strip(),
                "company_name": (user.company_name or "").strip(),
                "rera_number": (user.rera_number or "").strip(),
            }
            for user in users
        ]
    }


@app.get("/dashboard/summary")
def get_dashboard_summary(db: Session = Depends(get_db)):
    today = dt_date.today()
    start_of_month = today.replace(day=1)
    start_of_week = today - timedelta(days=today.weekday())

    total_properties = db.query(func.count(Property.id)).scalar() or 0
    available_properties = (
        db.query(func.count(Property.id))
        .filter(func.lower(func.coalesce(Property.status, "")) == "available")
        .scalar()
        or 0
    )

    deals_this_month = (
        db.query(func.count(Property.id))
        .filter(
            func.lower(func.coalesce(Property.status, "")) == "sold",
            Property.date >= start_of_month,
            Property.date <= today,
        )
        .scalar()
        or 0
    )

    deals_this_week = (
        db.query(func.count(Property.id))
        .filter(
            func.lower(func.coalesce(Property.status, "")) == "sold",
            Property.date >= start_of_week,
            Property.date <= today,
        )
        .scalar()
        or 0
    )

    total_clients = db.query(func.count(Client.id)).scalar() or 0
    total_owners = db.query(func.count(Owner.id)).scalar() or 0
    followups_pending = (
        db.query(func.count(FollowUpModel.id))
        .filter(FollowUpModel.status == StatusEnum.pending)
        .scalar()
        or 0
    )

    return {
        "total_properties": total_properties,
        "available_properties": available_properties,
        "deals_this_month": deals_this_month,
        "active_clients": total_clients,
        "deals_this_week": deals_this_week,
        "followups_pending": followups_pending,
        "total_owners": total_owners,
    }


# @app.post("/clients/")
# def create_client(client: ClientCreateSchema, db: Session = Depends(get_db)):
#     if not client.name.strip() or not client.phone.strip():
#         raise HTTPException(status_code=400, detail="name and phone are required")

#     new_client = Client(
#         name=client.name.strip(),
#         phone=client.phone.strip(),
#         property_type=client.property_type or "Any type",
#         configuration=client.configuration or "Any",
#         preferred_location=client.preferred_location or "",
#         budget_min=client.budget_min or "",
#         budget_max=client.budget_max or "",
#         status=client.status or "New Lead",
#         notes=client.notes or "",
#     )

#     db.add(new_client)
#     db.commit()
#     db.refresh(new_client)
#     return {"message": "Client created successfully", "client": new_client}


@app.post("/clients/")
def create_client(client:ClientCreateSchema,db:Session=Depends(get_db)):
    if not client.name.strip() or not client.phone.strip() or not client.address.strip():
        raise HTTPException(status_code=400,detail="name, phone and address are required fields")

    normalized_phone = client.phone.strip()
    normalized_address = client.address.strip()

    existing_phone = db.query(Client).filter(Client.phone == normalized_phone).first()
    if existing_phone:
        raise HTTPException(status_code=400, detail="Client with this phone number already exists")

    existing_address = db.query(Client).filter(
        func.lower(Client.address) == normalized_address.lower()
    ).first()
    if existing_address:
        raise HTTPException(status_code=400, detail="Client with this address already exists")
    
    new_client=Client(
        name=client.name.strip(),
        phone=normalized_phone,
        address=normalized_address,
        property_type=client.property_type or "Any type",
        configuration=client.configuration or "Any",
        preferred_location=client.preferred_location or "",
        budget_min=client.budget_min or "",
        # budget_max=client.budget_max or "",
        budget_max=client.budget_max or "",
        status=client.status or "New Lead",
        notes=client.notes or  "",
    )
    db.add(new_client)
    db.commit()
    db.refresh(new_client)
    return {"message":"Client Created sucessfully","client":new_client}
    



# @app.get("/clients/")
# def get_clients(db: Session = Depends(get_db)):
#     clients = db.query(Client).order_by(Client.id.desc()).all()
#     return {"clients": clients}

@app.get("/clients_records/")
def get_clients(db:Session=Depends(get_db)):
    clients=db.query(Client).order_by(Client.id.desc()).all()
    return{"clients":clients}


@app.put("/clients/{id}")
def update_client(id: int, client_data: ClientUpdateSchema, db: Session = Depends(get_db)):
    db_client = db.query(Client).filter(Client.id == id).first()
    if not db_client:
        raise HTTPException(status_code=404, detail="Client not found")

    update_data = client_data.dict(exclude_unset=True)

    if "phone" in update_data:
        new_phone = (update_data.get("phone") or "").strip()
        if not new_phone:
            raise HTTPException(status_code=400, detail="Phone cannot be empty")
        phone_conflict = db.query(Client).filter(Client.phone == new_phone, Client.id != id).first()
        if phone_conflict:
            raise HTTPException(status_code=400, detail="Client with this phone number already exists")
        update_data["phone"] = new_phone

    if "address" in update_data:
        new_address = (update_data.get("address") or "").strip()
        if not new_address:
            raise HTTPException(status_code=400, detail="Address cannot be empty")
        address_conflict = db.query(Client).filter(
            func.lower(Client.address) == new_address.lower(),
            Client.id != id,
        ).first()
        if address_conflict:
            raise HTTPException(status_code=400, detail="Client with this address already exists")
        update_data["address"] = new_address

    for key, value in update_data.items():
        setattr(db_client, key, value)

    db.commit()
    db.refresh(db_client)
    return {"message": "Client updated successfully", "client": db_client}


@app.delete("/clients/{id}")
def delete_client(id: int, db: Session = Depends(get_db)):
    db_client = db.query(Client).filter(Client.id == id).first()
    if not db_client:
        raise HTTPException(status_code=404, detail="Client not found")

    chat_account_ids = [
        account_id
        for (account_id,) in db.query(ClientChatAccount.id)
        .filter(ClientChatAccount.client_id == id)
        .all()
    ]
    if chat_account_ids:
        db.query(ClientChatMessage).filter(
            ClientChatMessage.account_id.in_(chat_account_ids)
        ).delete(synchronize_session=False)
        db.query(ClientChatAccount).filter(
            ClientChatAccount.id.in_(chat_account_ids)
        ).delete(synchronize_session=False)

    db.delete(db_client)
    db.commit()
    return {"message": "Client deleted successfully"}


@app.post("/clients/{client_id}/chat-invite")
def create_client_chat_invite(
    client_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    broker_user_id = request.state.user_id
    broker = db.query(Signup).filter(Signup.id == broker_user_id).first()
    if broker is None:
        raise HTTPException(status_code=401, detail="Broker account not found")

    client = db.query(Client).filter(Client.id == client_id).first()
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")

    account = (
        db.query(ClientChatAccount)
        .filter(
            ClientChatAccount.client_id == client_id,
            ClientChatAccount.broker_user_id == broker_user_id,
        )
        .first()
    )
    if account is None:
        account = ClientChatAccount(client_id=client_id, broker_user_id=broker_user_id)
        db.add(account)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            account = (
                db.query(ClientChatAccount)
                .filter(
                    ClientChatAccount.client_id == client_id,
                    ClientChatAccount.broker_user_id == broker_user_id,
                )
                .first()
            )
            if account is None:
                raise

    invite_token = secrets.token_urlsafe(32)
    account.invite_token_hash = hashlib.sha256(invite_token.encode("utf-8")).hexdigest()
    account.invite_expires_at = datetime.utcnow() + timedelta(hours=72)
    db.commit()

    return {
        "account_id": account.id,
        "invite_token": invite_token,
        "expires_at": account.invite_expires_at.isoformat(),
    }


@app.post("/client-chat/activate")
def activate_client_chat_account(
    activation: ClientChatActivationRequest,
    db: Session = Depends(get_db),
):
    if len(activation.password.encode("utf-8")) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 bytes")
    if len(activation.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer")

    invite_hash = hashlib.sha256(activation.invite_token.encode("utf-8")).hexdigest()
    account = (
        db.query(ClientChatAccount)
        .filter(ClientChatAccount.invite_token_hash == invite_hash)
        .first()
    )
    if (
        account is None
        or not account.is_active
        or account.invite_expires_at is None
        or account.invite_expires_at <= datetime.utcnow()
    ):
        raise HTTPException(status_code=400, detail="This chat invitation is invalid or expired")

    client = db.query(Client).filter(Client.id == account.client_id).first()
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")

    account.password_hash = hash_password(activation.password)
    account.invite_token_hash = None
    account.invite_expires_at = None
    account.token_version += 1
    account.failed_login_attempts = 0
    account.locked_until = None
    db.commit()

    return {
        "access_token": create_client_chat_token(account),
        "token_type": "Bearer",
        "account_id": account.id,
        "client_id": account.client_id,
        "name": client.name,
    }


@app.post("/client-chat/login")
def login_client_chat_account(
    credentials: ClientChatLoginRequest,
    db: Session = Depends(get_db),
):
    account = (
        db.query(ClientChatAccount)
        .filter(ClientChatAccount.id == credentials.account_id)
        .first()
    )
    if account is None or not account.is_active or not account.password_hash:
        raise HTTPException(status_code=401, detail="Invalid client ID or password")

    now = datetime.utcnow()
    if account.locked_until is not None and account.locked_until > now:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.")

    if not verify_password(credentials.password, account.password_hash):
        account.failed_login_attempts += 1
        if account.failed_login_attempts >= 5:
            account.failed_login_attempts = 0
            account.locked_until = now + timedelta(minutes=15)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid client ID or password")

    client = db.query(Client).filter(Client.id == account.client_id).first()
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")

    account.failed_login_attempts = 0
    account.locked_until = None
    db.commit()
    return {
        "access_token": create_client_chat_token(account),
        "token_type": "Bearer",
        "account_id": account.id,
        "client_id": account.client_id,
        "name": client.name,
    }


@app.get("/client-chat/me")
def get_client_chat_profile(request: Request, db: Session = Depends(get_db)):
    if request.state.chat_role != "client":
        raise HTTPException(status_code=403, detail="Client chat account required")

    account = (
        db.query(ClientChatAccount)
        .filter(ClientChatAccount.id == request.state.client_chat_account_id)
        .first()
    )
    if account is None:
        raise HTTPException(status_code=401, detail="Client chat account not found")
    client = db.query(Client).filter(Client.id == account.client_id).first()
    broker = db.query(Signup).filter(Signup.id == account.broker_user_id).first()
    if client is None or broker is None:
        raise HTTPException(status_code=404, detail="Chat profile not found")
    return {
        "account_id": account.id,
        "client_id": client.id,
        "client_name": client.name,
        "broker_name": broker.name,
    }


@app.get("/client-chat/accounts")
def get_client_chat_accounts(request: Request, db: Session = Depends(get_db)):
    if request.state.chat_role != "broker":
        raise HTTPException(status_code=403, detail="Broker account required")

    broker_user_id = request.state.user_id
    if db.query(Signup.id).filter(Signup.id == broker_user_id).first() is None:
        raise HTTPException(status_code=401, detail="Broker account not found")

    clients = db.query(Client).order_by(Client.name.asc()).all()
    existing_accounts = {
        account.client_id: account
        for account in db.query(ClientChatAccount)
        .filter(ClientChatAccount.broker_user_id == broker_user_id)
        .all()
    }
    created_accounts = False
    for client in clients:
        if client.id not in existing_accounts:
            db.add(
                ClientChatAccount(
                    client_id=client.id,
                    broker_user_id=broker_user_id,
                )
            )
            created_accounts = True
    if created_accounts:
        try:
            db.commit()
        except IntegrityError:
            db.rollback()

    accounts = (
        db.query(ClientChatAccount, Client)
        .join(Client, Client.id == ClientChatAccount.client_id)
        .filter(ClientChatAccount.broker_user_id == broker_user_id)
        .order_by(Client.name.asc())
        .all()
    )
    return [
        {
            "account_id": account.id,
            "client_id": client.id,
            "client_name": client.name,
            "phone": client.phone,
            "is_online": client_chat_manager.is_client_online(account.id),
            "is_activated": bool(account.password_hash),
            "invite_expires_at": (
                account.invite_expires_at.isoformat()
                if account.invite_expires_at
                else None
            ),
        }
        for account, client in accounts
    ]


@app.get("/client-chat/accounts/{account_id}/messages")
def get_client_chat_messages(
    account_id: int,
    request: Request,
    limit: int = Query(100, ge=1, le=200),
    db: Session = Depends(get_db),
):
    account = (
        db.query(ClientChatAccount)
        .filter(ClientChatAccount.id == account_id, ClientChatAccount.is_active.is_(True))
        .first()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="Chat not found")

    if request.state.chat_role == "client":
        if request.state.client_chat_account_id != account.id:
            raise HTTPException(status_code=403, detail="This chat is not available")
    elif account.broker_user_id != request.state.user_id:
        raise HTTPException(status_code=403, detail="This chat is not available")

    messages = (
        db.query(ClientChatMessage)
        .filter(ClientChatMessage.account_id == account.id)
        .order_by(ClientChatMessage.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": message.id,
            "sender_type": message.sender_type,
            "sender_user_id": message.sender_user_id,
            "text": message.text,
            "created_at": message.created_at.isoformat(),
        }
        for message in reversed(messages)
    ]


@app.post("/client-chat/accounts/{account_id}/socket-ticket")
def create_client_chat_socket_ticket(
    account_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    account = (
        db.query(ClientChatAccount)
        .filter(ClientChatAccount.id == account_id, ClientChatAccount.is_active.is_(True))
        .first()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="Chat not found")

    if request.state.chat_role == "client":
        if request.state.client_chat_account_id != account.id:
            raise HTTPException(status_code=403, detail="This chat is not available")
        role = "client"
    else:
        broker = db.query(Signup).filter(Signup.id == request.state.user_id).first()
        if broker is None:
            raise HTTPException(status_code=401, detail="Broker account not found")
        if account.broker_user_id != broker.id:
            raise HTTPException(status_code=403, detail="This chat is not available")
        role = "broker"

    return {
        "ticket": client_chat_manager.issue_ticket(
            account.id,
            role,
            account.broker_user_id,
            account.token_version,
        )
    }


@app.websocket("/ws/client-chat/{account_id}")
async def client_chat_websocket(
    websocket: WebSocket,
    account_id: int,
    ticket: str = Query(...),
):
    ticket_data = client_chat_manager.consume_ticket(ticket)
    if ticket_data is None or ticket_data[0] != account_id:
        await websocket.close(code=4401)
        return

    ticket_account_id, role, broker_user_id, token_version = ticket_data
    db = SessionLocal()
    connected = False
    try:
        account = (
            db.query(ClientChatAccount)
            .filter(
                ClientChatAccount.id == ticket_account_id,
                ClientChatAccount.is_active.is_(True),
            )
            .first()
        )
        if (
            account is None
            or account.broker_user_id != broker_user_id
            or account.token_version != token_version
        ):
            await websocket.close(code=4403)
            return

        if role == "client" and not account.password_hash:
            await websocket.close(code=4401)
            return

        client = db.query(Client).filter(Client.id == account.client_id).first()
        if client is None:
            await websocket.close(code=4404)
            return

        await client_chat_manager.connect(websocket, account.id, role == "client")
        connected = True
        while True:
            try:
                data = await websocket.receive_json()
            except ValueError:
                await websocket.send_json({"type": "error", "detail": "Message must be valid JSON"})
                continue

            message_text = data.get("text") if isinstance(data, dict) else None
            if not isinstance(message_text, str) or not message_text.strip():
                await websocket.send_json({"type": "error", "detail": "Message text is required"})
                continue
            if len(message_text) > 4000:
                await websocket.send_json({"type": "error", "detail": "Message cannot exceed 4000 characters"})
                continue

            message = ClientChatMessage(
                account_id=account.id,
                sender_type=role,
                sender_user_id=broker_user_id if role == "broker" else None,
                text=message_text.strip(),
            )
            try:
                db.add(message)
                db.commit()
                db.refresh(message)
            except SQLAlchemyError as exc:
                db.rollback()
                print(f"[CLIENT CHAT] Message save failed: {exc}")
                await websocket.send_json(
                    {"type": "error", "detail": "Message could not be saved"}
                )
                continue

            await client_chat_manager.broadcast(
                account.id,
                {
                    "type": "new_message",
                    "id": message.id,
                    "account_id": account.id,
                    "sender_type": message.sender_type,
                    "sender_user_id": message.sender_user_id,
                    "text": message.text,
                    "created_at": message.created_at.isoformat(),
                },
            )
    except WebSocketDisconnect:
        pass
    finally:
        if connected:
            client_chat_manager.disconnect(websocket, account_id)
            await client_chat_manager.broadcast(
                account_id,
                {
                    "type": "presence",
                    "online": client_chat_manager.is_client_online(account_id),
                },
            )
        db.close()


# # @app.get("/settings/profile")
# # def get_settings_profile(db: Session = Depends(get_db)):
# #     profile = db.query(BrokerSetting).first()
# #     if not profile:
# #         profile = BrokerSetting(
# #             account_email="",
# #             name="",
# #             phone="",
# #             tagline="",
# #             office_address="",
# #             signature_mark="",
# #             notes="",
# #         )
# #         db.add(profile)
# #         db.commit()
# #         db.refresh(profile)

# #     return {"profile": profile}


# # @app.put("/settings/profile")
# # def update_settings_profile(payload: BrokerSettingSchema, db: Session = Depends(get_db)):
#     profile = db.query(BrokerSetting).first()
#     if not profile:
#         profile = BrokerSetting()
#         db.add(profile)

#     for key, value in payload.dict(exclude_unset=True).items():
#         setattr(profile, key, value or "")

#     db.commit()
#     db.refresh(profile)
#     return {"message": "Settings updated successfully", "profile": profile}

@app.post("/add-property/")
def add_property(property:dict,db:Session=Depends(get_db)):     
    try:
        owner_name = str(property.get("owner_full_name") or property.get("owner_name") or "").strip()
        owner_phone = str(property.get("owner_phone_number") or property.get("owner_phone") or "").strip()
        owner_notes = str(property.get("owner_notes") or "").strip()
        owner_address = str(property.get("owner_address") or property.get("address") or "").strip()

        raw_area = property.get("area_input", property.get("area"))
        area_unit = property.get("area_unit") or "Sq Ft"
        area_sqft = convert_area_to_sqft(raw_area, area_unit)
        incoming_date = property.get("date")
        property_date = dt_date.today()
        if isinstance(incoming_date, str) and incoming_date.strip():
            property_date = dt_date.fromisoformat(incoming_date.strip())
        elif isinstance(incoming_date, dt_date):
            property_date = incoming_date

        new_property=Property(
        property_type=property.get("property_type"),
        listing_type=property.get("listing_type"),
        location=property.get("location"),
        configuration=property.get("configuration"),
        status=property.get("status"),
        area=area_sqft,
        area_input=float(raw_area),
        area_unit=area_unit,
        area_sqft=area_sqft,
        owner_name=owner_name,
        owner_phone=owner_phone,
        owner_notes=owner_notes,
        owner_email=property.get("owner_email") or "",
        owner_address=owner_address,
        media_images="[]",
        media_videos="[]",
        price=property.get("price"),
        notes=property.get("notes"),
        date=property_date,
    )
        db.add(new_property)
        db.commit()
        db.refresh(new_property)

        if owner_name or owner_phone or owner_address:
            owner_payload = {
                **property,
                "owner_full_name": owner_name,
                "owner_phone_number": owner_phone,
                "owner_notes": owner_notes,
                "owner_address": owner_address,
            }
            _upsert_owner_for_property(db, new_property.id, owner_payload)
            db.commit()

        return {"message":"Property added sucessfully","property_id":new_property.id}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error adding property: {str(e)}")


@app.post("/cobroke/")
def add_cobroke(payload: CoBrokeCreateSchema, db: Session = Depends(get_db)):
    try:
        posted_by_name = (payload.posted_by_name or "").strip() or "Co-Broke Broker"
        posted_by_user_id = payload.posted_by_user_id

        if posted_by_user_id:
            db_user = db.query(Signup).filter(Signup.id == posted_by_user_id).first()
            if db_user and (db_user.name or "").strip():
                posted_by_name = db_user.name.strip()
        elif (payload.posted_by_name or "").strip():
            requested_name = payload.posted_by_name.strip()
            db_user = db.query(Signup).filter(func.lower(Signup.name) == requested_name.lower()).first()
            if db_user:
                posted_by_user_id = db_user.id
                posted_by_name = (db_user.name or requested_name).strip()
            else:
                posted_by_name = requested_name

        new_item = CoBroke(
            property_type=payload.property_type,
            listing_type=payload.listing_type,
            location=payload.location,
            configuration=payload.configuration,
            status=payload.status,
            area_input=payload.area_input,
            area_unit=payload.area_unit,
            area_sqft=payload.area_sqft,
            price=payload.price,
            notes=(payload.notes or "").strip(),
            posted_by_user_id=posted_by_user_id,
            posted_by_name=posted_by_name,
            created_at=datetime.now(),
        )
        db.add(new_item)
        db.commit()
        db.refresh(new_item)
        return {
            "message": "CoBroke posted successfully",
            "cobroke_id": new_item.id,
            "posted_by_user_id": new_item.posted_by_user_id,
            "posted_by_name": new_item.posted_by_name,
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error posting cobroke: {str(e)}")


@app.get("/cobroke/")
def get_cobroke(db: Session = Depends(get_db)):
    try:
        records = db.query(CoBroke).order_by(CoBroke.id.desc()).all()
        return {"cobroke": records}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error fetching cobroke records: {str(e)}")


@app.get("/cobroke/myposts/{posted_by_user_id}")
def get_cobroke_by_user(
    posted_by_user_id: int,
    posted_by_name: Optional[str] = None,
    db: Session = Depends(get_db),
):
    try:
        query = db.query(CoBroke)

        normalized_name = (posted_by_name or "").strip()
        if posted_by_user_id > 0:
            if normalized_name:
                query = query.filter(
                    or_(
                        CoBroke.posted_by_user_id == posted_by_user_id,
                        func.lower(func.coalesce(CoBroke.posted_by_name, "")) == normalized_name.lower(),
                    )
                )
            else:
                query = query.filter(CoBroke.posted_by_user_id == posted_by_user_id)
        elif normalized_name:
            query = query.filter(func.lower(func.coalesce(CoBroke.posted_by_name, "")) == normalized_name.lower())
        else:
            return {
                "posted_by_user_id": posted_by_user_id,
                "count": 0,
                "cobroke": [],
            }

        records = query.order_by(CoBroke.id.desc()).all()
        return {
            "posted_by_user_id": posted_by_user_id,
            "count": len(records),
            "cobroke": records,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error fetching my posts: {str(e)}")


@app.post("/cobroke/{cobroke_id}/match-click")
def record_cobroke_match_click(
    cobroke_id: int,
    payload: CoBrokeMatchClickSchema,
    db: Session = Depends(get_db),
):
    try:
        post_record = db.query(CoBroke).filter(CoBroke.id == cobroke_id).first()
        if not post_record:
            raise HTTPException(status_code=404, detail="CoBroke post not found")

        clicked_by_user_id = payload.clicked_by_user_id
        clicked_by_name = (payload.clicked_by_name or "").strip()
        clicked_by_phone = normalize_phone_digits(payload.clicked_by_phone)
        clicked_note = (payload.clicked_note or "").strip()

        db_user = resolve_clicker_signup_user(
            db,
            user_id=clicked_by_user_id,
            name=clicked_by_name,
            phone=clicked_by_phone,
        )
        if db_user:
            clicked_by_user_id = db_user.id
            if (db_user.name or "").strip():
                clicked_by_name = db_user.name.strip()
            db_user_phone = normalize_phone_digits(db_user.phone_number)
            if db_user_phone:
                clicked_by_phone = db_user_phone

        if not clicked_by_name:
            clicked_by_name = "Broker"

        duplicate_query = db.query(CoBrokeMatch).filter(CoBrokeMatch.cobroke_id == cobroke_id)
        if clicked_by_user_id:
            duplicate_query = duplicate_query.filter(CoBrokeMatch.clicked_by_user_id == clicked_by_user_id)
        else:
            duplicate_query = duplicate_query.filter(
                CoBrokeMatch.clicked_by_name == clicked_by_name,
                CoBrokeMatch.clicked_by_phone == clicked_by_phone,
            )

        existing = duplicate_query.first()
        if existing:
            if clicked_note and (existing.clicked_note or "").strip() != clicked_note:
                existing.clicked_note = clicked_note
                db.commit()
            return {
                "message": "Match click already recorded",
                "match_id": existing.id,
            }

        new_match = CoBrokeMatch(
            cobroke_id=cobroke_id,
            clicked_on_post_user_id=post_record.posted_by_user_id,
            clicked_on_post_name=post_record.posted_by_name or "",
            clicked_by_user_id=clicked_by_user_id,
            clicked_by_name=clicked_by_name,
            clicked_by_phone=clicked_by_phone,
            clicked_note=clicked_note,
            created_at=datetime.utcnow(),
        )

        db.add(new_match)
        db.commit()
        db.refresh(new_match)

        return {
            "message": "Match click recorded",
            "match_id": new_match.id,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error recording match click: {str(e)}")


@app.get("/cobroke/matches/for-post/{cobroke_id}")
def get_cobroke_matches_for_post(cobroke_id: int, db: Session = Depends(get_db)):
    try:
        matches = (
            db.query(CoBrokeMatch)
            .filter(CoBrokeMatch.cobroke_id == cobroke_id)
            .order_by(CoBrokeMatch.created_at.desc(), CoBrokeMatch.id.desc())
            .all()
        )
        response_rows = []
        for record in matches:
            clicked_name = record.clicked_by_name or "Broker"
            clicked_phone = record.clicked_by_phone or ""
            clicked_company_name = ""
            clicked_rera_number = ""
            db_user = resolve_clicker_signup_user(
                db,
                user_id=record.clicked_by_user_id,
                name=record.clicked_by_name,
                phone=record.clicked_by_phone,
            )
            if db_user:
                if (db_user.name or "").strip():
                    clicked_name = db_user.name.strip()
                db_user_phone = normalize_phone_digits(db_user.phone_number)
                if db_user_phone:
                    clicked_phone = db_user_phone
                clicked_company_name = (db_user.company_name or "").strip()
                clicked_rera_number = (db_user.rera_number or "").strip()

            response_rows.append(
                {
                    "id": record.id,
                    "cobroke_id": record.cobroke_id,
                    "clicked_by_user_id": db_user.id if db_user else record.clicked_by_user_id,
                    "clicked_by_name": clicked_name,
                    "clicked_by_phone": clicked_phone,
                    "clicked_note": (record.clicked_note or "").strip(),
                    "clicked_by_company_name": clicked_company_name,
                    "clicked_by_rera_number": clicked_rera_number,
                    "created_at": record.created_at,
                }
            )

        return {
            "cobroke_id": cobroke_id,
            "count": len(response_rows),
            "matches": response_rows,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error fetching post matches: {str(e)}")


@app.get("/cobroke/matches/for-user/{posted_by_user_id}")
def get_cobroke_matches_for_user(posted_by_user_id: int, db: Session = Depends(get_db)):
    try:
        matches = (
            db.query(CoBrokeMatch)
            .filter(CoBrokeMatch.clicked_on_post_user_id == posted_by_user_id)
            .order_by(CoBrokeMatch.created_at.desc(), CoBrokeMatch.id.desc())
            .all()
        )

        response_rows = []
        for record in matches:
            post_record = db.query(CoBroke).filter(CoBroke.id == record.cobroke_id).first()
            clicked_name = record.clicked_by_name or "Broker"
            clicked_phone = record.clicked_by_phone or ""
            clicked_company_name = ""
            clicked_rera_number = ""
            db_user = resolve_clicker_signup_user(
                db,
                user_id=record.clicked_by_user_id,
                name=record.clicked_by_name,
                phone=record.clicked_by_phone,
            )
            if db_user:
                if (db_user.name or "").strip():
                    clicked_name = db_user.name.strip()
                db_user_phone = normalize_phone_digits(db_user.phone_number)
                if db_user_phone:
                    clicked_phone = db_user_phone
                clicked_company_name = (db_user.company_name or "").strip()
                clicked_rera_number = (db_user.rera_number or "").strip()

            response_rows.append(
                {
                    "id": record.id,
                    "cobroke_id": record.cobroke_id,
                    "clicked_by_user_id": db_user.id if db_user else record.clicked_by_user_id,
                    "clicked_by_name": clicked_name,
                    "clicked_by_phone": clicked_phone,
                    "clicked_note": (record.clicked_note or "").strip(),
                    "clicked_by_company_name": clicked_company_name,
                    "clicked_by_rera_number": clicked_rera_number,
                    "created_at": record.created_at,
                    "post_title": (
                        f"{(post_record.configuration if post_record else '') or 'Property'} "
                        f"{(post_record.property_type if post_record else '') or ''}"
                    ).strip(),
                    "post_location": (post_record.location if post_record else "") or "-",
                    "post_budget": (post_record.price if post_record else "") or "-",
                }
            )

        return {
            "posted_by_user_id": posted_by_user_id,
            "count": len(response_rows),
            "matches": response_rows,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error fetching user matches: {str(e)}")


@app.get("/cobroke/matches/by-clicker/{clicked_by_user_id}")
def get_cobroke_matches_by_clicker(clicked_by_user_id: int, db: Session = Depends(get_db)):
    try:
        matches = (
            db.query(CoBrokeMatch)
            .filter(CoBrokeMatch.clicked_by_user_id == clicked_by_user_id)
            .order_by(CoBrokeMatch.created_at.desc(), CoBrokeMatch.id.desc())
            .all()
        )

        response_rows = []
        for record in matches:
            post_record = db.query(CoBroke).filter(CoBroke.id == record.cobroke_id).first()

            posted_by_name = (post_record.posted_by_name if post_record else "") or "Co-Broke Broker"
            posted_by_phone = ""
            posted_by_company_name = ""
            posted_by_rera_number = ""
            posted_by_user_id = post_record.posted_by_user_id if post_record else None
            if posted_by_user_id:
                owner_user = db.query(Signup).filter(Signup.id == posted_by_user_id).first()
                if owner_user:
                    if (owner_user.name or "").strip():
                        posted_by_name = owner_user.name.strip()
                    owner_phone = "".join(ch for ch in str(owner_user.phone_number or "") if ch.isdigit())
                    if owner_phone:
                        posted_by_phone = owner_phone
                    posted_by_company_name = (owner_user.company_name or "").strip()
                    posted_by_rera_number = (owner_user.rera_number or "").strip()

            response_rows.append(
                {
                    "id": record.id,
                    "cobroke_id": record.cobroke_id,
                    "created_at": record.created_at,
                    "property_title": (
                        f"{(post_record.configuration if post_record else '') or 'Property'} "
                        f"{(post_record.property_type if post_record else '') or ''}"
                    ).strip(),
                    "property_location": (post_record.location if post_record else "") or "-",
                    "property_budget": (post_record.price if post_record else "") or "-",
                    "posted_by_user_id": posted_by_user_id,
                    "posted_by_name": posted_by_name,
                    "posted_by_phone": posted_by_phone,
                    "posted_by_company_name": posted_by_company_name,
                    "posted_by_rera_number": posted_by_rera_number,
                }
            )

        return {
            "clicked_by_user_id": clicked_by_user_id,
            "count": len(response_rows),
            "matches": response_rows,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error fetching clicked properties: {str(e)}")


def parse_media_json(value):
    try:
        if not value:
            return []
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def save_upload_files(files, subfolder):
    saved_paths = []
    target_dir = os.path.join(UPLOADS_DIR, "properties", subfolder)
    os.makedirs(target_dir, exist_ok=True)

    for upload in files:
        if not upload or not upload.filename:
            continue
        _, extension = os.path.splitext(upload.filename)
        safe_ext = extension if extension else ""
        file_name = f"{uuid4().hex}{safe_ext}"
        file_path = os.path.join(target_dir, file_name)
        with open(file_path, "wb") as destination:
            destination.write(upload.file.read())
        relative_url = f"/uploads/properties/{subfolder}/{file_name}"
        saved_paths.append(relative_url)

    return saved_paths


@app.post("/properties/{property_id}/media")
def upload_property_media(
    property_id: int,
    images: Optional[List[UploadFile]] = File(default=None),
    videos: Optional[List[UploadFile]] = File(default=None),
    db: Session = Depends(get_db),
):
    db_property = db.query(Property).filter(Property.id == property_id).first()
    if not db_property:
        raise HTTPException(status_code=404, detail="Property not found")

    images = images or []
    videos = videos or []

    if len(images) > 4:
        raise HTTPException(status_code=400, detail="You can upload maximum 4 images at a time")
    if len(videos) > 1:
        raise HTTPException(status_code=400, detail="You can upload only 1 video at a time")

    saved_images = save_upload_files(images, "images")
    saved_videos = save_upload_files(videos, "videos")

    current_images = parse_media_json(db_property.media_images)
    current_videos = parse_media_json(db_property.media_videos)

    db_property.media_images = json.dumps([*current_images, *saved_images])
    db_property.media_videos = json.dumps([*current_videos, *saved_videos])

    db.commit()
    db.refresh(db_property)

    return {
        "message": "Media uploaded successfully" if saved_images or saved_videos else "No media files received",
        "media_images": parse_media_json(db_property.media_images),
        "media_videos": parse_media_json(db_property.media_videos),
    }


@app.post("/bulk-upload/documents")
def upload_bulk_documents(
    files: Optional[List[UploadFile]] = File(default=None),
    uploaded_by_user_id: Optional[int] = Form(default=None),
    uploaded_by_name: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
):
    files = files or []

    resolved_uploader_name = "Broker"
    if uploaded_by_user_id:
        db_user = db.query(Signup).filter(Signup.id == uploaded_by_user_id).first()
        if db_user and (db_user.name or "").strip():
            resolved_uploader_name = db_user.name.strip()
    elif (uploaded_by_name or "").strip():
        resolved_uploader_name = uploaded_by_name.strip()

    if not files:
        raise HTTPException(status_code=400, detail="Please select at least one PDF file")

    if len(files) > 4:
        raise HTTPException(status_code=400, detail="You can upload maximum 4 PDF files at a time")

    uploaded_documents = []
    uploaded_records = []

    for upload in files:
        if not upload or not upload.filename:
            continue

        file_name = upload.filename.strip()
        content_type = (upload.content_type or "").lower()
        if not file_name.lower().endswith(".pdf") and content_type != "application/pdf":
            raise HTTPException(status_code=400, detail="Only PDF files are allowed")

        file_data = upload.file.read()
        if not file_data:
            raise HTTPException(status_code=400, detail=f"File '{file_name}' is empty")

        document = BulkUploadDocument(
            filename=file_name,
            mime_type=upload.content_type or "application/pdf",
            file_size=len(file_data),
            file_data=file_data,
            uploaded_by_user_id=uploaded_by_user_id,
            uploaded_by_name=resolved_uploader_name,
        )
        db.add(document)
        db.flush()
        uploaded_documents.append(file_name)
        uploaded_records.append(
            {
                "id": document.id,
                "filename": document.filename,
                "file_size": document.file_size,
                "uploaded_by_name": document.uploaded_by_name,
            }
        )

    if not uploaded_documents:
        raise HTTPException(status_code=400, detail="No valid PDF files were provided")

    db.commit()

    return {
        "message": "File uploaded successfully" if len(uploaded_documents) == 1 else "Files uploaded successfully",
        "uploaded_files": uploaded_documents,
        "count": len(uploaded_documents),
        "uploaded_by": resolved_uploader_name,
        "documents": uploaded_records,
    }

#API to get all record from the data base;   
@app.get("/properties/")
def get_properties(db:Session=Depends(get_db)):
    properties=db.query(Property).all()
    return {"properties":properties}



#API to Delete particular record from the data base on the basis of id...;       
@app.delete("/properties/{id}")
def delete_property(id:int,db:Session=Depends(get_db)):
    db_property=db.query(Property).filter(Property.id==id).first()
    if not db_property:
        raise HTTPException(status_code=404,details="Propery not found");
    db.delete(db_property)
    db.commit()
    return {"message":"property Deleted succussfully"}

# API to update a particular record from the database by id.
@app.put("/properties/{id}")
def update_property(id:int, property:PropertyUpdateSchema, db:Session=Depends(get_db)):
    db_property = db.query(Property).filter(Property.id==id).first()
    if not db_property:
        raise HTTPException(status_code=404, detail="Property not found")
    update_data = property.dict(exclude_unset=True)
    if "area" in update_data or "area_unit" in update_data or "area_input" in update_data:
        raw_area = update_data.get(
            "area_input",
            update_data.get("area", db_property.area_input if db_property.area_input else db_property.area),
        )
        area_unit = update_data.get("area_unit", db_property.area_unit or "Sq Ft")
        area_sqft = convert_area_to_sqft(raw_area, area_unit)
        update_data["area"] = area_sqft
        update_data["area_input"] = float(raw_area)
        update_data["area_unit"] = area_unit
        update_data["area_sqft"] = area_sqft

    for key, value in update_data.items():
        setattr(db_property, key, value)

    owner_fields_present = any(
        key in update_data
        for key in [
            "owner_name",
            "owner_phone",
            "owner_notes",
            "owner_address",
            "owner_full_name",
            "owner_phone_number",
            "owner_whatsapp_number",
            "owner_relationship",
            "owner_type",
            "owner_minimum_acceptable_price",
            "owner_available_for_site_visits",
            "owner_vacant_possession",
            "owner_contact_status",
        ]
    )
    if owner_fields_present:
        owner_payload = {
            **update_data,
            "owner_name": update_data.get("owner_name", db_property.owner_name),
            "owner_phone": update_data.get("owner_phone", db_property.owner_phone),
            "owner_notes": update_data.get("owner_notes", db_property.owner_notes),
            "owner_address": update_data.get("owner_address", db_property.owner_address),
        }
        _upsert_owner_for_property(db, id, owner_payload)

    db.commit()
    db.refresh(db_property)
    return {"message":"Property updated successfully","property":db_property}

# API to get a record  from the database by id....


@app.get("/getproperties_id/{id}", response_model=PropertyResponseSchema)
def get_property(id: int, db: Session = Depends(get_db)):
   
    db_property = db.query(Property).filter(Property.id == id).first()
    if not db_property:
        raise HTTPException(status_code=404, detail="Property not found")
    return db_property


@app.patch("/properties/{id}")
def update_property(id: int, property_update: PropertyUpdateSchema, db: Session = Depends(get_db)):
    db_property = db.query(Property).filter(Property.id == id).first()
    if not db_property:
        raise HTTPException(status_code=404, detail="Property not found")

    # Only update fields that were sent
    update_data = property_update.dict(exclude_unset=True)

    if "area" in update_data or "area_unit" in update_data or "area_input" in update_data:
        raw_area = update_data.get(
            "area_input",
            update_data.get("area", db_property.area_input if db_property.area_input else db_property.area),
        )
        area_unit = update_data.get("area_unit", db_property.area_unit or "Sq Ft")
        area_sqft = convert_area_to_sqft(raw_area, area_unit)
        update_data["area"] = area_sqft
        update_data["area_input"] = float(raw_area)
        update_data["area_unit"] = area_unit
        update_data["area_sqft"] = area_sqft

    for key, value in update_data.items():
        setattr(db_property, key, value)

    owner_fields_present = any(
        key in update_data
        for key in [
            "owner_name",
            "owner_phone",
            "owner_notes",
            "owner_address",
            "owner_full_name",
            "owner_phone_number",
            "owner_whatsapp_number",
            "owner_relationship",
            "owner_type",
            "owner_minimum_acceptable_price",
            "owner_available_for_site_visits",
            "owner_vacant_possession",
            "owner_contact_status",
        ]
    )
    if owner_fields_present:
        owner_payload = {
            **update_data,
            "owner_name": update_data.get("owner_name", db_property.owner_name),
            "owner_phone": update_data.get("owner_phone", db_property.owner_phone),
            "owner_notes": update_data.get("owner_notes", db_property.owner_notes),
            "owner_address": update_data.get("owner_address", db_property.owner_address),
        }
        _upsert_owner_for_property(db, id, owner_payload)

    db.commit()
    db.refresh(db_property)
    return {"message": "Property updated successfully", "property": db_property}


@app.post("/ai-matcher/search")
def ai_matcher_search(payload: AiMatcherSearchSchema, db: Session = Depends(get_db)):
    query_text = (payload.query or "").strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query is required")

    words = [token for token in re.split(r"\s+", query_text) if token]
    patterns = [f"%{word}%" for word in words]

    property_columns = [
        Property.property_type,
        Property.listing_type,
        Property.location,
        Property.configuration,
        Property.status,
        Property.price,
        Property.notes,
        Property.owner_name,
        Property.owner_phone,
        Property.owner_notes,
        cast(Property.date, String),
    ]
    property_conditions = [
        column.ilike(pattern)
        for pattern in patterns
        for column in property_columns
    ]

    client_columns = [
        Client.name,
        Client.phone,
        Client.property_type,
        Client.configuration,
        Client.preferred_location,
        Client.budget_min,
        Client.budget_max,
        Client.status,
        Client.notes,
    ]
    client_conditions = [
        column.ilike(pattern)
        for pattern in patterns
        for column in client_columns
    ]

    properties = (
        db.query(Property)
        .filter(or_(*property_conditions))
        .order_by(Property.id.desc())
        .all()
        if property_conditions
        else []
    )
    clients = (
        db.query(Client)
        .filter(or_(*client_conditions))
        .order_by(Client.id.desc())
        .all()
        if client_conditions
        else []
    )

    property_results = [
        {
            "id": item.id,
            "property_type": item.property_type,
            "listing_type": item.listing_type,
            "configuration": item.configuration,
            "location": item.location,
            "price": item.price,
            "status": item.status,
            "owner_name": item.owner_name,
            "owner_phone": item.owner_phone,
            "date": item.date.isoformat() if item.date else None,
        }
        for item in properties
    ]

    client_results = [
        {
            "id": item.id,
            "name": item.name,
            "phone": item.phone,
            "property_type": item.property_type,
            "configuration": item.configuration,
            "preferred_location": item.preferred_location,
            "budget_min": item.budget_min,
            "budget_max": item.budget_max,
            "status": item.status,
        }
        for item in clients
    ]

    return {
        "query": query_text,
        "properties": property_results,
        "clients": client_results,
        "counts": {
            "properties": len(property_results),
            "clients": len(client_results),
            "total": len(property_results) + len(client_results),
        },
    }

@app.post("/extract-properties/")
async def extract_properties(
    file1: Optional[UploadFile] = File(default=None, description="PDF file 1"),
    file2: Optional[UploadFile] = File(default=None, description="PDF file 2"),
    file3: Optional[UploadFile] = File(default=None, description="PDF file 3"),
    file4: Optional[UploadFile] = File(default=None, description="PDF file 4"),
):
    files = [file for file in [file1, file2, file3, file4] if file is not None]

    if not files:
        raise HTTPException(status_code=400, detail="Please upload at least one PDF file")

    if len(files) > 4:
        raise HTTPException(status_code=400, detail="You can upload maximum 4 PDF files")

    combined_text_parts = []
    uploaded_file_names = []

    for file in files:
        file_name = (file.filename or "").strip()
        content_type = (file.content_type or "").lower()
        if not file_name:
            raise HTTPException(status_code=400, detail="File name is missing")

        if not file_name.lower().endswith(".pdf") and content_type != "application/pdf":
            raise HTTPException(status_code=400, detail=f"Only PDF files are allowed: {file_name}")

        pdf_bytes = await file.read()
        if not pdf_bytes:
            raise HTTPException(status_code=400, detail=f"File is empty: {file_name}")

        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Unable to read PDF: {file_name}") from exc

        page_text = []
        for page in doc:
            page_text.append(page.get_text())
        doc.close()

        uploaded_file_names.append(file_name)
        combined_text_parts.append(
            f"\n\n### File: {file_name}\n" + "\n".join(page_text)
        )

    text_content = "".join(combined_text_parts).strip()

   
    data = _extract_properties_without_llm(text_content)
    data = _postprocess_extracted_properties(data, text_content)
    data, validation_summary = _validate_extracted_properties(data)

    return {
        "uploaded_files": uploaded_file_names,
        "count": len(uploaded_file_names),
        "file_count": len(uploaded_file_names),
        "record_count": validation_summary.get("total", 0),
        "data": data,
        "validation_summary": validation_summary,
    }