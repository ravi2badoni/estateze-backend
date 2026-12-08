import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker,declarative_base

DB_ENGINE = os.getenv("DB_ENGINE", "mysql").strip().lower()

if os.getenv("DATABASE_URL"):
	DATABASE_URL = os.getenv("DATABASE_URL")
elif DB_ENGINE in {"mysql", "mariadb"}:
	DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
	DB_PORT = os.getenv("DB_PORT", "3306")
	DB_USER = os.getenv("DB_USER", "root")
	DB_PASSWORD = os.getenv("DB_PASSWORD", "")
	DB_NAME = os.getenv("DB_NAME", "builderbase")
	DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
else:
	DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
	DB_PORT = os.getenv("DB_PORT", "5432")
	DB_USER = os.getenv("DB_USER", "postgres")
	DB_PASSWORD = os.getenv("DB_PASSWORD", "")
	DB_NAME = os.getenv("DB_NAME", "builderbase")
	DATABASE_URL = f"postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

engine = create_engine(DATABASE_URL, echo=False, pool_pre_ping=True)
SessionLocal=sessionmaker(autocommit=False,autoflush=False,bind=engine)
Base= declarative_base()



def get_db():
	db = SessionLocal()
	try:
		yield db
	finally:
		db.close()

