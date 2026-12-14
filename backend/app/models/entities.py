import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Router(Base):
    __tablename__ = "routers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    api_port: Mapped[int] = mapped_column(Integer, default=8728, nullable=False)
    transport: Mapped[str] = mapped_column(String(16), default="binary", nullable=False)
    use_tls: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tls_verify: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    username: Mapped[str] = mapped_column(String(120), nullable=False)
    password_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    poll_interval_s: Mapped[int] = mapped_column(Integer, default=20, nullable=False)

    create_interface: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pool_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    peer_dns: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    public_endpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    peer_allowed_ips: Mapped[list] = mapped_column(JSON, default=lambda: ["0.0.0.0/0", "::/0"], nullable=False)
    peer_keepalive_s: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    psk_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    online_threshold_s: Mapped[int] = mapped_column(Integer, default=180, nullable=False)

    status: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    router_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    identity: Mapped[str | None] = mapped_column(String(120), nullable=True)
    inventory_cache: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    interfaces: Mapped[list["RouterInterface"]] = relationship(
        back_populates="router", cascade="all, delete-orphan", order_by="RouterInterface.name"
    )
    peers: Mapped[list["Peer"]] = relationship(back_populates="router", cascade="all, delete-orphan")
    pools: Mapped[list["PoolCache"]] = relationship(back_populates="router", cascade="all, delete-orphan")


class RouterInterface(Base):
    __tablename__ = "router_interfaces"
    __table_args__ = (
        UniqueConstraint("router_id", "name", name="uq_router_interface_name"),
        Index(
            "uq_router_single_create_interface",
            "router_id",
            unique=True,
            postgresql_where=text("create_enabled = true"),
            sqlite_where=text("create_enabled = 1"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    router_id: Mapped[str] = mapped_column(ForeignKey("routers.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    import_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    create_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    router: Mapped[Router] = relationship(back_populates="interfaces")


class PoolCache(Base):
    __tablename__ = "pools"
    __table_args__ = (UniqueConstraint("router_id", "name", name="uq_pool_router_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    router_id: Mapped[str] = mapped_column(ForeignKey("routers.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    ranges: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    router: Mapped[Router] = relationship(back_populates="pools")


class Peer(Base):
    __tablename__ = "peers"
    __table_args__ = (
        UniqueConstraint("router_id", "interface", "public_key", name="uq_peer_router_interface_pubkey"),
        Index("ix_peers_router_id", "router_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    router_id: Mapped[str] = mapped_column(ForeignKey("routers.id", ondelete="CASCADE"), nullable=False)
    interface: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    public_key: Mapped[str] = mapped_column(String(64), nullable=False)
    preshared_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tag: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allowed_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allowed_address_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="imported", nullable=False)

    desired_state: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    observed_state: Mapped[str] = mapped_column(String(16), default="missing", nullable=False)
    # True when desired_state was explicitly requested and must be enforced by reconcile.
    state_explicit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Effective client config values captured at creation for rotation.
    client_dns: Mapped[list | None] = mapped_column(JSON, nullable=True)
    client_allowed_ips: Mapped[list | None] = mapped_column(JSON, nullable=True)
    client_keepalive_s: Mapped[int | None] = mapped_column(Integer, nullable=True)

    last_handshake_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_handshake_age_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rx_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tx_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    rx_bps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tx_bps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    online: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_rx_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_tx_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    router: Mapped[Router] = relationship(back_populates="peers")


class PeerAllocation(Base):
    __tablename__ = "peer_allocations"
    __table_args__ = (UniqueConstraint("router_id", "address", name="uq_allocation_router_address"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    router_id: Mapped[str] = mapped_column(ForeignKey("routers.id", ondelete="CASCADE"), nullable=False, index=True)
    pool_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    address: Mapped[str] = mapped_column(String(64), nullable=False)
    peer_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    state: Mapped[str] = mapped_column(String(16), default="reserved", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PendingCredential(Base):
    __tablename__ = "pending_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    peer_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    private_key_enc: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PeerSample(Base):
    __tablename__ = "peer_samples"
    __table_args__ = (Index("ix_peer_samples_peer_ts", "peer_id", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    peer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rx_bps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tx_bps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    online: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    handshake_age_s: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PeerSample1m(Base):
    __tablename__ = "peer_samples_1m"
    __table_args__ = (
        UniqueConstraint("peer_id", "ts", name="uq_peer_samples_1m_peer_ts"),
        Index("ix_peer_samples_1m_peer_ts", "peer_id", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    peer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rx_bps_avg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rx_bps_max: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tx_bps_avg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tx_bps_max: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    online_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    handshake_age_avg: Mapped[float | None] = mapped_column(Float, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_ts", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="system", nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    router_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    peer_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
