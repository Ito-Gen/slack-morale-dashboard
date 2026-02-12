# Slack Team Morale Dashboard

社内Slackのメッセージを元に、メンバーの業務意欲度・モチベーションを可視化するWebダッシュボードです。

## 機能

- **KPI概要**: センチメント、モチベーション、分析メッセージ数、アラート数
- **チームトレンド**: 折れ線グラフで推移を表示
- **チャンネル比較**: チャンネル別スコアの棒グラフ
- **トピック＆関心事**: 検出されたトピックの出現回数
- **メンバー一覧**: スコア・トレンド・要注意バッジ
- **アラート**: モチベーション低下の検知

## セットアップ

### 1. 依存関係のインストール

```bash
pip install -r requirements.txt
```

### 2. 環境変数の設定

`.env.example` を `.env` にコピーし、必要な値を設定してください。

```bash
cp .env.example .env
```

必須項目:
- `SLACK_BOT_TOKEN`: Slack App の Bot User OAuth Token (xoxb-で始まる)
- `SLACK_CHANNEL_IDS`: 分析対象（下記参照）
- `OPENAI_API_KEY`: OpenAI API Key

### 3. Slack App の作成

1. [Slack API](https://api.slack.com/apps) でアプリを作成
2. OAuth & Permissions で以下を有効化:
   - `channels:history` - チャンネルのメッセージ読み取り
   - `channels:read` - チャンネル情報
   - `users:read` - ユーザー情報
3. Bot User OAuth Token を取得
4. **対象チャンネルに Bot を招待**（チャンネルで「インテグレーションを追加」→ 作成したアプリを選択）

### 4. サーバー起動

```bash
uvicorn main:app --reload
```

## 検証手順

1. ブラウザで http://localhost:8000 にアクセス
2. 「Slackデータ取得」ボタンでメッセージを取得
3. 「LLM分析実行」ボタンで感情分析を実行
4. 数分後、ダッシュボードが更新されるのを確認

または API で直接:

```bash
# Slackデータ取得
curl -X POST http://localhost:8000/api/v1/admin/trigger-fetch

# LLM分析実行
curl -X POST http://localhost:8000/api/v1/admin/trigger-analysis
```

## API エンドポイント

| メソッド | パス | 説明 |
|---------|------|------|
| GET | /api/v1/overview | KPI概要 |
| GET | /api/v1/trends | チームトレンド |
| GET | /api/v1/members | メンバー一覧 |
| GET | /api/v1/members/{id}/history | 個人推移 |
| GET | /api/v1/channels | チャンネル別スコア |
| GET | /api/v1/topics | 検出トピック |
| GET | /api/v1/alerts | アラート一覧 |
| POST | /api/v1/admin/trigger-fetch | 手動データ取得 |
| POST | /api/v1/admin/trigger-analysis | 手動分析実行 |
| GET | /api/v1/admin/status | 管理ステータス |

## プライバシー対策

- LLMにはユーザー名・チャンネル名を送信しない
- ダッシュボードに生メッセージを表示しない
- URL/メール/メンションはサニタイズ後に送信
- `ANONYMIZE_NAMES=true` で匿名表示可能

## プロジェクト構成

```
slack-morale-dashboard/
├── config.py              # 環境変数設定
├── main.py                # FastAPIエントリポイント
├── database.py            # SQLAlchemy設定
├── models.py              # ORMモデル
├── schemas.py             # Pydanticスキーマ
├── services/
│   ├── slack_service.py   # Slack API連携
│   ├── analysis_service.py # LLM感情分析
│   └── scheduler_service.py # 定期実行
├── routers/
│   ├── api.py             # REST API
│   └── dashboard.py       # HTML配信
├── templates/dashboard.html
└── static/css/, js/
```
