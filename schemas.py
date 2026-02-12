from pydantic import BaseModel


class OverviewResponse(BaseModel):
    current_avg_sentiment: float | None
    current_avg_motivation: float | None
    sentiment_trend: str  # "improving" | "stable" | "declining"
    total_messages_analyzed: int
    active_members: int
    concern_count: int
    period_start: str
    period_end: str


class TrendsResponse(BaseModel):
    labels: list[str]
    sentiment: list[float | None]
    motivation: list[float | None]
    message_counts: list[int]


class ConcernDetailItem(BaseModel):
    """要注意の理由と元メッセージ"""
    message_date: str
    message_text: str
    concern_reason: str


class MemberSummary(BaseModel):
    slack_user_id: str
    display_name: str
    avatar_url: str | None
    avg_sentiment: float | None
    avg_motivation: float | None
    message_count: int
    trend: str
    concern_flag: bool
    concern_details: list[ConcernDetailItem] = []


class MemberHistory(BaseModel):
    display_name: str
    labels: list[str]
    sentiment: list[float | None]
    motivation: list[float | None]
    message_counts: list[int]


class ChannelSummary(BaseModel):
    slack_channel_id: str
    name: str
    avg_sentiment: float | None
    avg_motivation: float | None
    message_count: int
    trend: str


class ChannelTrends(BaseModel):
    name: str
    labels: list[str]
    sentiment: list[float | None]
    motivation: list[float | None]


class TopicItem(BaseModel):
    topic: str
    count: int
    avg_sentiment: float | None


class AlertItem(BaseModel):
    type: str
    severity: str  # "warning" | "critical"
    subject: str
    subject_type: str  # "member" | "channel"
    message: str
    detected_at: str


class AdminStatus(BaseModel):
    last_fetch: str | None
    last_analysis: str | None
    last_fetch_result: str | None
    last_analysis_result: str | None  # 分析結果の詳細
    total_messages: int
    unanalyzed_messages: int
    next_scheduled_run: str | None


class TriggerResponse(BaseModel):
    status: str
    message: str
