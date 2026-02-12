import json
import logging
from datetime import date, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models import AnalysisResult, Channel, DailySummary, Message, User
from schemas import (
    AdminStatus,
    AlertItem,
    ChannelSummary,
    ChannelTrends,
    ConcernDetailItem,
    MemberHistory,
    MemberSummary,
    OverviewResponse,
    TopicItem,
    TrendsResponse,
    TriggerResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["api"])


def _date_range(days: int) -> tuple[date, date]:
    end = date.today()
    start = end - timedelta(days=days)
    return start, end


def _compute_trend(recent_avg: float | None, prior_avg: float | None) -> str:
    if recent_avg is None or prior_avg is None:
        return "stable"
    diff = recent_avg - prior_avg
    if diff > 0.05:
        return "improving"
    elif diff < -0.05:
        return "declining"
    return "stable"


@router.get("/overview", response_model=OverviewResponse)
async def get_overview(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, end = _date_range(days)

    # 全体の平均スコア
    result = await db.execute(
        select(
            func.avg(DailySummary.avg_sentiment),
            func.avg(DailySummary.avg_motivation),
            func.sum(DailySummary.message_count),
            func.sum(DailySummary.concern_count),
        )
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_user_id.is_not(None))
    )
    row = result.one()

    # アクティブメンバー数
    members_result = await db.execute(
        select(func.count(func.distinct(DailySummary.slack_user_id)))
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_user_id.is_not(None))
    )
    active_members = members_result.scalar() or 0

    # トレンド計算（直近7日 vs その前の7日）
    mid = end - timedelta(days=min(7, days // 2))
    recent = await db.execute(
        select(func.avg(DailySummary.avg_sentiment))
        .where(DailySummary.summary_date >= mid)
        .where(DailySummary.slack_user_id.is_(None))
    )
    prior = await db.execute(
        select(func.avg(DailySummary.avg_sentiment))
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.summary_date < mid)
        .where(DailySummary.slack_user_id.is_(None))
    )
    trend = _compute_trend(recent.scalar(), prior.scalar())

    return OverviewResponse(
        current_avg_sentiment=round(row[0], 3) if row[0] else None,
        current_avg_motivation=round(row[1], 3) if row[1] else None,
        sentiment_trend=trend,
        total_messages_analyzed=row[2] or 0,
        active_members=active_members,
        concern_count=row[3] or 0,
        period_start=start.isoformat(),
        period_end=end.isoformat(),
    )


@router.get("/trends", response_model=TrendsResponse)
async def get_trends(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, _ = _date_range(days)

    result = await db.execute(
        select(
            DailySummary.summary_date,
            DailySummary.avg_sentiment,
            DailySummary.avg_motivation,
            DailySummary.message_count,
        )
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_user_id.is_(None))
        .where(DailySummary.slack_channel_id.is_(None))
        .order_by(DailySummary.summary_date)
    )
    rows = result.all()

    return TrendsResponse(
        labels=[r.summary_date.isoformat() for r in rows],
        sentiment=[r.avg_sentiment for r in rows],
        motivation=[r.avg_motivation for r in rows],
        message_counts=[r.message_count or 0 for r in rows],
    )


@router.get("/members", response_model=list[MemberSummary])
async def get_members(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, end = _date_range(days)
    mid = end - timedelta(days=min(7, days // 2))

    # メンバーごとの集計
    result = await db.execute(
        select(
            DailySummary.slack_user_id,
            func.avg(DailySummary.avg_sentiment).label("avg_sentiment"),
            func.avg(DailySummary.avg_motivation).label("avg_motivation"),
            func.sum(DailySummary.message_count).label("message_count"),
            func.sum(DailySummary.concern_count).label("concern_count"),
        )
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_user_id.is_not(None))
        .group_by(DailySummary.slack_user_id)
    )
    member_rows = result.all()

    # ユーザー情報取得
    user_result = await db.execute(select(User))
    users_map = {u.slack_user_id: u for u in user_result.scalars().all()}

    members = []
    for row in member_rows:
        user = users_map.get(row.slack_user_id)
        if not user or user.is_bot:
            continue

        # トレンド計算
        recent = await db.execute(
            select(func.avg(DailySummary.avg_sentiment))
            .where(DailySummary.slack_user_id == row.slack_user_id)
            .where(DailySummary.summary_date >= mid)
        )
        prior = await db.execute(
            select(func.avg(DailySummary.avg_sentiment))
            .where(DailySummary.slack_user_id == row.slack_user_id)
            .where(DailySummary.summary_date >= start)
            .where(DailySummary.summary_date < mid)
        )
        trend = _compute_trend(recent.scalar(), prior.scalar())

        from config import settings

        display_name = user.display_name
        if settings.anonymize_names:
            display_name = f"Member {members.__len__() + 1}"

        concern_flag = (row.concern_count or 0) > 0
        concern_details: list[ConcernDetailItem] = []

        if concern_flag:
            concern_result = await db.execute(
                select(
                    Message.text,
                    Message.message_date,
                    AnalysisResult.concern_detail,
                )
                .join(AnalysisResult, AnalysisResult.message_id == Message.id)
                .where(Message.slack_user_id == row.slack_user_id)
                .where(Message.message_date >= start)
                .where(AnalysisResult.concern_flag == True)  # noqa: E712
                .order_by(Message.message_date.desc())
            )
            for r in concern_result.all():
                concern_details.append(
                    ConcernDetailItem(
                        message_date=r.message_date.isoformat(),
                        message_text=r.text or "",
                        concern_reason=r.concern_detail or "（理由なし）",
                    )
                )

        members.append(
            MemberSummary(
                slack_user_id=row.slack_user_id,
                display_name=display_name,
                avatar_url=user.avatar_url if not settings.anonymize_names else None,
                avg_sentiment=round(row.avg_sentiment, 3) if row.avg_sentiment else None,
                avg_motivation=round(row.avg_motivation, 3) if row.avg_motivation else None,
                message_count=row.message_count or 0,
                trend=trend,
                concern_flag=concern_flag,
                concern_details=concern_details,
            )
        )

    members.sort(key=lambda m: m.avg_motivation or 0, reverse=True)
    return members


@router.get("/members/{slack_user_id}/history", response_model=MemberHistory)
async def get_member_history(
    slack_user_id: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, _ = _date_range(days)

    user_result = await db.execute(
        select(User).where(User.slack_user_id == slack_user_id)
    )
    user = user_result.scalar_one_or_none()
    display_name = user.display_name if user else slack_user_id

    result = await db.execute(
        select(
            DailySummary.summary_date,
            DailySummary.avg_sentiment,
            DailySummary.avg_motivation,
            DailySummary.message_count,
        )
        .where(DailySummary.slack_user_id == slack_user_id)
        .where(DailySummary.summary_date >= start)
        .order_by(DailySummary.summary_date)
    )
    rows = result.all()

    return MemberHistory(
        display_name=display_name,
        labels=[r.summary_date.isoformat() for r in rows],
        sentiment=[r.avg_sentiment for r in rows],
        motivation=[r.avg_motivation for r in rows],
        message_counts=[r.message_count or 0 for r in rows],
    )


@router.get("/channels", response_model=list[ChannelSummary])
async def get_channels(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, end = _date_range(days)
    mid = end - timedelta(days=min(7, days // 2))

    result = await db.execute(
        select(
            DailySummary.slack_channel_id,
            func.avg(DailySummary.avg_sentiment).label("avg_sentiment"),
            func.avg(DailySummary.avg_motivation).label("avg_motivation"),
            func.sum(DailySummary.message_count).label("message_count"),
        )
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_channel_id.is_not(None))
        .where(DailySummary.slack_user_id.is_not(None))
        .group_by(DailySummary.slack_channel_id)
    )
    channel_rows = result.all()

    ch_result = await db.execute(select(Channel))
    channels_map = {c.slack_channel_id: c for c in ch_result.scalars().all()}

    channels = []
    for row in channel_rows:
        ch = channels_map.get(row.slack_channel_id)
        name = ch.name if ch else row.slack_channel_id

        recent = await db.execute(
            select(func.avg(DailySummary.avg_sentiment))
            .where(DailySummary.slack_channel_id == row.slack_channel_id)
            .where(DailySummary.slack_user_id.is_not(None))
            .where(DailySummary.summary_date >= mid)
        )
        prior = await db.execute(
            select(func.avg(DailySummary.avg_sentiment))
            .where(DailySummary.slack_channel_id == row.slack_channel_id)
            .where(DailySummary.slack_user_id.is_not(None))
            .where(DailySummary.summary_date >= start)
            .where(DailySummary.summary_date < mid)
        )
        trend = _compute_trend(recent.scalar(), prior.scalar())

        channels.append(
            ChannelSummary(
                slack_channel_id=row.slack_channel_id,
                name=f"#{name}",
                avg_sentiment=round(row.avg_sentiment, 3) if row.avg_sentiment else None,
                avg_motivation=round(row.avg_motivation, 3) if row.avg_motivation else None,
                message_count=row.message_count or 0,
                trend=trend,
            )
        )

    return channels


@router.get("/channels/{slack_channel_id}/trends", response_model=ChannelTrends)
async def get_channel_trends(
    slack_channel_id: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    start, _ = _date_range(days)

    ch_result = await db.execute(
        select(Channel).where(Channel.slack_channel_id == slack_channel_id)
    )
    ch = ch_result.scalar_one_or_none()
    name = f"#{ch.name}" if ch else slack_channel_id

    result = await db.execute(
        select(
            DailySummary.summary_date,
            func.avg(DailySummary.avg_sentiment).label("avg_sentiment"),
            func.avg(DailySummary.avg_motivation).label("avg_motivation"),
        )
        .where(DailySummary.slack_channel_id == slack_channel_id)
        .where(DailySummary.slack_user_id.is_not(None))
        .where(DailySummary.summary_date >= start)
        .group_by(DailySummary.summary_date)
        .order_by(DailySummary.summary_date)
    )
    rows = result.all()

    return ChannelTrends(
        name=name,
        labels=[r.summary_date.isoformat() for r in rows],
        sentiment=[round(r.avg_sentiment, 3) if r.avg_sentiment else None for r in rows],
        motivation=[round(r.avg_motivation, 3) if r.avg_motivation else None for r in rows],
    )


@router.get("/topics", response_model=list[TopicItem])
async def get_topics(
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
):
    start, _ = _date_range(days)

    result = await db.execute(
        select(
            AnalysisResult.detected_topics,
            AnalysisResult.sentiment_score,
        )
        .join(Message, Message.id == AnalysisResult.message_id)
        .where(Message.message_date >= start)
    )
    rows = result.all()

    topic_stats: dict[str, dict] = {}
    for row in rows:
        if not row.detected_topics:
            continue
        try:
            topics = json.loads(row.detected_topics)
        except (json.JSONDecodeError, TypeError):
            continue
        for topic in topics:
            if not topic or not isinstance(topic, str):
                continue
            if topic not in topic_stats:
                topic_stats[topic] = {"count": 0, "sentiment_sum": 0.0}
            topic_stats[topic]["count"] += 1
            topic_stats[topic]["sentiment_sum"] += row.sentiment_score

    items = []
    for topic, stats in topic_stats.items():
        items.append(
            TopicItem(
                topic=topic,
                count=stats["count"],
                avg_sentiment=round(stats["sentiment_sum"] / stats["count"], 3),
            )
        )

    items.sort(key=lambda x: x.count, reverse=True)
    return items[:limit]


@router.get("/alerts", response_model=list[AlertItem])
async def get_alerts(
    days: int = Query(7, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
):
    start, end = _date_range(days)
    prior_start = start - timedelta(days=days)
    alerts = []

    # メンバー別アラート検出
    result = await db.execute(
        select(
            DailySummary.slack_user_id,
            func.avg(DailySummary.avg_sentiment).label("recent_sentiment"),
        )
        .where(DailySummary.summary_date >= start)
        .where(DailySummary.slack_user_id.is_not(None))
        .group_by(DailySummary.slack_user_id)
    )
    recent_members = {r.slack_user_id: r.recent_sentiment for r in result.all()}

    prior_result = await db.execute(
        select(
            DailySummary.slack_user_id,
            func.avg(DailySummary.avg_sentiment).label("prior_sentiment"),
        )
        .where(DailySummary.summary_date >= prior_start)
        .where(DailySummary.summary_date < start)
        .where(DailySummary.slack_user_id.is_not(None))
        .group_by(DailySummary.slack_user_id)
    )
    prior_members = {r.slack_user_id: r.prior_sentiment for r in prior_result.all()}

    user_result = await db.execute(select(User))
    users_map = {u.slack_user_id: u for u in user_result.scalars().all()}

    for user_id, recent_sent in recent_members.items():
        if recent_sent is None:
            continue
        prior_sent = prior_members.get(user_id)
        if prior_sent is None:
            continue

        drop = prior_sent - recent_sent
        user = users_map.get(user_id)
        name = user.display_name if user else user_id

        if drop > 0.3:
            severity = "critical"
            pct = int(drop / max(abs(prior_sent), 0.01) * 100)
            alerts.append(
                AlertItem(
                    type="declining_morale",
                    severity=severity,
                    subject=name,
                    subject_type="member",
                    message=f"感情スコアが過去{days}日間で{pct}%低下しています",
                    detected_at=datetime.utcnow().isoformat(),
                )
            )
        elif drop > 0.15:
            severity = "warning"
            pct = int(drop / max(abs(prior_sent), 0.01) * 100)
            alerts.append(
                AlertItem(
                    type="declining_morale",
                    severity=severity,
                    subject=name,
                    subject_type="member",
                    message=f"感情スコアが過去{days}日間で{pct}%低下しています",
                    detected_at=datetime.utcnow().isoformat(),
                )
            )

        # やる気低下の警告
        if recent_sent < -0.2:
            alerts.append(
                AlertItem(
                    type="low_morale",
                    severity="warning",
                    subject=name,
                    subject_type="member",
                    message="感情スコアが低い状態が続いています",
                    detected_at=datetime.utcnow().isoformat(),
                )
            )

    alerts.sort(key=lambda a: 0 if a.severity == "critical" else 1)
    return alerts


@router.post("/admin/trigger-fetch", response_model=TriggerResponse)
async def trigger_fetch(background_tasks: BackgroundTasks):
    try:
        from config import settings

        if not settings.slack_bot_token:
            raise HTTPException(
                status_code=400,
                detail="SLACK_BOT_TOKEN が設定されていません。.env を確認してください。",
            )

        from services.scheduler_service import set_last_fetch_result
        from services.slack_service import fetch_all_channels

        async def _do_fetch():
            from database import async_session

            try:
                async with async_session() as session:
                    results = await fetch_all_channels(session)
                total = sum(results.values())
                if len(results) == 0:
                    set_last_fetch_result(
                        "0件: チャンネルが見つかりません。SLACK_CHANNEL_IDS または Bot のチャンネル参加を確認してください"
                    )
                else:
                    set_last_fetch_result(
                        f"{len(results)}チャンネルから{total}件のメッセージを取得"
                    )
            except Exception as e:
                logger.exception("Fetch failed")
                set_last_fetch_result(f"エラー: {e}")

        background_tasks.add_task(_do_fetch)
        return TriggerResponse(status="started", message="Slack data fetch started in background")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("trigger-fetch failed")
        raise HTTPException(
            status_code=500,
            detail=f"サーバーエラー: {type(e).__name__}: {str(e)}",
        )


@router.post("/admin/trigger-analysis", response_model=TriggerResponse)
async def trigger_analysis(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    from config import settings

    if not settings.openai_api_key:
        raise HTTPException(
            status_code=400,
            detail="OPENAI_API_KEY が設定されていません。.env を確認してください。",
        )

    unanalyzed = await db.execute(
        select(func.count(Message.id)).where(Message.is_analyzed == False)  # noqa: E712
    )
    unanalyzed_count = unanalyzed.scalar() or 0
    if unanalyzed_count == 0:
        return TriggerResponse(
            status="ok",
            message="未分析のメッセージはありません。先に「Slackデータ取得」を実行してください。",
        )

    from services.analysis_service import analyze_unprocessed_messages
    from services.scheduler_service import set_last_analysis_result

    async def _do_analysis():
        from database import async_session

        try:
            async with async_session() as session:
                count = await analyze_unprocessed_messages(session)
            set_last_analysis_result(f"{count}件のメッセージを分析完了")
        except Exception as e:
            logger.exception("Analysis failed")
            set_last_analysis_result(f"エラー: {e}")

    background_tasks.add_task(_do_analysis)
    eta_min = max(1, (unanalyzed_count // 20) * 0.5)
    return TriggerResponse(
        status="started",
        message=f"LLM分析を開始しました（{unanalyzed_count}件）。約{eta_min:.0f}〜{eta_min * 2:.0f}分かかります。完了後、ページを更新してください。",
    )


@router.get("/admin/test-channel")
async def test_channel_connection():
    """チャンネル接続のテスト（デバッグ用）"""
    from config import settings

    if not settings.slack_channel_ids or not settings.channel_id_list:
        return {
            "ok": False,
            "error": "SLACK_CHANNEL_IDS が設定されていません",
        }

    channel_id = settings.channel_id_list[0]

    try:
        from slack_sdk.web.async_client import AsyncWebClient
        from slack_sdk.errors import SlackApiError

        client = AsyncWebClient(token=settings.slack_bot_token)

        # チャンネル情報を取得
        info = await client.conversations_info(channel=channel_id)
        ch = info["channel"]
        ch_name = ch.get("name", "?")
        is_private = ch.get("is_private", False)

        # 直近のメッセージを1件だけ取得してみる
        from datetime import datetime, timedelta, timezone

        oldest = (datetime.now(timezone.utc) - timedelta(days=30)).timestamp()
        history = await client.conversations_history(
            channel=channel_id, oldest=str(oldest), limit=5
        )
        msg_count = len(history.get("messages", []))

        return {
            "ok": True,
            "channel_id": channel_id,
            "channel_name": f"#{ch_name}",
            "is_private": is_private,
            "messages_in_last_30_days": msg_count,
            "hint": "プライベートチャンネルの場合、groups:history スコープが必要です"
            if is_private
            else f"直近30日で{msg_count}件のメッセージがあります（FETCH_LOOKBACK_DAYS={settings.fetch_lookback_days}）",
        }
    except Exception as e:
        err_msg = str(e)
        hint = ""
        if "not_in_channel" in err_msg or "channel_not_found" in err_msg:
            hint = "Botがチャンネルに招待されていません。チャンネルで /invite @アプリ名 を実行してください"
        elif "method_not_supported_for_channel_type" in err_msg:
            hint = "プライベートチャンネルには groups:history スコープが必要です。Slack Appに追加してReinstallしてください"
        elif "invalid_auth" in err_msg:
            hint = "SLACK_BOT_TOKEN を確認してください"

        return {"ok": False, "error": err_msg, "hint": hint}


@router.get("/admin/status", response_model=AdminStatus)
async def get_admin_status(db: AsyncSession = Depends(get_db)):
    from services.scheduler_service import (
        get_last_analysis_result,
        get_last_analysis_time,
        get_last_fetch_result,
        get_last_fetch_time,
    )

    total = await db.execute(select(func.count(Message.id)))
    unanalyzed = await db.execute(
        select(func.count(Message.id)).where(Message.is_analyzed == False)  # noqa: E712
    )

    return AdminStatus(
        last_fetch=get_last_fetch_time(),
        last_analysis=get_last_analysis_time(),
        last_fetch_result=get_last_fetch_result(),
        last_analysis_result=get_last_analysis_result(),
        total_messages=total.scalar() or 0,
        unanalyzed_messages=unanalyzed.scalar() or 0,
        next_scheduled_run=None,
    )


