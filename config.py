from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Slack
    slack_bot_token: str = ""
    slack_channel_ids: str = ""  # カンマ区切り: "C01ABC,C02DEF"

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    analysis_batch_size: int = 20

    # Scheduler
    fetch_interval_hours: int = 6
    fetch_lookback_days: int = 7

    # Database
    database_url: str = "sqlite+aiosqlite:///./morale.db"

    # Privacy
    anonymize_names: bool = False
    exclude_bot_messages: bool = True
    min_message_length: int = 5
    data_retention_days: int = 180

    @property
    def channel_id_list(self) -> list[str]:
        """指定チャンネルIDのリスト（指定チャンネルのみ、全チャンネル検索は行わない）"""
        ids = [c.strip() for c in self.slack_channel_ids.split(",") if c.strip()]
        return ids

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
