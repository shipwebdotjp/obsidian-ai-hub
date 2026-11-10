import { useEffect, useMemo, useRef, useState } from "react";
import { listNews } from "../../api/client";
import type { NewsArticle, NewsListParams, NewsListResponse } from "../../api/types";
import PaginationBar from "../../components/PaginationBar";
import MarkdownPreview from "../../components/MarkdownPreview";
import { useDebouncedValue } from "../../hooks/useDebouncedValue";
import { formatDateTime } from "../../utils/date";
import { getApiErrorMessage } from "../../utils/error";

const PAGE_SIZE = 20;
const JST_OFFSET_MS = 9 * 60 * 60 * 1000;

type PeriodPreset = "all" | "24h" | "3d" | "7d" | "custom";

interface FilterOption {
  value: string;
  label: string;
  testId: string;
}

interface FilterGroupProps {
  title: string;
  testIdPrefix: string;
  options: FilterOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  searchable?: boolean;
}

function FilterGroup({
  title,
  testIdPrefix,
  options,
  selected,
  onChange,
  searchable = false,
}: FilterGroupProps) {
  const [filterQuery, setFilterQuery] = useState("");
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const labels = useMemo(() => {
    const map = new Map<string, string>();
    for (const option of options) map.set(option.value, option.label);
    return map;
  }, [options]);

  const normalizedFilter = filterQuery.trim().toLocaleLowerCase();
  const visibleOptions = normalizedFilter
    ? options.filter((option) =>
        option.label.toLocaleLowerCase().includes(normalizedFilter),
      )
    : options;

  const toggle = (value: string) => {
    if (selectedSet.has(value)) {
      onChange(selected.filter((item) => item !== value));
    } else {
      onChange([...selected, value]);
    }
  };

  return (
    <fieldset
      className="min-w-0 rounded border border-slate-200 p-3"
      data-testid={`${testIdPrefix}-group`}
    >
      <legend className="px-1 text-xs font-semibold text-slate-600">{title}</legend>
      {selected.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1">
          {selected.map((value) => (
            <span
              key={value}
              className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700"
            >
              {labels.get(value) ?? value}
              <button
                type="button"
                aria-label={`${labels.get(value) ?? value} の選択を解除`}
                data-testid={`${testIdPrefix}-remove-${encodeURIComponent(value)}`}
                onClick={() => onChange(selected.filter((item) => item !== value))}
                className="cursor-pointer text-slate-500 hover:text-slate-900"
              >
                ×
              </button>
            </span>
          ))}
          <button
            type="button"
            data-testid={`${testIdPrefix}-clear`}
            onClick={() => onChange([])}
            className="cursor-pointer rounded px-1 text-xs text-blue-700 hover:bg-blue-50"
          >
            全解除
          </button>
        </div>
      )}
      {searchable && (
        <input
          type="search"
          value={filterQuery}
          onChange={(event) => setFilterQuery(event.target.value)}
          id={`${testIdPrefix}-filter`}
          name={`${testIdPrefix}-filter`}
          aria-label={`${title}を絞り込む`}
          placeholder="絞り込み"
          className="mb-2 w-full rounded border border-slate-300 px-2 py-1 text-xs"
        />
      )}
      <div className="max-h-40 space-y-1 overflow-y-auto pr-1">
        {visibleOptions.map((option) => (
          <label
            key={option.value}
            className="flex cursor-pointer items-start gap-2 text-xs text-slate-700 hover:text-slate-900"
          >
            <input
              type="checkbox"
              checked={selectedSet.has(option.value)}
              onChange={() => toggle(option.value)}
              id={`${option.testId}-input`}
              name={option.testId}
              data-testid={option.testId}
              className="mt-0.5 cursor-pointer"
            />
            <span className="min-w-0 break-words">{option.label}</span>
          </label>
        ))}
        {visibleOptions.length === 0 && (
          <p className="text-xs text-slate-400">該当する選択肢がありません</p>
        )}
      </div>
    </fieldset>
  );
}

function safeExternalUrl(value: string | null): string | null {
  if (!value) return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "http:" || parsed.protocol === "https:"
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

function NewsCard({
  article,
  expanded,
  onToggle,
}: {
  article: NewsArticle;
  expanded: boolean;
  onToggle: () => void;
}) {
  const displayedAt = article.published_at || article.created_at;
  const originalUrl = safeExternalUrl(article.url);
  const tags = article.tags ?? [];

  return (
    <article
      className="rounded border border-slate-200 bg-white p-4"
      data-testid="news-card"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 className="min-w-0 text-sm font-semibold text-slate-900">
          {article.title}
        </h2>
        <span className="shrink-0 rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
          スコア {article.score}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        {article.source_name && <span>{article.source_name}</span>}
        {article.category && <span>{article.category}</span>}
        {displayedAt && <span>{formatDateTime(displayedAt)}</span>}
      </div>
      {tags.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {tags.map((tag, index) => (
            <span
              key={`${tag}-${index}`}
              className="rounded bg-blue-50 px-2 py-0.5 text-[11px] text-blue-700"
            >
              {tag}
            </span>
          ))}
        </div>
      )}
      {article.summary && (
        <div className="mt-2">
          <MarkdownPreview content={article.summary} />
        </div>
      )}
      <button
        type="button"
        aria-expanded={expanded}
        data-testid={`news-toggle-${article.id}`}
        onClick={onToggle}
        className="mt-3 cursor-pointer rounded border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50"
      >
        {expanded ? "閉じる" : "長い要約を表示"}
      </button>
      {expanded && (
        <div
          className="mt-3 space-y-3 border-t border-slate-100 pt-3"
          data-testid={`news-long-${article.id}`}
        >
          {article.long_summary ? (
            <MarkdownPreview content={article.long_summary} />
          ) : (
            <p
              className="text-sm text-slate-500"
              data-testid={`news-no-long-summary-${article.id}`}
            >
              長い要約はありません。
            </p>
          )}
          {originalUrl && (
            <a
              href={originalUrl}
              target="_blank"
              rel="noopener noreferrer"
              data-testid={`news-original-link-${article.id}`}
              className="inline-block text-sm text-blue-700 underline hover:text-blue-900"
            >
              原文を開く
            </a>
          )}
        </div>
      )}
    </article>
  );
}

function todayJst(): string {
  return new Date(Date.now() + JST_OFFSET_MS).toISOString().slice(0, 10);
}

function shiftYmd(ymd: string, days: number): string {
  const value = new Date(`${ymd}T00:00:00Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

function presetRange(period: PeriodPreset): { from?: string; to?: string } {
  if (period === "all" || period === "custom") return {};
  const today = todayJst();
  if (period === "24h") return { from: today };
  if (period === "3d") return { from: shiftYmd(today, -2) };
  return { from: shiftYmd(today, -6) };
}

function parseMinScore(raw: string): number | null {
  const value = Number(raw);
  if (raw.trim() === "" || !Number.isFinite(value)) return null;
  if (value < 0 || value > 100) return null;
  return Math.trunc(value);
}

export default function NewsPage() {
  const [page, setPage] = useState(1);
  const [queryInput, setQueryInput] = useState("");
  const debouncedQuery = useDebouncedValue(queryInput, 400);
  const [minScoreInput, setMinScoreInput] = useState("");
  const debouncedMinScore = useDebouncedValue(minScoreInput, 400);
  const [period, setPeriod] = useState<PeriodPreset>("24h");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");

  const [sourceIds, setSourceIds] = useState<number[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [selectedTags, setSelectedTags] = useState<string[]>([]);

  const [data, setData] = useState<NewsListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [refreshKey, setRefreshKey] = useState(0);

  const requestRef = useRef(0);

  const filtersSignature = useMemo(
    () =>
      JSON.stringify([
        sourceIds,
        categories,
        selectedTags,
        debouncedMinScore,
        period,
        customFrom,
        customTo,
        debouncedQuery,
      ]),
    [
      sourceIds,
      categories,
      selectedTags,
      debouncedMinScore,
      period,
      customFrom,
      customTo,
      debouncedQuery,
    ],
  );
  const [previousFiltersSignature, setPreviousFiltersSignature] =
    useState(filtersSignature);
  if (filtersSignature !== previousFiltersSignature) {
    // Adjust state during render so the fetch effect already sees page 1 on
    // the same commit; an effect would run one extra request with the old page.
    setPreviousFiltersSignature(filtersSignature);
    setPage(1);
  }

  useEffect(() => {
    const requestId = ++requestRef.current;
    const params: NewsListParams = {
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    };
    if (sourceIds.length > 0) params.source_id = sourceIds;
    if (categories.length > 0) params.category = categories;
    if (selectedTags.length > 0) params.tag = selectedTags;
    const minScore = parseMinScore(debouncedMinScore);
    if (minScore !== null) params.min_score = minScore;
    const range =
      period === "custom"
        ? { from: customFrom || undefined, to: customTo || undefined }
        : presetRange(period);
    if (range.from) params.from_date = range.from;
    if (range.to) params.to_date = range.to;
    if (debouncedQuery.trim()) params.q = debouncedQuery.trim();

    setLoading(true);
    setError(null);
    listNews(params)
      .then((response) => {
        if (requestRef.current !== requestId) return;
        setData(response);
        const pages = Math.max(1, Math.ceil(response.total / PAGE_SIZE));
        if (page > pages) setPage(pages);
      })
      .catch((cause) => {
        if (requestRef.current !== requestId) return;
        setError(getApiErrorMessage(cause, "NEWS の取得に失敗しました"));
      })
      .finally(() => {
        if (requestRef.current === requestId) setLoading(false);
      });

    return () => {
      requestRef.current += 1;
    };
  }, [
    page,
    sourceIds,
    categories,
    selectedTags,
    debouncedMinScore,
    period,
    customFrom,
    customTo,
    debouncedQuery,
    refreshKey,
  ]);

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const minScoreInvalid =
    minScoreInput.trim() !== "" && parseMinScore(minScoreInput) === null;

  const sourceOptions = useMemo<FilterOption[]>(
    () =>
      (data?.sources ?? []).map((source) => ({
        value: String(source.source_id),
        label: source.name,
        testId: `news-source-${source.source_id}`,
      })),
    [data?.sources],
  );
  const categoryOptions = useMemo<FilterOption[]>(
    () =>
      (data?.categories ?? []).map((category) => ({
        value: category,
        label: category,
        testId: `news-category-${encodeURIComponent(category)}`,
      })),
    [data?.categories],
  );
  const tagOptions = useMemo<FilterOption[]>(
    () =>
      (data?.tags ?? []).map((tag) => ({
        value: tag,
        label: tag,
        testId: `news-tag-${encodeURIComponent(tag)}`,
      })),
    [data?.tags],
  );

  const handlePeriodChange = (next: PeriodPreset) => {
    setPeriod(next);
    if (next === "custom" && !customFrom && !customTo) {
      const today = todayJst();
      setCustomFrom(shiftYmd(today, -6));
      setCustomTo(today);
    }
  };

  const toggleExpanded = (articleId: string) => {
    setExpandedIds((previous) => {
      const next = new Set(previous);
      if (next.has(articleId)) next.delete(articleId);
      else next.add(articleId);
      return next;
    });
  };

  const renderBody = () => {
    if (error) {
      return (
        <div
          className="rounded border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700"
          data-testid="news-error"
        >
          <p>{error}</p>
          <button
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
            className="mt-2 cursor-pointer rounded border border-rose-300 px-3 py-1 text-xs"
          >
            再読み込み
          </button>
        </div>
      );
    }
    if (loading && !data) {
      return (
        <p className="text-sm text-slate-500" data-testid="news-loading">
          読み込み中…
        </p>
      );
    }
    if (data && data.items.length === 0) {
      return (
        <p className="text-sm text-slate-500" data-testid="news-empty">
          条件に一致する記事はありません。
        </p>
      );
    }
    return (
      <div className="space-y-3">
        {data?.items.map((article) => (
          <NewsCard
            key={article.id}
            article={article}
            expanded={expandedIds.has(article.id)}
            onToggle={() => toggleExpanded(article.id)}
          />
        ))}
      </div>
    );
  };

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white p-3 sm:p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-base font-semibold">NEWS</h1>
          <input
            type="search"
            value={queryInput}
            onChange={(event) => setQueryInput(event.target.value)}
            placeholder="タイトル・要約・タグ・ソースを検索"
            aria-label="NEWS を検索"
            id="news-search"
            name="news-search"
            className="w-full min-w-0 rounded border border-slate-300 px-2 py-1 text-sm sm:w-auto sm:flex-1"
          />
          <label className="flex items-center gap-1 text-xs text-slate-600">
            スコア下限
            <input
              type="number"
              min={0}
              max={100}
              value={minScoreInput}
              onChange={(event) => setMinScoreInput(event.target.value)}
              aria-label="スコア下限"
              aria-invalid={minScoreInvalid}
              id="news-min-score"
              name="news-min-score"
              className="w-20 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            {minScoreInvalid && (
              <span className="text-[11px] text-rose-600">0〜100</span>
            )}
          </label>
          <select
            value={period}
            onChange={(event) =>
              handlePeriodChange(event.target.value as PeriodPreset)
            }
            aria-label="期間"
            id="news-period"
            name="news-period"
            className="cursor-pointer rounded border border-slate-300 px-2 py-1 text-sm"
          >
            <option value="all">すべて</option>
            <option value="24h">24時間</option>
            <option value="3d">3日</option>
            <option value="7d">7日</option>
            <option value="custom">期間指定</option>
          </select>
          <button
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
            className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          >
            再読み込み
          </button>
        </div>
        {period === "custom" && (
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <label className="flex items-center gap-1">
              開始日
              <input
                type="date"
                value={customFrom}
                onChange={(event) => setCustomFrom(event.target.value)}
                aria-label="開始日"
                id="news-from-date"
                name="news-from-date"
                className="rounded border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <label className="flex items-center gap-1">
              終了日
              <input
                type="date"
                value={customTo}
                onChange={(event) => setCustomTo(event.target.value)}
                aria-label="終了日"
                id="news-to-date"
                name="news-to-date"
                className="rounded border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
          </div>
        )}
        <p className="mt-2 text-xs text-slate-500">
          保持期間内（最大7日）の記事を表示します。期間は JST の日付単位です。
        </p>
      </header>

      <section className="shrink-0 border-b border-slate-200 bg-white p-3">
        <div className="grid gap-3 md:grid-cols-3">
          <FilterGroup
            title="ソース"
            testIdPrefix="news-source"
            options={sourceOptions}
            selected={sourceIds.map((value) => String(value))}
            onChange={(next) =>
              setSourceIds(
                next
                  .map((value) => Number(value))
                  .filter((value) => Number.isInteger(value) && value > 0),
              )
            }
          />
          <FilterGroup
            title="カテゴリ"
            testIdPrefix="news-category"
            options={categoryOptions}
            selected={categories}
            onChange={setCategories}
          />
          <FilterGroup
            title="タグ"
            testIdPrefix="news-tag"
            options={tagOptions}
            selected={selectedTags}
            onChange={setSelectedTags}
            searchable
          />
        </div>
      </section>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 sm:p-4" aria-busy={loading}>
        {renderBody()}
      </div>

      <PaginationBar
        page={page}
        totalPages={totalPages}
        total={total}
        limit={PAGE_SIZE}
        onPageChange={setPage}
        disabled={loading}
      />
    </div>
  );
}
