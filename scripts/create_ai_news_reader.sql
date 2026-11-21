-- Create (or update) the least-privilege read-only role used by the NEWS and
-- trends pages.
--
-- Run explicitly as an administrator. The application never executes this
-- file and never writes to the news database.
--
--   READER_PASSWORD='<generated password>' \
--   psql "$ADMIN_DB_URL" \
--     -v db_name=ai_news_brief \
--     -f scripts/create_ai_news_reader.sql
--
-- The password is read from the READER_PASSWORD environment variable by
-- default so it does not appear in shell history or the process list. An
-- explicit -v reader_password=... is still accepted.
--
-- The script is idempotent: role creation is guarded, grants are additive
-- after a REVOKE, and the role's default transaction mode is read-only.

\set ON_ERROR_STOP on

\if :{?reader_password}
\else
  \getenv reader_password READER_PASSWORD
\endif

\if :{?reader_password}
\else
  \echo 'reader_password is required (set READER_PASSWORD or pass -v reader_password=...)'
  DO $$ BEGIN RAISE EXCEPTION 'reader_password is required'; END $$;
\endif

\if :{?db_name}
\else
  \set db_name ai_news_brief
\endif

-- Create the role only when it does not exist. psql variables are not
-- substituted inside dollar-quoted DO blocks, so build the statement with
-- format() and run it through \gexec.
SELECT format(
    'CREATE ROLE ai_news_reader LOGIN PASSWORD %L',
    :'reader_password'
)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = 'ai_news_reader'
)
\gexec

ALTER ROLE ai_news_reader WITH
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOINHERIT
    PASSWORD :'reader_password';

ALTER ROLE ai_news_reader SET default_transaction_read_only = on;
ALTER ROLE ai_news_reader SET statement_timeout = '10s';

-- Database: connect only.
REVOKE ALL PRIVILEGES ON DATABASE :"db_name" FROM ai_news_reader;
GRANT CONNECT ON DATABASE :"db_name" TO ai_news_reader;

-- Schema: usage only.
REVOKE ALL PRIVILEGES ON SCHEMA public FROM ai_news_reader;
GRANT USAGE ON SCHEMA public TO ai_news_reader;

-- Tables: SELECT on exactly the tables the NEWS and trends pages read.
REVOKE ALL PRIVILEGES ON TABLE
    public.articles,
    public.rss_sources,
    public.tag_daily_stats
FROM ai_news_reader;
GRANT SELECT ON TABLE
    public.articles,
    public.rss_sources,
    public.tag_daily_stats
TO ai_news_reader;

-- The tag concept layer is optional during a rolling deployment.  Grant it
-- only when ai-news-brief-ja has already created the tables, so this script
-- stays safe to run before the producer migration.  tag_surfaces is
-- producer-internal (display selection); the reader only needs the mappings
-- and the finalized label.
DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['tag_aliases', 'tag_concepts']
    LOOP
        IF to_regclass('public.' || tbl) IS NOT NULL THEN
            EXECUTE format(
                'REVOKE ALL PRIVILEGES ON TABLE public.%I FROM ai_news_reader',
                tbl
            );
            EXECUTE format(
                'GRANT SELECT ON TABLE public.%I TO ai_news_reader',
                tbl
            );
        END IF;
    END LOOP;
END
$$;

COMMENT ON ROLE ai_news_reader IS
    'Read-only role for obsidian-ai-hub NEWS/trends '
    '(articles, rss_sources, tag_daily_stats; optional tag_aliases, tag_concepts)';
