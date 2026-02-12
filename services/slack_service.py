import asyncio
import logging
from datetime import datetime, timedelta, timezone

from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_upsert
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from models import Channel, Message, User

logger = logging.getLogger(__name__)


def _get_client() -> AsyncWebClient:
    return AsyncWebClient(token=settings.slack_bot_token)


async def sync_users(db: AsyncSession) -> int:
    """Slackワークスペースの全ユーザーを取得しDBに保存する"""
    client = _get_client()
    count = 0
    cursor = None

    while True:
        try:
            resp = await client.users_list(cursor=cursor, limit=200)
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = int(e.response.headers.get("Retry-After", 5))
                logger.warning("Rate limited on users.list, waiting %ds", retry_after)
                await asyncio.sleep(retry_after)
                continue
            raise

        for member in resp["members"]:
            if member.get("deleted"):
                continue
            is_bot = member.get("is_bot", False) or member.get("id") == "USLACKBOT"
            profile = member.get("profile", {})
            display_name = (
                profile.get("display_name")
                or profile.get("real_name")
                or member.get("name", "Unknown")
            )
            real_name = profile.get("real_name")
            avatar_url = profile.get("image_72")

            stmt = sqlite_upsert(User).values(
                slack_user_id=member["id"],
                display_name=display_name,
                real_name=real_name,
                avatar_url=avatar_url,
                is_bot=is_bot,
                updated_at=datetime.utcnow(),
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["slack_user_id"],
                set_={
                    "display_name": display_name,
                    "real_name": real_name,
                    "avatar_url": avatar_url,
                    "is_bot": is_bot,
                    "updated_at": datetime.utcnow(),
                },
            )
            await db.execute(stmt)
            count += 1

        cursor = resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    await db.commit()
    logger.info("Synced %d users", count)
    return count


async def sync_channel_info(db: AsyncSession, channel_id: str) -> None:
    """チャンネル情報を取得しDBに保存する"""
    client = _get_client()
    try:
        resp = await client.conversations_info(channel=channel_id)
    except SlackApiError as e:
        logger.error("Failed to get channel info for %s: %s", channel_id, e)
        return

    ch = resp["channel"]
    stmt = sqlite_upsert(Channel).values(
        slack_channel_id=channel_id,
        name=ch.get("name", channel_id),
        is_private=ch.get("is_private", False),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["slack_channel_id"],
        set_={
            "name": ch.get("name", channel_id),
            "is_private": ch.get("is_private", False),
        },
    )
    await db.execute(stmt)
    await db.commit()


async def fetch_channel_messages(
    db: AsyncSession,
    channel_id: str,
    oldest: datetime | None = None,
) -> int:
    """指定チャンネルのメッセージを取得しDBに保存する"""
    client = _get_client()

    if oldest is None:
        oldest = datetime.now(timezone.utc) - timedelta(
            days=settings.fetch_lookback_days
        )

    oldest_ts = str(oldest.timestamp())
    count = 0
    cursor = None

    while True:
        try:
            kwargs = {
                "channel": channel_id,
                "oldest": oldest_ts,
                "limit": 200,
                "inclusive": True,
            }
            if cursor:
                kwargs["cursor"] = cursor
            resp = await client.conversations_history(**kwargs)
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = int(e.response.headers.get("Retry-After", 5))
                logger.warning(
                    "Rate limited on conversations.history, waiting %ds", retry_after
                )
                await asyncio.sleep(retry_after)
                continue
            raise

        for msg in resp.get("messages", []):
            # サブタイプがあるメッセージ（join/leaveなど）はスキップ
            if msg.get("subtype"):
                continue
            user_id = msg.get("user")
            text = msg.get("text", "")
            if not user_id or not text:
                continue
            if len(text.strip()) < settings.min_message_length:
                continue

            # Bot除外
            if settings.exclude_bot_messages and msg.get("bot_id"):
                continue

            ts = msg["ts"]
            msg_dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)

            stmt = sqlite_upsert(Message).values(
                slack_message_ts=ts,
                slack_channel_id=channel_id,
                slack_user_id=user_id,
                text=text,
                message_date=msg_dt.date(),
                thread_ts=msg.get("thread_ts"),
                is_analyzed=False,
            )
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["slack_channel_id", "slack_message_ts"]
            )
            result = await db.execute(stmt)
            if result.rowcount > 0:
                count += 1

        if not resp.get("has_more"):
            break
        cursor = resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    await db.commit()
    logger.info("Fetched %d new messages from channel %s", count, channel_id)
    return count


async def fetch_all_channels(db: AsyncSession) -> dict[str, int]:
    """設定された全チャンネルからメッセージを取得する"""
    if not settings.slack_bot_token:
        logger.error("SLACK_BOT_TOKEN is not configured")
        return {}

    # 指定チャンネルのみ（全チャンネル検索は行わない）
    channel_ids = settings.channel_id_list

    if not channel_ids:
        logger.warning(
            "No channels to fetch. Set SLACK_CHANNEL_IDS with channel ID(s) in .env"
        )
        return {}

    # 最新の取得済みメッセージの日時を取得
    result = await db.execute(
        select(Message.fetched_at).order_by(Message.fetched_at.desc()).limit(1)
    )
    last_fetch = result.scalar_one_or_none()

    oldest = None
    if last_fetch:
        oldest = last_fetch - timedelta(hours=1)

    results = {}
    for channel_id in channel_ids:
        await sync_channel_info(db, channel_id)
        count = await fetch_channel_messages(db, channel_id, oldest)
        results[channel_id] = count

    # メンバー表示用にユーザー情報を同期（指定チャンネルのみ処理なので軽量）
    await sync_users(db)

    return results
