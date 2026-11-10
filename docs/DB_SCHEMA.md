# 外部 NEWS データベース（読み取り専用）

NEWS ページは、別プロジェクト **ai-news-brief-ja** が収集・要約した PostgreSQL の
`articles` と `rss_sources` だけを読み取る。obsidian-ai-hub はこのデータベースへ
一切書き込まない。

## 接続

- DSN は `.env` の `POSTGRES_DB_URL` に置く。
- DSN は読み取り専用ロール `ai_news_reader` のものを使う。
- 未設定、接続不能、権限不足のときは `GET /api/v1/news` が `503` を返す。
  別 DSN や書込み可能ロールへのフォールバックは行わない。
- 接続は `connect_timeout=5` 秒、`statement_timeout=10` 秒、
  `default_transaction_read_only=on` で張る。
- ロール作成と権限付与は
  [`scripts/create_ai_news_reader.sql`](../scripts/create_ai_news_reader.sql) を
  管理者が明示的に実行する。アプリ起動時には実行しない。

```bash
READER_PASSWORD='<生成したパスワード>' \
  psql "$ADMIN_DB_URL" \
  -v db_name=ai_news_brief \
  -f scripts/create_ai_news_reader.sql
```

パスワードは環境変数から読み取るため、シェル履歴やプロセス一覧に残らない。
`-v reader_password=...` を明示的に渡すこともできる。

## 読むテーブル

### `articles`

| 列 | 型 | 用途 |
| --- | --- | --- |
| `id` | TEXT | 記事 ID（安定した識別子） |
| `rss_source_id` | INTEGER | `rss_sources.id` への参照 |
| `title` | TEXT | タイトル（最終フォールバック） |
| `title_en` / `title_ja` | TEXT | 英語 / 日本語タイトル |
| `summary` | TEXT | 短い要約（最終フォールバック） |
| `summary_en` / `summary_ja` | TEXT | 英語 / 日本語の短い要約 |
| `long_summary` | TEXT | 長い要約（最終フォールバック） |
| `long_summary_en` / `long_summary_ja` | TEXT | 英語 / 日本語の長い要約 |
| `url` | TEXT | 原文 URL |
| `category` | TEXT | 記事カテゴリ |
| `tags` | TEXT | タグ。通常は JSON 配列文字列（例 `["agent","llm"]`） |
| `importance_score` | INTEGER | 重要度スコア（0〜100 を想定。NULL は 0 扱い） |
| `published_at` | TIMESTAMPTZ | 公開日時 |
| `created_at` | TIMESTAMPTZ | 取込日時 |

### `rss_sources`

| 列 | 型 | 用途 |
| --- | --- | --- |
| `id` | SERIAL | ソース ID |
| `name` | TEXT | 表示名 |
| `category` | TEXT | ソースのカテゴリ（NEWS API のカテゴリ選択肢には使わない） |
| `importance_score` | INTEGER | ソース重要度（NEWS API では未使用） |

`daily_archives`、`knowledge_articles`、ベクトル検索テーブルなどは読まない。
news ページの表示元は常に `articles` である。

## 保持期間

記事の削除は ai-news-brief-ja 側のクリーンアップが行う。この環境では保持期間は
最大 7 日であり、それより古い記事は存在しない前提で表示する。7 日より前を指定する
期間フィルタは空結果になり得る。

## 表示時の正規化

| 項目 | フォールバック順 |
| --- | --- |
| タイトル | `title_ja` → `title_en` → `title` |
| 短い要約 | `summary_ja` → `summary_en` → `summary` |
| 長い要約 | `long_summary_ja` → `long_summary_en` → `long_summary` |
| 日時 | `published_at` → `created_at` |
| ソース名 | `rss_sources.name` |

- 空白だけの値は未設定として次の候補へ進む。
- `importance_score` が NULL の記事はスコア 0 として扱う。
- `tags` が JSON 配列として解釈できない場合（壊れた JSON、オブジェクト、
  スカラーなど）は「タグなし」として扱い、API を失敗させない。
- タグ配列内の空文字・非文字列は除外し、重複は取り除く。

## フィルタと検索

- 同じフィルタ群の中では OR、異なるフィルタ群の間では AND。
  - 例: `source_id=1&source_id=2&tag=agent` は
    「ソース 1 または 2」かつ「タグ agent」。
- `from_date` / `to_date` は JST の日付。開始日 00:00 以上、終了日の翌日 00:00 未満。
- `q` はタイトル・短い要約・タグ・ソース名に対する、大文字小文字を区別しない
  リテラル部分一致。正規表現としては解釈しない。
- 並び順は `COALESCE(published_at, created_at) DESC, id DESC` で固定する。
- ソース・カテゴリ・タグの選択肢は、絞り込み前の保持記事全体から作る。
