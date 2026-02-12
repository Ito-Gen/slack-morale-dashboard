import asyncio
import logging

from apscheduler.schedulers.background import BackgroundScheduler

from config import settings

logger = logging.getLogger(__name__)

_last_fetch_time: str | None = None
_last_analysis_time: str | None = None
_last_fetch_result: str | None = None
_last_analysis_result: str | None = None  # 例: "165件分析完了" や "エラー: ..."


def set_last_fetch_result(result: str) -> None:
    global _last_fetch_result
    _last_fetch_result = result


def get_last_fetch_time() -> str | None:
    return _last_fetch_time


def get_last_analysis_time() -> str | None:
    return _last_analysis_time


def get_last_fetch_result() -> str | None:
    return _last_fetch_result


def set_last_analysis_result(result: str) -> None:
    global _last_analysis_result
    _last_analysis_result = result


def get_last_analysis_result() -> str | None:
    return _last_analysis_result


def _run_pipeline():
    """同期コンテキストから非同期パイプラインを実行する"""
    asyncio.run(_async_pipeline())


async def _async_pipeline():
    """Slackデータ取得 → LLM分析の一連のパイプライン"""
    global _last_fetch_time, _last_analysis_time
    from datetime import datetime

    from database import async_session
    from services.analysis_service import analyze_unprocessed_messages
    from services.slack_service import fetch_all_channels

    logger.info("Starting scheduled pipeline...")

    try:
        async with async_session() as db:
            results = await fetch_all_channels(db)
            _last_fetch_time = datetime.utcnow().isoformat()
            total_new = sum(results.values())
            set_last_fetch_result(
                f"{len(results)}チャンネルから{total_new}件のメッセージを取得"
            )
            logger.info("Fetched %d new messages from %d channels", total_new, len(results))

            analyzed = await analyze_unprocessed_messages(db)
            _last_analysis_time = datetime.utcnow().isoformat()
            set_last_analysis_result(f"{analyzed}件のメッセージを分析完了")
            logger.info("Analyzed %d messages", analyzed)
    except Exception as e:
        logger.error("Pipeline failed: %s", e, exc_info=True)
        set_last_fetch_result(f"エラー: {e}")
        set_last_analysis_result(f"エラー: {e}")


def start_scheduler() -> BackgroundScheduler:
    """APSchedulerを起動する"""
    scheduler = BackgroundScheduler()

    if settings.slack_bot_token and settings.openai_api_key:
        scheduler.add_job(
            _run_pipeline,
            "interval",
            hours=settings.fetch_interval_hours,
            id="morale_pipeline",
            name="Slack Morale Pipeline",
            max_instances=1,
        )
        logger.info(
            "Scheduler started: pipeline runs every %d hours",
            settings.fetch_interval_hours,
        )
    else:
        logger.warning(
            "Scheduler not started: SLACK_BOT_TOKEN or OPENAI_API_KEY not configured"
        )

    scheduler.start()
    return scheduler
