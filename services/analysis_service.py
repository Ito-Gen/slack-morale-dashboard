import json
import logging
import re
from collections import Counter
from datetime import date, datetime

from openai import AsyncOpenAI
from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from models import AnalysisResult, DailySummary, Message

logger = logging.getLogger(__name__)

ANALYSIS_PROMPT = """あなたは日本企業の組織心理の専門家です。日本の職場におけるSlackメッセージを分析し、感情とモチベーションの指標を評価してください。

重要な文化的コンテキスト:
- メッセージは日本の職場からのものです
- 日本のコミュニケーションは間接的な傾向があります。微妙なニュアンスに注意してください
- 敬語（丁寧語）は通常の表現であり、ポジティブ/ネガティブの指標ではありません
- 「了解です」「承知しました」などの短い確認は中立的です
- 建前と本音の違いを考慮してください

各メッセージについて以下を評価してください:
1. sentiment_score: -1.0（非常にネガティブ）〜 +1.0（非常にポジティブ）の浮動小数点
   - 0.0 = 中立/純粋に情報的
   - フラストレーション、ストレス、熱意、満足感、不安を考慮
2. motivation_score: 0.0（非常に低い）〜 1.0（非常に高い）の浮動小数点
   - エンゲージメント、主体性、エネルギー、積極性を考慮
3. energy_level: "low", "medium", "high" のいずれか
4. detected_topics: 0〜3個のトピックキーワードの配列（日本語）
   例: ["納期", "バグ修正", "チーム協力"]
5. concern_flag: 以下を示す場合はtrue:
   - バーンアウトの兆候（残業、疲れた、きつい等）
   - プロセスや人への不満
   - 孤立感や離脱感
   - 圧倒感や無力感
6. concern_detail: concern_flagがtrueの場合、簡潔な説明（日本語）

分析対象メッセージ:
{messages_json}

入力メッセージの順序に対応するJSON配列で回答してください:
[
  {{
    "message_index": 0,
    "sentiment_score": 0.3,
    "motivation_score": 0.6,
    "energy_level": "medium",
    "detected_topics": ["進捗報告"],
    "concern_flag": false,
    "concern_detail": null
  }}
]"""


def sanitize_for_llm(text: str) -> str:
    """LLMに送信する前にPIIや識別情報を除去する"""
    text = re.sub(r"https?://\S+", "[URL]", text)
    text = re.sub(r"\S+@\S+\.\S+", "[EMAIL]", text)
    text = re.sub(r"<@\w+>", "[メンバー]", text)
    text = re.sub(r"<#\w+\|[\w-]+>", "[チャンネル]", text)
    text = re.sub(r"<#\w+>", "[チャンネル]", text)
    return text.strip()


async def analyze_batch(
    messages: list[Message],
    client: AsyncOpenAI,
) -> list[dict]:
    """メッセージのバッチをLLMで分析する"""
    batch = []
    for i, msg in enumerate(messages):
        batch.append({"index": i, "text": sanitize_for_llm(msg.text)})

    messages_json = json.dumps(batch, ensure_ascii=False)
    prompt = ANALYSIS_PROMPT.format(messages_json=messages_json)

    try:
        response = await client.chat.completions.create(
            model=settings.openai_model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.1,
        )
        raw = response.choices[0].message.content
        parsed = json.loads(raw)

        # レスポンスがオブジェクトの場合、配列を抽出
        if isinstance(parsed, dict):
            for key in ("results", "analysis", "data", "messages"):
                if key in parsed and isinstance(parsed[key], list):
                    parsed = parsed[key]
                    break
            else:
                parsed = [parsed]

        if not isinstance(parsed, list):
            parsed = [parsed] if parsed else []

        return parsed
    except Exception as e:
        logger.error("LLM analysis failed: %s", e)
        return []


async def analyze_unprocessed_messages(db: AsyncSession) -> int:
    """未分析のメッセージを全てバッチ処理で分析する"""
    client = AsyncOpenAI(api_key=settings.openai_api_key)
    batch_size = settings.analysis_batch_size

    result = await db.execute(
        select(Message)
        .where(Message.is_analyzed == False)  # noqa: E712
        .order_by(Message.message_date)
    )
    unanalyzed = list(result.scalars().all())

    if not unanalyzed:
        logger.info("No unanalyzed messages found")
        return 0

    total_analyzed = 0
    for i in range(0, len(unanalyzed), batch_size):
        batch = unanalyzed[i : i + batch_size]
        results = await analyze_batch(batch, client)

        # message_index でマッピング（順序が異なる場合に対応）
        results_by_index = {}
        for r in results:
            if isinstance(r, dict):
                idx = r.get("message_index", len(results_by_index))
                results_by_index[idx] = r

        for j, msg in enumerate(batch):
            r = results_by_index.get(j, results[j] if j < len(results) else {})
            if isinstance(r, dict) and r:
                topics = r.get("detected_topics", [])
                if isinstance(topics, str):
                    topics = [t.strip() for t in topics.split(",") if t.strip()]
                elif not isinstance(topics, list):
                    topics = []
                analysis = AnalysisResult(
                    message_id=msg.id,
                    sentiment_score=float(r.get("sentiment_score", 0)),
                    motivation_score=float(r.get("motivation_score", 0.5)),
                    energy_level=r.get("energy_level", "medium"),
                    detected_topics=json.dumps(topics, ensure_ascii=False),
                    concern_flag=bool(r.get("concern_flag", False)),
                    concern_detail=r.get("concern_detail"),
                    raw_llm_response=json.dumps(r, ensure_ascii=False),
                )
            else:
                # LLMレスポンスが不足した場合のフォールバック
                analysis = AnalysisResult(
                    message_id=msg.id,
                    sentiment_score=0.0,
                    motivation_score=0.5,
                    energy_level="medium",
                    detected_topics="[]",
                    concern_flag=False,
                )

            db.add(analysis)
            msg.is_analyzed = True
            total_analyzed += 1

        await db.commit()
        logger.info("Analyzed batch %d-%d", i, i + len(batch))

    await rebuild_daily_summaries(db)
    logger.info("Total analyzed: %d messages", total_analyzed)
    return total_analyzed


async def rebuild_daily_summaries(
    db: AsyncSession,
    start_date: date | None = None,
) -> None:
    """analysis_resultsからdaily_summariesを再構築する"""
    if start_date:
        await db.execute(
            delete(DailySummary).where(DailySummary.summary_date >= start_date)
        )
    else:
        await db.execute(delete(DailySummary))

    # ユーザー×日付 の集計
    query = (
        select(
            Message.message_date,
            Message.slack_user_id,
            Message.slack_channel_id,
            func.avg(AnalysisResult.sentiment_score).label("avg_sentiment"),
            func.avg(AnalysisResult.motivation_score).label("avg_motivation"),
            func.count(Message.id).label("message_count"),
            func.sum(
                case((AnalysisResult.concern_flag == True, 1), else_=0)  # noqa: E712
            ).label("concern_count"),
        )
        .join(AnalysisResult, AnalysisResult.message_id == Message.id)
        .group_by(Message.message_date, Message.slack_user_id, Message.slack_channel_id)
    )
    if start_date:
        query = query.where(Message.message_date >= start_date)

    result = await db.execute(query)
    rows = result.all()

    for row in rows:
        summary = DailySummary(
            summary_date=row.message_date,
            slack_user_id=row.slack_user_id,
            slack_channel_id=row.slack_channel_id,
            avg_sentiment=round(row.avg_sentiment, 3) if row.avg_sentiment else None,
            avg_motivation=round(row.avg_motivation, 3) if row.avg_motivation else None,
            message_count=row.message_count,
            concern_count=row.concern_count or 0,
        )
        db.add(summary)

    # チーム全体の日次サマリーも追加
    team_query = (
        select(
            Message.message_date,
            func.avg(AnalysisResult.sentiment_score).label("avg_sentiment"),
            func.avg(AnalysisResult.motivation_score).label("avg_motivation"),
            func.count(Message.id).label("message_count"),
        )
        .join(AnalysisResult, AnalysisResult.message_id == Message.id)
        .group_by(Message.message_date)
    )
    if start_date:
        team_query = team_query.where(Message.message_date >= start_date)

    team_result = await db.execute(team_query)
    for row in team_result.all():
        summary = DailySummary(
            summary_date=row.message_date,
            slack_user_id=None,
            slack_channel_id=None,
            avg_sentiment=round(row.avg_sentiment, 3) if row.avg_sentiment else None,
            avg_motivation=round(row.avg_motivation, 3) if row.avg_motivation else None,
            message_count=row.message_count,
            concern_count=0,
        )
        db.add(summary)

    await db.commit()
    logger.info("Rebuilt daily summaries: %d rows", len(rows))
