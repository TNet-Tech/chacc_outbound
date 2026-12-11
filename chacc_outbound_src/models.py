from enum import Enum

from chacc_api import ChaCCBaseModel, register_model
from sqlalchemy import Column, String, Integer, Boolean, Text, JSON, Enum as SQLAEnum, DateTime


class OutboundStatus(str, Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"
    RETRYING = "RETRYING"


class Outbound(ChaCCBaseModel):
    __tablename__ = "outbound_messaging"

    module_name = Column(String(100), nullable=False)
    recipient_id = Column(String(100), nullable=False)
    channel = Column(String(50), nullable=False)

    subject = Column(String(500), nullable=True)
    body = Column(Text, nullable=False)
    recipient_contact = Column(String(500), nullable=False)

    messaging_metadata = Column(JSON, nullable=True)

    status = Column(SQLAEnum(OutboundStatus), default=OutboundStatus.PENDING, nullable=False)
    sent_at = Column(DateTime, nullable=True)

    attempts = Column(Integer, default=0)
    last_error = Column(String(500), nullable=True)


class OutboundModuleMapping(ChaCCBaseModel):
    __tablename__ = "outbound_module_mappings"

    module_name = Column(String(100), unique=True, nullable=False)

    default_adapter_name = Column(String(50), nullable=False, default="console")
    default_channel = Column(String(20), nullable=False, default="email")
    max_retry_attempts = Column(Integer, default=3)
    retry_backoff_seconds = Column(Integer, default=300)
    rate_limit_per_minute = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)

    description = Column(String(500), nullable=True)
