# 外部 NEWS データベース（読み取り専用）

NEWS ページとトレンドページは、別プロジェクト **ai-news-brief-ja** が収集・要約した
PostgreSQL の `articles`、`rss_sources`、`tag_daily_stats` と、その上のタグ概念
レイヤー（`tag_aliases`、`tag_concepts`）を読み取る。`tag_surfaces` は
ai-news-brief-ja 内部の表示名選択用で、obsidian-ai-hub は読まない。
obsidian-ai-hub 自身の接続はこのデータベースへ書き込まない。NEWS のスターを
元記事の編集用ピックへ同期する場合だけ、ai-news-brief-ja の CLI
（`tools/picks.py --pick/--unpick`）に書込みを委譲する（後述）。

## 接続

- DSN は `.env` の `POSTGRES_DB_URL` に置く。
- DSN は読み取り専用ロール `ai_news_reader` のものを使う。
- 未設定、接続不能、権限不足のときは `GET /api/v1/news` と
  `GET /api/v1/trends/*` が `503` を返す。別 DSN や書込み可能ロールへの
  フォールバックは行わない。タグ概念テーブルだけが未作成・権限不足の場合は、
  同じ読み取り専用接続のまま `tag_daily_stats` だけを使う旧クエリへ
  フォールバックする。
- 接続は `connect_timeout=5` 秒、`statement_timeout=10` 秒、
  `default_transaction_read_only=on` で張る。
- ロール作成と権限付与は
  [`scripts/create_ai_news_reader.sql`](../scripts/create_ai_news_reader.sql) を
  管理者が明示的に実行する。アプリ起動時には実行しない。
  `ai_news_reader` が読めるのは `articles`、`rss_sources`、`tag_daily_stats`、
  `tag_aliases`、`tag_concepts` の 5 テーブルだけである。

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
| `published_at` | TIMESTAMPTZ | 公開日時。`category = 'opensource'` では毎回のクロール日時 |
| `created_at` | TIMESTAMPTZ | 取込日時。`category = 'opensource'` では現在のランキングに初めて入った日時 |

### `rss_sources`

| 列 | 型 | 用途 |
| --- | --- | --- |
| `id` | SERIAL | ソース ID |
| `name` | TEXT | 表示名 |
| `category` | TEXT | ソースのカテゴリ（NEWS API のカテゴリ選択肢には使わない） |
| `importance_score` | INTEGER | ソース重要度（NEWS API では未使用） |

### `tag_daily_stats`

全記事に LLM が付けたタグの日次件数。トレンドページの急上昇キーワードに使う。

| 列 | 型 | 用途 |
| --- | --- | --- |
| `stat_date` | DATE | 集計日（記事の公開日） |
| `tag` | TEXT | 正規化済みの表記キー（NFKC、小文字化、`_` / `-` → 空白） |
| `count` | INTEGER | その日にそのタグが付いた記事数 |

`tag` は表示用ではなく同一性キーである。`data center` と `データセンター` のような
表記揺れは、次の概念レイヤーで同じ行にまとめる。

### `tag_aliases`

`tag_daily_stats.tag`（表記キー）を概念キーへ対応付ける。

| 列 | 型 | 用途 |
| --- | --- | --- |
| `surface_key` | TEXT | 表記キー（`tag_daily_stats.tag` と同じ） |
| `concept_key` | TEXT | 集計・表示の単位 |
| `enabled` | BOOLEAN | false なら対応付けを使わない（ロールバック用） |

### `tag_concepts`

概念ごとの表示名と初出・最終出現日。

| 列 | 型 | 用途 |
| --- | --- | --- |
| `concept_key` | TEXT | 概念キー |
| `display_label` | TEXT | 画面に出す表記（例 `AI Agent`、`データセンター`） |
| `display_locked` | BOOLEAN | true なら表示名を自動更新しない |
| `first_seen` / `last_seen` | DATE | 概念としての初出・最終出現 |
| `merged_into` | TEXT | 他概念へ統合済みなら統合先 |

### `tag_surfaces`

実際に観測された元の表記と出現回数。**ai-news-brief-ja 内部の表示名選択用**で、
obsidian-ai-hub は読まない（`tag_concepts.display_label` を使う）。

| 列 | 型 | 用途 |
| --- | --- | --- |
| `surface_key` | TEXT | 正規化した表記キー |
| `surface` | TEXT | 実際の表記（`AMD` / `amd` / `AI Agent` など） |
| `count` | INTEGER | 出現回数 |
| `first_seen` / `last_seen` | DATE | その表記の初出・最終出現 |

概念テーブルが未作成、または読み取り権限がない場合、トレンドリポジトリは
`tag_daily_stats` だけを使う旧クエリへ自動的にフォールバックする。その場合、
表記揺れの統合と表示名の復元は行われないが、画面は壊れない。

`daily_archives`、`knowledge_articles`、ベクトル検索テーブルなどは読まない。
NEWS ページの表示元は常に `articles` である。

## `category = 'opensource'`（GitHub Trending）の扱い

GitHub Trending は `articles` に `category = 'opensource'` の行として入庫する
（「GitHub Trending」ソース、1 日 3 回、`since=weekly`）。

- NEWS API は `category IS DISTINCT FROM 'opensource'` で除外する。
  人気の軸で動く行の `published_at` が毎回更新され、ニュースの新着順に
  居座るため。
- トレンド API が `category = 'opensource'` の行だけを読む。
- ランキングから外れた行は外部側のクリーンアップで削除される。そのため
  トレンドの履歴（常連か、スター増加量）は持てない。`created_at` は
  「現在の連続ランキング期間の初日」であり、復帰するとリセットされる。
- `title` は `owner/repo: 説明`、`summary_ja` は `⭐ 12,345 | ...` の形式で
  入ることが多い。obsidian-ai-hub はこの形式を手掛かりに表示名・スター数を
  取り出すが、形式が違っても表示は失敗させない。

## 保持期間

記事の削除は ai-news-brief-ja 側のクリーンアップが行う。この環境では保持期間は
最大 7 日であり、それより古い記事は存在しない前提で表示する。7 日より前を指定する
期間フィルタは空結果になり得る。

`tag_daily_stats` は 90 日保持されるため、急上昇キーワードの基準期間は
記事の保持期間より前まで参照できる。一方、キーワードに添える関連記事は
`articles` の保持期間内に限られる。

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
- NEWS は `category IS DISTINCT FROM 'opensource'` を常に適用する。
- トレンドの OSS は `importance_score DESC`（トレンド順位）で並べ、
  絞り込み後も元の順位を `rank` として保持する。
- 急上昇キーワードは `tag_daily_stats` を `tag_aliases` で概念に寄せ、
  直近 N 日・その直前 M 日・安定判定用の 28 日で集計する。並び順は
  `NEW` → `RISING` → `RESURGENT` → `RECURRING`、その中で直近件数の降順。
  成長率は `(recent / N) / (baseline / M + 0.05)` で、窓長を揃えてから比較する。
  `min_recent` 未満、およびラベルが付かない単発タグは除外する。
  `stat_date` の基準日はデータベースの `CURRENT_DATE` である。
- キーワードに添える関連記事は NEWS と同じく保持期間内の記事から、
  `tag_aliases` を通した概念キーの一致で最大 3 件返す。

## スターの同期（書込み）

NEWS で星を付けた記事を、ai-news-brief-ja の編集用ピック（`article_picks`）へ
同期する。obsidian-ai-hub は read-only 接続のままなので、書込みは元リポジトリの
CLI に委譲する。

- 有効化: `.env` の `AI_NEWS_BRIEF_DIR`（ai-news-brief-ja のチェックアウト先）。
- 事前準備: ai-news-brief-ja 側で `tools/migrate_db.py` を実行し、
  `article_picks` テーブルを作成しておく。
- 実行: `PUT /api/v1/news/{article_id}/mark` → `tools/picks.py --pick <id>`、
  `DELETE` → `--unpick <id>`。作業ディレクトリは `AI_NEWS_BRIEF_DIR`。
- メモは `--pick <id> --note=<text>` で同期する。ローカルでメモを消した場合は
  `--note=` を渡して外部のメモも消す。状態（候補 / 採用）だけの変更では外部を呼ばない。
- 書込み先は `article_picks` だけ。

| 列 | 型 | 用途 |
| --- | --- | --- |
| `article_id` | TEXT PRIMARY KEY | `articles.id` への外部キー |
| `picked_at` | TIMESTAMPTZ | ピック順（古い順）。再ピックでは維持される |
| `note` | TEXT | 任意メモ |

- 元ピックへの登録は、ローカルに印がない状態から星を付けたときと、メモを
  追加・変更・消去したときに行う。候補/採用の切替だけでは再登録しない。
- ピックは取得済み記事にも付けられる。コメント収集済みでもピックは残り、
  明示的に `--unpick` するまで消えない。未取得のピックはコメント収集で優先される。
- CLI が失敗しても obsidian-ai-hub のローカル印は維持し、`source_sync=failed` を返す。
- 旧マーク時代のローカルスターは、一度限りのバックフィルで外部ピックへ
  同期できる。`uv run -m obsidian_ai_hub news backfill-picks --apply`（既定は
  dry-run。ローカルの古い印から順に `--pick` とメモを送る）。
