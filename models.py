from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slack_user_id: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    real_name: Mapped[str | None] = mapped_column(String, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String, nullable=True)
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slack_channel_id: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("slack_channel_id", "slack_message_ts"),
        Index("idx_messages_date", "message_date"),
        Index("idx_messages_user", "slack_user_id"),
        Index("idx_messages_analyzed", "is_analyzed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slack_message_ts: Mapped[str] = mapped_column(String, nullable=False)
    slack_channel_id: Mapped[str] = mapped_column(String, nullable=False)
    slack_user_id: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    message_date: Mapped[date] = mapped_column(Date, nullable=False)
    thread_ts: Mapped[str | None] = mapped_column(String, nullable=True)
    is_analyzed: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AnalysisResult(Base):
    __tablename__ = "analysis_results"
    __table_args__ = (Index("idx_analysis_message", "message_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("messages.id"), nullable=False
    )
    sentiment_score: Mapped[float] = mapped_column(Float, nullable=False)
    motivation_score: Mapped[float] = mapped_column(Float, nullable=False)
    energy_level: Mapped[str | None] = mapped_column(String, nullable=True)
    detected_topics: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    concern_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    concern_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_llm_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DailySummary(Base):
    __tablename__ = "daily_summaries"
    __table_args__ = (
        UniqueConstraint("summary_date", "slack_user_id", "slack_channel_id"),
        Index("idx_summaries_date", "summary_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    summary_date: Mapped[date] = mapped_column(Date, nullable=False)
    slack_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    slack_channel_id: Mapped[str | None] = mapped_column(String, nullable=True)
    avg_sentiment: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_motivation: Mapped[float | None] = mapped_column(Float, nullable=True)
    message_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    concern_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top_topics: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
