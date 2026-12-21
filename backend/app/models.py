from datetime import datetime

from sqlalchemy import JSON, DDL, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint, event, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import UTC, Base, now

# Approval order from rules.md section 4. A version's `step` is an index into this.
STEPS = ["design_lead", "brand_manager", "regulatory", "quality", "print_vendor"]
ROLE_NAMES = {"designer": "Designer", "design_lead": "Design lead", "brand_manager": "Brand manager",
              "regulatory": "Regulatory", "quality": "Quality", "print_vendor": "Print vendor"}
CAN_UPLOAD = {"designer", "design_lead"}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(30))
    password_hash: Mapped[str] = mapped_column(String(300))


class Product(Base):
    __tablename__ = "products"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    variant: Mapped[str] = mapped_column(String(200))
    net_quantity: Mapped[str] = mapped_column(String(30))
    mrp: Mapped[float]
    ingredients: Mapped[list] = mapped_column(JSON)
    approved_claims: Mapped[list] = mapped_column(JSON)


class Artwork(Base):
    __tablename__ = "artworks"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"))
    created_at: Mapped[datetime] = mapped_column(UTC, default=now)
    product: Mapped[Product] = relationship()
    versions: Mapped[list["Version"]] = relationship(back_populates="artwork", order_by="Version.number")


class Version(Base):
    """status: checking | check_failed | in_review | rejected | ready_to_print | superseded"""
    __tablename__ = "versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    artwork_id: Mapped[int] = mapped_column(ForeignKey("artworks.id"), index=True)
    number: Mapped[int]
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(50))
    image: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(UTC, default=now)
    status: Mapped[str] = mapped_column(String(20), default="checking", index=True)
    step: Mapped[int] = mapped_column(default=0)
    step_started_at: Mapped[datetime | None] = mapped_column(UTC)
    artwork: Mapped[Artwork] = relationship(back_populates="versions")
    uploader: Mapped[User] = relationship()
    check: Mapped["Check"] = relationship(back_populates="version", uselist=False)
    decisions: Mapped[list["Decision"]] = relationship(order_by="Decision.step")
    __table_args__ = (
        UniqueConstraint("artwork_id", "number"),
        # The database itself refuses a second "ready to print" version.
        Index("one_ready_per_artwork", "artwork_id", unique=True,
              postgresql_where=text("status = 'ready_to_print'"), sqlite_where=text("status = 'ready_to_print'")),
    )


class Check(Base):
    """One automated check per version. Also the job queue: queued | running | done | failed"""
    __tablename__ = "checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("versions.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    queued_at: Mapped[datetime] = mapped_column(UTC, default=now)
    started_at: Mapped[datetime | None] = mapped_column(UTC)
    finished_at: Mapped[datetime | None] = mapped_column(UTC)
    error: Mapped[str] = mapped_column(Text, default="")
    ocr_lines: Mapped[list | None] = mapped_column(JSON)
    ai_status: Mapped[str] = mapped_column(String(300), default="")
    version: Mapped[Version] = relationship(back_populates="check")
    findings: Mapped[list["Finding"]] = relationship(order_by="Finding.id")


class Finding(Base):
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("checks.id"), index=True)
    error_type: Mapped[str] = mapped_column(String(60))
    rule: Mapped[str] = mapped_column(String(10))
    severity: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(10))
    detail: Mapped[str] = mapped_column(Text)
    box: Mapped[list | None] = mapped_column(JSON)
    dismissed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    dismiss_reason: Mapped[str] = mapped_column(Text, default="")
    dismisser: Mapped[User | None] = relationship()


class Decision(Base):
    """One approve/reject per step of a version. Insert-only."""
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("versions.id"), index=True)
    step: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(10))
    comment: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(UTC)
    decided_at: Mapped[datetime] = mapped_column(UTC)
    actor: Mapped[User] = relationship()
    __table_args__ = (UniqueConstraint("version_id", "step"),)


class AuditEvent(Base):
    """Insert-only history. Each row's hash covers the row before it."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    artwork_id: Mapped[int] = mapped_column(ForeignKey("artworks.id"), index=True)
    payload: Mapped[str] = mapped_column(Text)  # the exact JSON that was hashed
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)  # unique: the chain can't fork
    hash: Mapped[str] = mapped_column(String(64), unique=True)


# The database rejects edits and deletes on history, whatever the app code does.
for table in (AuditEvent.__table__, Decision.__table__):
    for op in ("UPDATE", "DELETE"):
        event.listen(table, "after_create", DDL(
            f"CREATE TRIGGER {table.name}_no_{op.lower()} BEFORE {op} ON {table.name} "
            f"BEGIN SELECT RAISE(ABORT, '{table.name} is append-only'); END").execute_if(dialect="sqlite"))
    event.listen(table, "after_create", DDL(
        "CREATE OR REPLACE FUNCTION refuse_change() RETURNS trigger AS $$ BEGIN "
        "RAISE EXCEPTION '%% is append-only', TG_TABLE_NAME; END $$ LANGUAGE plpgsql").execute_if(dialect="postgresql"))
    event.listen(table, "after_create", DDL(
        f"CREATE TRIGGER {table.name}_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON {table.name} "
        "FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()").execute_if(dialect="postgresql"))
