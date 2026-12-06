"""Database: SQLite on your laptop, Postgres (Supabase) when DATABASE_URL is set."""
import os
from sqlalchemy import (Column, Date, DateTime, ForeignKey, Integer, LargeBinary, MetaData,
                        String, Table, Text, UniqueConstraint, create_engine, func, text)
from sqlalchemy.pool import NullPool

url = os.environ.get("DATABASE_URL", "").strip()
if url:
    url = url.replace("postgres://", "postgresql://", 1).replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url, poolclass=NullPool, connect_args={"prepare_threshold": None})
else:
    if os.environ.get("VERCEL"):
        raise RuntimeError("Set DATABASE_URL in Vercel > Settings > Environment Variables")
    engine = create_engine("sqlite:///" + os.path.join(os.path.dirname(os.path.abspath(__file__)), "local.db"))

meta = MetaData()

users = Table("users", meta,
    Column("id", Integer, primary_key=True),
    Column("name", String(60), nullable=False),
    Column("email", String(120), nullable=False, unique=True),
    Column("password_hash", String(255), nullable=False))

items = Table("items", meta,
    Column("id", Integer, primary_key=True),
    Column("user_id", ForeignKey("users.id"), nullable=False),
    Column("kind", String(5), nullable=False),
    Column("title", String(80), nullable=False),
    Column("category", String(30), nullable=False),
    Column("colour", String(20), nullable=False),
    Column("location", String(40), nullable=False),
    Column("happened_on", Date, nullable=False),
    Column("description", Text, nullable=False),
    Column("secret", String(200), nullable=False),
    Column("photo", LargeBinary),
    Column("status", String(10), nullable=False, default="open"),
    Column("created_at", DateTime, server_default=func.now()))

claims = Table("claims", meta,
    Column("id", Integer, primary_key=True),
    Column("item_id", ForeignKey("items.id"), nullable=False),
    Column("user_id", ForeignKey("users.id"), nullable=False),
    Column("message", String(500), nullable=False),
    Column("status", String(10), nullable=False, default="pending"),
    UniqueConstraint("item_id", "user_id"))

reports = Table("reports", meta,
    Column("id", Integer, primary_key=True),
    Column("item_id", ForeignKey("items.id"), nullable=False),
    Column("user_id", ForeignKey("users.id"), nullable=False),
    UniqueConstraint("item_id", "user_id"))


def init():
    meta.create_all(engine)
    if engine.dialect.name == "postgresql":
        # Blocks Supabase's public API from reading these tables
        with engine.begin() as c:
            for name in meta.tables:
                c.execute(text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
