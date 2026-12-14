import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncAttrs, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB, UUID

from loggers import logger
from config import DATABASE_URL


class Base(AsyncAttrs, DeclarativeBase):
    pass


# ==========================================
# 1. ТАБЛИЦА USERS (Владельцы ботов / Клиенты SaaS)
# ==========================================
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    # Telegram username is optional and may change. It is refreshed from signed
    # Mini App init data and is used only to help platform administrators search.
    username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)

    # Подписка на SaaS и юридическое согласие
    subscription_ends_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), index=True
    )
    is_vip_permanent: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    lifetime_slots: Mapped[int] = mapped_column(Integer, default=0)
    agreed_to_tos_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    subscription_auto_renew: Mapped[bool] = mapped_column(Boolean, default=False)
    subscription_payment_method_enc: Mapped[Optional[bytes]] = mapped_column(nullable=True)
    billing_cards: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    subscription_payment_method_title: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    subscription_recurring_consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    subscription_retry_count: Mapped[int] = mapped_column(Integer, default=0)
    subscription_next_retry_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), index=True
    )
    subscription_grace_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    email: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    email_receipts_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    email_billing_notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Account access may be paused by a platform administrator.  Data and
    # entitlements remain intact so that restoring access never requires a
    # destructive recovery operation.
    is_disabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    disabled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    @property
    def is_platform_admin(self) -> bool:
        from config import ADMIN_TELEGRAM_IDS
        return self.telegram_id in ADMIN_TELEGRAM_IDS

    # Связи (Один-ко-Многим)
    bots: Mapped[list["BotConfig"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )
    saas_payments: Mapped[list["SaasPayment"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


# ==========================================
# 2. ТАБЛИЦА BOTS (Клиентские боты)
# ==========================================
class BotConfig(Base):
    __tablename__ = "bots"
    __table_args__ = (
        CheckConstraint(
            "scenario_type IS NULL OR scenario_type IN ('sales_funnel')",
            name="ck_bots_scenario_type",
        ),
        CheckConstraint(
            "scenario_payload_version IS NULL OR scenario_payload_version > 0",
            name="ck_bots_scenario_payload_version",
        ),
        CheckConstraint(
            "lifecycle_status IS NULL OR lifecycle_status IN "
            "('draft', 'ready', 'published', 'paused', 'archived')",
            name="ck_bots_lifecycle_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    active_gateway_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("gateway_connections.id", ondelete="SET NULL"), nullable=True
    )

    # Настройки Telegram бота Зашифрованный Fernet токен
    platform: Mapped[str] = mapped_column(String(16), default="telegram", server_default="telegram")
    bot_token_enc: Mapped[Optional[bytes]] = mapped_column(nullable=True)
    tg_bot_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, unique=True, index=True, nullable=True
    )
    username: Mapped[Optional[str]] = mapped_column(String(255))

    # Статус и статистика
    status: Mapped[str] = mapped_column(String(20), default="draft") # draft, active, archived
    # R2 is additive: legacy `status` remains the runtime authority until the
    # lifecycle service is introduced in a later step.
    scenario_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    scenario_payload_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    lifecycle_status: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True, index=True
    )
    pause_reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    users_count: Mapped[int] = mapped_column(Integer, default=0)
    is_token_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    has_lifetime_license: Mapped[bool] = mapped_column(Boolean, default=False)
    display_name: Mapped[str] = mapped_column(String(255), default="Мой бот")
    offer_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    offer_installments: Mapped[bool] = mapped_column(Boolean, default=False)
    # Оферта-файл: хранится только Telegram file_id (привязан к токену бота).
    offer_file_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    offer_file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    offer_file_mime: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    offer_slug: Mapped[Optional[str]] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    funnel_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    media_sync_done: Mapped[bool] = mapped_column(Boolean, default=False)

    # Настройки платежной системы (например, ЮKassa)
    payment_provider: Mapped[Optional[str]] = mapped_column(String(50))
    payment_creds_enc: Mapped[Optional[bytes]] = (
        mapped_column()
    )  # Зашифрованный JSON с ключами

    # Схема воронки (наш Pydantic JSON)
    funnel_schema: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    def __repr__(self):
        return f"<BotConfig(id={self.id}, tg_bot_id={self.tg_bot_id}, status={self.status}, bot_token_enc='***', payment_creds_enc='***')>"

    # Связи
    owner: Mapped["User"] = relationship(back_populates="bots")
    leads: Mapped[list["Lead"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan"
    )
    client_payments: Mapped[list["ClientPayment"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan"
    )
    tariffs: Mapped[list["Tariff"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan", order_by="Tariff.created_at"
    )
    subscriptions: Mapped[list["Subscription"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan"
    )


class MaxBotConnection(Base):
    __tablename__ = "max_bot_connections"
    __table_args__ = (
        UniqueConstraint("max_bot_id", name="uq_max_bot_connections_max_bot_id"),
    )

    bot_id: Mapped[int] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    max_bot_id: Mapped[int] = mapped_column(BigInteger)
    token_enc: Mapped[bytes] = mapped_column()
    webhook_secret_enc: Mapped[bytes] = mapped_column()


# ==========================================
# 3. ТАБЛИЦА LEADS (Подписчики внутри воронок)
# ==========================================
class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Состояние в воронке
    current_step_id: Mapped[str] = mapped_column(String(255), default="node_start")
    agreed_to_tos: Mapped[bool] = mapped_column(Boolean, default=False)

    # Метрика для аналитики (вместо отдельной таблицы Payment)
    has_purchased: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # Archived leads are hidden from the active CRM but retained for payment
    # history, analytics and a clean new /start journey in the future.
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # Связи
    bot: Mapped["BotConfig"] = relationship(back_populates="leads")
    tasks: Mapped[list["ScheduledTask"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    client_payments: Mapped[list["ClientPayment"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    subscriptions: Mapped[list["Subscription"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )


# ==========================================
# 4. CLIENT_PAYMENTS (orders for client bots)
# ==========================================
BotConfig.crm_users_count = column_property(
    select(func.count(Lead.id))
    .where(Lead.bot_id == BotConfig.id, Lead.is_archived.is_(False))
    .correlate_except(Lead)
    .scalar_subquery()
)


class ClientPayment(Base):
    """An immutable tariff snapshot and its provider payment lifecycle."""

    __tablename__ = "client_payments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    provider_order_number: Mapped[int] = mapped_column(
        BigInteger,
        Sequence("client_payment_order_number_seq"),
        unique=True,
        index=True,
    )
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    invoice_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True)
    tariff_id: Mapped[str] = mapped_column(String(128))
    tariff_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="RUB")
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(128), unique=True, index=True)
    idempotence_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    fulfillment_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    fulfillment_attempts: Mapped[int] = mapped_column(Integer, default=0)
    fulfillment_next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    fulfillment_error: Mapped[Optional[str]] = mapped_column(Text)
    fulfilled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    owner_notification_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    owner_notification_attempts: Mapped[int] = mapped_column(Integer, default=0)
    owner_notification_next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    owner_notification_error: Mapped[Optional[str]] = mapped_column(Text)
    owner_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    provider_status_checked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    bot: Mapped["BotConfig"] = relationship(back_populates="client_payments")
    lead: Mapped["Lead"] = relationship(back_populates="client_payments")


# ==========================================
# 4b. SUBSCRIPTIONS & PAYMENT ATTEMPTS (Рекуррентные подписки клиентов)
# ==========================================
class Subscription(Base):
    """Рекуррентная подписка клиента на тариф бота с собственным планировщиком списаний."""

    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger, index=True, nullable=True)
    tariff_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    tariff_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    initial_payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("client_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_subscription_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    provider_payment_method_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="RUB")
    next_charge_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    last_charge_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    bot: Mapped["BotConfig"] = relationship(back_populates="subscriptions")
    lead: Mapped["Lead"] = relationship(back_populates="subscriptions")
    initial_payment: Mapped[Optional["ClientPayment"]] = relationship()
    attempts: Mapped[list["PaymentAttempt"]] = relationship(
        back_populates="subscription", cascade="all, delete-orphan", order_by="PaymentAttempt.created_at.desc()"
    )


class PaymentAttempt(Base):
    """Попытка списания по подписке с гарантией идемпотентности."""

    __tablename__ = "payment_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="RUB")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[Text]] = mapped_column(Text, nullable=True)

    subscription: Mapped["Subscription"] = relationship(back_populates="attempts")


class ChatAccessGrant(Base):
    """A single paid, bot-created invite link for a private Telegram chat."""

    __tablename__ = "chat_access_grants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    client_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("client_payments.id", ondelete="CASCADE"), index=True
    )
    chat_id: Mapped[str] = mapped_column(String(128), index=True)
    invite_link: Mapped[str] = mapped_column(Text, unique=True)
    access_mode: Mapped[str] = mapped_column(String(32), default="member")
    status: Mapped[str] = mapped_column(String(20), default="issued", index=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    joined_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class ConnectedChat(Base):
    """A channel or group explicitly connected by the bot owner via /connect."""

    __tablename__ = "connected_chats"
    __table_args__ = (UniqueConstraint("bot_id", "chat_id", name="uq_connected_chats_bot_chat"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="Без названия")
    chat_type: Mapped[str] = mapped_column(String(32), nullable=False)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class MediaAsset(Base):
    """Telegram media bound to one client bot and a funnel node."""

    __tablename__ = "media_assets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(16))
    telegram_file_id: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[Optional[str]] = mapped_column(String(128))
    file_name: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


# ==========================================
# 5. ТАБЛИЦА SAAS_PAYMENTS (платежи BotFlow)
# ==========================================
class SaasPayment(Base):
    __tablename__ = "saas_payments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    bot_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product: Mapped[str] = mapped_column(String(32))  # license | pro_initial | pro_renewal
    amount: Mapped[float] = mapped_column(Numeric(10, 2))
    currency: Mapped[str] = mapped_column(String(3), default="RUB")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    idempotence_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    yookassa_payment_id: Mapped[Optional[str]] = mapped_column(
        String(64), unique=True, index=True
    )
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    offer_accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    scoped_to_bot: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    launch_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    confirmation_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    renewal_disabled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    request_enc: Mapped[Optional[bytes]] = mapped_column(nullable=True)
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    offer_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    recurring_consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    user: Mapped["User"] = relationship(back_populates="saas_payments")


class PaymentMethodSetup(Base):
    """One short-lived YooKassa card-binding attempt owned by a BotFlow user."""

    __tablename__ = "payment_method_setups"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    yookassa_payment_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    provider_payment_method_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class GatewayConnection(Base):
    """Account-owned payment credentials; never returned decrypted."""
    __tablename__ = "gateway_connections"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(128))
    credentials_enc: Mapped[bytes] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class BotSubscription(Base):
    """Publication entitlement scoped to exactly one bot."""
    __tablename__ = "bot_subscriptions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="inactive", index=True)
    product_code: Mapped[Optional[str]] = mapped_column(String(64))
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    # Per-bot биллинг: цена этого бота (990 ₽ + доплаты), автосписание и ретраи.
    reminded_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    amount_rub: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    grace_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminAuditLog(Base):
    """Append-only record of administrative actions performed in BotFlow."""

    __tablename__ = "admin_audit_log"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    actor_telegram_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str] = mapped_column(String(32), index=True)
    target_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


# ==========================================
# 4. ТАБЛИЦА SCHEDULED_TASKS (Очередь дожимов)
# ==========================================
class ScheduledTask(Base):
    """Сохраненные задачи для дожимов (отложенные сообщения)."""

    __tablename__ = "scheduled_tasks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)

    # ID шага (например, "node_dozhim_1")
    step_to_send: Mapped[str] = mapped_column(String(255), default="node_dozhim_1")

    # Хранилище для самого куска JSON (данные внутри "node_dozhim_1")
    raw_node_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Индекс для быстрого поиска наступивших задач
    execute_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    # Связи
    lead: Mapped["Lead"] = relationship(back_populates="tasks")


# ==========================================
# 5. BROADCASTS (mass messages to a bot audience)
# ==========================================
class Broadcast(Base):
    """A mass message from one client bot to a filtered slice of its leads.

    Recipients are snapshotted at creation time, so audience changes never
    alter an already created broadcast and counting stays deterministic.
    """

    __tablename__ = "broadcasts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)

    # queued | scheduled -> sending -> sent | failed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)

    # Аудитория: all | paid | unpaid
    audience: Mapped[str] = mapped_column(String(16), default="all")

    # Обычный текст без разметки; лимит Telegram — 4096 символов
    text: Mapped[str] = mapped_column(Text, nullable=False)

    platform: Mapped[str] = mapped_column(String(16), default="telegram")

    # None — отправить сразу; дата в будущем — отложенная отправка (scheduled)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), index=True
    )

    # Медиа рассылки: список id из media_assets (фото/видео, Telegram file_id).
    # Пустой список — текстовая рассылка. В ТГ лимит подписи у медиа-группы —
    # поэтому текст идёт отдельным сообщением после медиа.
    media_asset_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default="'[]'::jsonb"
    )

    # Кнопка под сообщением рассылки (URL-кнопки, InlineKeyboardMarkup):
    # {"type":"consult","text":"Записаться на консультацию","url":"https://t.me/owner"}
    # или {"type":"tariffs","tariffIds":["t1","t2"]} — кнопки тарифов воронки.
    # None — кнопки нет.
    button: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)

    total_recipients: Mapped[int] = mapped_column(Integer, default=0)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)

    # Защита от параллельной обработки двумя воркерами
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )

    bot: Mapped["BotConfig"] = relationship()
    recipients: Mapped[list["BroadcastRecipient"]] = relationship(
        back_populates="broadcast", cascade="all, delete-orphan"
    )


class BroadcastRecipient(Base):
    """Delivery state for one lead inside one broadcast (dedup guarantee)."""

    __tablename__ = "broadcast_recipients"
    __table_args__ = (
        UniqueConstraint("broadcast_id", "lead_id", name="uq_broadcast_recipient"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    broadcast_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("broadcasts.id", ondelete="CASCADE"), index=True
    )
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger)

    # pending -> sent | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    error: Mapped[Optional[str]] = mapped_column(Text)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    broadcast: Mapped["Broadcast"] = relationship(back_populates="recipients")
    lead: Mapped["Lead"] = relationship()


class AccessLink(Base):
    """Спец-ссылка админа: /start gl_<token> у главного бота даёт доступ.

    kind="period" — подписка аккаунта до expires_at (или +days от активации),
    kind="permanent" — бессрочный доступ (бесплатная публикация всех ботов),
    kind="one_bot" — один бот навсегда бесплатно (лицензия на первого бота).
    max_activations — сколько людей может активировать (1 = одноразовая),
    valid_until — до какого момента ссылка живёт (после — не активируется).
    """

    __tablename__ = "access_links"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    token: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    note: Mapped[Optional[str]] = mapped_column(String(255))

    # period | permanent | one_bot
    kind: Mapped[str] = mapped_column(String(16), default="period")
    # Для period: сколько дней даём (от активации). None = до expires_at.
    days: Mapped[Optional[int]] = mapped_column(Integer)
    # Фиксированная дата окончания доступа (если задана, days игнорируется).
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Сколько человек может активировать ссылку и сколько уже активировали.
    max_activations: Mapped[int] = mapped_column(Integer, default=1)
    activations_count: Mapped[int] = mapped_column(Integer, default=0)
    # До какого момента ссылку можно активировать (жизнь самой ссылки).
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Для kind="free_bots": сколько бесплатных ботов даёт ссылка.
    free_bots_count: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Для kind="vip" или kind="free_bots": доступ навсегда без срока истечения.
    is_permanent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    activated_by: Mapped[Optional[int]] = mapped_column(BigInteger, index=True)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AccessLinkActivation(Base):
    """Кто активировал спец-ссылку (защита от повторной активации одним и тем же)."""

    __tablename__ = "access_link_activations"
    __table_args__ = (
        UniqueConstraint("link_id", "telegram_id", name="uq_access_link_activation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    link_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("access_links.id", ondelete="CASCADE"), index=True
    )
    telegram_id: Mapped[int] = mapped_column(BigInteger, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


# ==========================================
# 6. ТАБЛИЦА TARIFFS (Тарифы бота)
# ==========================================
class Tariff(Base):
    """Tariff plan for a bot with deliverables configuration and metrics tracking."""

    __tablename__ = "tariffs"
    __table_args__ = (
        CheckConstraint(
            "payment_type IN ('one_time', 'recurring')",
            name="ck_tariffs_payment_type",
        ),
        CheckConstraint(
            "sales_mode IN ('auto', 'manual', 'hybrid')",
            name="ck_tariffs_sales_mode",
        ),
        CheckConstraint(
            "price >= 0",
            name="ck_tariffs_price_positive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    bot_id: Mapped[int] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0.00")
    )
    old_price: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(10, 2), nullable=True
    )
    payment_type: Mapped[str] = mapped_column(
        String(32), default="one_time", nullable=False
    )
    recurring_period: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True
    )
    sales_mode: Mapped[str] = mapped_column(
        String(32), default="auto", nullable=False
    )
    manager_url: Mapped[Optional[str]] = mapped_column(
        String(512), nullable=True
    )
    button_text: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    deliverables: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    media_assets: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    total_buyers: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    total_revenue: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default=text("0.00"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Связи
    bot: Mapped["BotConfig"] = relationship(back_populates="tariffs")


engine = create_async_engine(url=DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, expire_on_commit=False)
async def init_models():
    """Verify database connectivity; ensure compatible schema columns."""
    async with engine.begin() as conn:
        from sqlalchemy import text as sa_text
        try:
            await conn.execute(sa_text("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_vip_permanent BOOLEAN DEFAULT FALSE"))
            await conn.execute(sa_text("ALTER TABLE access_links ADD COLUMN IF NOT EXISTS free_bots_count INTEGER DEFAULT 1"))
            await conn.execute(sa_text("ALTER TABLE access_links ADD COLUMN IF NOT EXISTS is_permanent BOOLEAN DEFAULT FALSE"))
            await conn.execute(sa_text("""
                CREATE TABLE IF NOT EXISTS tariffs (
                    id UUID PRIMARY KEY,
                    bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
                    name VARCHAR(255) NOT NULL,
                    description TEXT,
                    price NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
                    payment_type VARCHAR(32) NOT NULL DEFAULT 'one_time',
                    recurring_period VARCHAR(64),
                    sales_mode VARCHAR(32) NOT NULL DEFAULT 'auto',
                    is_active BOOLEAN NOT NULL DEFAULT true,
                    deliverables JSONB NOT NULL DEFAULT '[]'::jsonb,
                    total_buyers INTEGER NOT NULL DEFAULT 0,
                    total_revenue NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """))
            await conn.execute(sa_text("CREATE INDEX IF NOT EXISTS ix_tariffs_bot_id ON tariffs(bot_id)"))
            await conn.execute(sa_text("CREATE INDEX IF NOT EXISTS ix_tariffs_created_at ON tariffs(created_at)"))
            await conn.execute(sa_text("ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS old_price NUMERIC(10, 2)"))
            await conn.execute(sa_text("ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS manager_url VARCHAR(512)"))
            await conn.execute(sa_text("ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS button_text VARCHAR(255)"))
            await conn.execute(sa_text("ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS media_assets JSONB DEFAULT '[]'::jsonb"))
            await conn.execute(sa_text("ALTER TABLE leads ADD COLUMN IF NOT EXISTS email VARCHAR(255)"))
        except Exception as exc:
            logger.debug("Схема уже актуальна или alter не требуется: %s", exc)

        await conn.execute(sa_text("SELECT 1"))
        logger.info("✅ Подключение к БД успешно. Схема проверена.")


if __name__ == "__main__":
    import asyncio

    asyncio.run(init_models())
