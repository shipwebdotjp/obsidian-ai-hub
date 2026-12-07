import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  RefreshCw,
  SlidersHorizontal,
  Star,
  X,
} from "lucide-react";
import { deleteNewsMark, listNews, setNewsMark } from "../../api/client";
import type {
  NewsArticle,
  NewsListParams,
  NewsListResponse,
  NewsMarkStatus,
} from "../../api/types";
import PaginationBar from "../../components/PaginationBar";
import MarkdownPreview from "../../components/MarkdownPreview";
import { ClipboardIcon } from "../../components/ClipboardIcon";
import { useCopyMessage } from "../../hooks/useCopyMessage";
import { useDebouncedValue } from "../../hooks/useDebouncedValue";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import { formatDateTime } from "../../utils/date";
import { getApiErrorMessage } from "../../utils/error";
import { safeExternalUrl } from "../../utils/url";
import { buildNewsMarkdown } from "./newsMarkdown";

const PAGE_SIZE = 20;
const JST_OFFSET_MS = 9 * 60 * 60 * 1000;
const DESKTOP_QUERY = "(min-width: 768px)";

type PeriodPreset = "all" | "24h" | "3d" | "7d" | "custom";
type MarkFilter = "all" | "any" | "selected" | "none";

interface FilterState {
  period: PeriodPreset;
  customFrom: string;
  customTo: string;
  minScore: string;
  mark: MarkFilter;
  sourceIds: number[];
  categories: string[];
  tags: string[];
}

function emptyFilters(): FilterState {
  return {
    period: "all",
    customFrom: "",
    customTo: "",
    minScore: "",
    mark: "all",
    sourceIds: [],
    categories: [],
    tags: [],
  };
}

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
  grow?: boolean;
  framed?: boolean;
  hideTitle?: boolean;
}

function FilterGroup({
  title,
  testIdPrefix,
  options,
  selected,
  onChange,
  searchable = false,
  grow = false,
  framed = true,
  hideTitle = false,
}: FilterGroupProps) {
  const [filterQuery, setFilterQuery] = useState("");
  const selectedSet = useMemo(() => new Set(selected), [selected]);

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
    <div
      role="group"
      aria-labelledby={`${testIdPrefix}-label`}
      className={`min-w-0 ${framed ? "rounded border border-slate-200 p-3" : ""} ${
        grow ? "flex h-60 min-h-0 flex-col" : ""
      }`}
      data-testid={`${testIdPrefix}-group`}
    >
      {hideTitle ? (
        <p id={`${testIdPrefix}-label`} className="sr-only">
          {title}
        </p>
      ) : (
        <div className="mb-1 flex min-h-5 items-center justify-between gap-2">
          <p
            id={`${testIdPrefix}-label`}
            className="text-xs font-semibold text-slate-600"
          >
            {title}
          </p>
          {selected.length > 0 && (
            <button
              type="button"
              data-testid={`${testIdPrefix}-clear`}
              onClick={() => onChange([])}
              className="shrink-0 cursor-pointer rounded px-1 text-xs text-blue-700 hover:bg-blue-50"
            >
              全解除
            </button>
          )}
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
      <div
        className={`space-y-1 overflow-y-auto pr-1 ${
          grow ? "min-h-0 flex-1" : "max-h-40"
        }`}
      >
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
    </div>
  );
}

function CollapsibleFilterSection({
  title,
  count,
  testId,
  onClear,
  children,
}: {
  title: string;
  count: number;
  testId: string;
  onClear: () => void;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <section className="rounded border border-slate-200">
      <div className="flex items-center gap-2 pr-3">
        <button
          type="button"
          aria-expanded={open}
          data-testid={testId}
          onClick={() => setOpen((value) => !value)}
          className="flex min-w-0 flex-1 cursor-pointer items-center justify-between px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
        >
          <span className="flex items-center gap-2">
            {title}
            {count > 0 && (
              <span className="rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-medium text-white">
                {count}
              </span>
            )}
          </span>
          {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
        {count > 0 && (
          <button
            type="button"
            data-testid={`${testId}-clear`}
            onClick={onClear}
            className="shrink-0 cursor-pointer rounded px-1 text-xs text-blue-700 hover:bg-blue-50"
          >
            全解除
          </button>
        )}
      </div>
      {open && (
        <div className="border-t border-slate-100 px-3 py-2">{children}</div>
      )}
    </section>
  );
}

interface FilterSummaryEntry {
  key: string;
  label: string;
  values: string[];
}

function FilterSummary({ entries }: { entries: FilterSummaryEntry[] }) {
  if (entries.length === 0) {
    return (
      <p
        className="min-w-0 flex-1 text-xs text-slate-500"
        data-testid="news-filter-summary"
      >
        <span data-testid="news-filter-summary-empty">
          ソース・カテゴリ・タグは未選択
        </span>
      </p>
    );
  }

  return (
    <div
      className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5"
      data-testid="news-filter-summary"
    >
      {entries.map((entry) => {
        const visibleValues = entry.values.slice(0, 2);
        const remaining = entry.values.length - visibleValues.length;
        return (
          <span
            key={entry.key}
            className="inline-flex min-w-0 items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-xs"
            data-testid={`news-filter-summary-${entry.key}`}
          >
            <span className="shrink-0 text-slate-500">{entry.label}</span>
            <span
              className="min-w-0 max-w-[12rem] truncate text-slate-700"
              title={entry.values.join(", ")}
            >
              {visibleValues.join(", ")}
              {remaining > 0 && ` 他${remaining}件`}
            </span>
          </span>
        );
      })}
    </div>
  );
}

function NewsCard({
  article,
  expanded,
  copied,
  onToggle,
  onCopyMarkdown,
  onFilterSource,
  onFilterCategory,
  onFilterTag,
  onSetMark,
  onClearMark,
}: {
  article: NewsArticle;
  expanded: boolean;
  copied: boolean;
  onToggle: () => void;
  onCopyMarkdown: () => void;
  onFilterSource: (sourceId: number) => void;
  onFilterCategory: (category: string) => void;
  onFilterTag: (tag: string) => void;
  onSetMark: (status: NewsMarkStatus, note: string) => Promise<void>;
  onClearMark: () => Promise<void>;
}) {
  const displayedAt = article.published_at || article.created_at;
  const originalUrl = safeExternalUrl(article.url);
  const tags = article.tags ?? [];
  const hasLongSummary = Boolean(article.long_summary?.trim());
  const longSummaryId = `news-long-${article.id}`;
  const noteId = `news-note-input-${article.id}`;
  const mark = article.mark;

  const [noteDraft, setNoteDraft] = useState(mark?.note ?? "");
  const [markBusy, setMarkBusy] = useState(false);
  useEffect(() => {
    // Only reset the local draft when the mark is cleared. Do not overwrite it
    // when the server echoes a saved note: that would discard characters typed
    // while the save was in flight.
    if (!mark) setNoteDraft("");
  }, [mark]);

  const runMarkAction = async (action: () => Promise<void>) => {
    setMarkBusy(true);
    try {
      await action();
    } finally {
      setMarkBusy(false);
    }
  };

  const handleStarClick = () => {
    if (!mark) {
      void runMarkAction(() => onSetMark("candidate", noteDraft));
      return;
    }
    if (mark.status === "selected") {
      void runMarkAction(() => onSetMark("candidate", noteDraft));
      return;
    }
    if (
      (mark.note || noteDraft.trim()) &&
      !window.confirm("メモも削除されます。候補を解除しますか？")
    ) {
      return;
    }
    void runMarkAction(onClearMark);
  };

  const handleSelectClick = () => {
    if (!mark) return;
    void runMarkAction(() =>
      onSetMark(mark.status === "selected" ? "candidate" : "selected", noteDraft),
    );
  };

  const handleNoteBlur = () => {
    if (!mark || markBusy) return;
    if (noteDraft.trim() === (mark.note ?? "")) return;
    void runMarkAction(() => onSetMark(mark.status, noteDraft));
  };

  const starLabel = starActionLabel(mark);

  return (
    <article
      className="rounded border border-slate-200 bg-white p-4"
      data-testid="news-card"
    >
      <div className="flex items-start justify-between gap-2">
        <h2 className="min-w-0 flex-1 text-sm font-semibold text-slate-900">
          {originalUrl ? (
            <a
              href={originalUrl}
              target="_blank"
              rel="noopener noreferrer"
              data-testid={`news-title-link-${article.id}`}
              className="cursor-pointer hover:text-blue-800 hover:underline"
            >
              {article.title}
            </a>
          ) : (
            article.title
          )}
        </h2>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            aria-label={starLabel}
            aria-pressed={mark !== null}
            title={starLabel}
            data-testid={`news-star-${article.id}`}
            onClick={handleStarClick}
            onPointerDown={(event) => event.preventDefault()}
            disabled={markBusy}
            className="inline-flex cursor-pointer items-center rounded p-1 text-slate-400 hover:bg-amber-50 hover:text-amber-600 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Star
              size={16}
              aria-hidden="true"
              className={mark ? "text-amber-500" : undefined}
              fill={mark ? "currentColor" : "none"}
            />
          </button>
          {mark && (
            <button
              type="button"
              aria-pressed={mark.status === "selected"}
              title={
                mark.status === "selected"
                  ? "採用を解除して候補に戻す"
                  : "この記事を動画で採用する"
              }
              data-testid={`news-select-${article.id}`}
              onClick={handleSelectClick}
              onPointerDown={(event) => event.preventDefault()}
              disabled={markBusy}
              className={`inline-flex cursor-pointer items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium disabled:cursor-not-allowed disabled:opacity-50 ${
                mark.status === "selected"
                  ? "border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700"
                  : "border-emerald-300 text-emerald-700 hover:bg-emerald-50"
              }`}
            >
              {mark.status === "selected" ? "採用済み" : "動画で採用"}
            </button>
          )}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        {article.source_name &&
          (article.source_id !== null ? (
            <button
              type="button"
              data-testid={`news-card-source-${article.id}`}
              onClick={() => onFilterSource(article.source_id as number)}
              className="cursor-pointer hover:text-blue-700 hover:underline"
            >
              {article.source_name}
            </button>
          ) : (
            <span>{article.source_name}</span>
          ))}
        {article.category && (
          <button
            type="button"
            data-testid={`news-card-category-${article.id}`}
            onClick={() => onFilterCategory(article.category as string)}
            className="cursor-pointer hover:text-blue-700 hover:underline"
          >
            {article.category}
          </button>
        )}
        {displayedAt && (
          <span>{formatDateTime(displayedAt, { omitYear: true })}</span>
        )}
        <span className="relative rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">
          <span className="sr-only">スコア </span>
          {article.score}
        </span>
      </div>
      {tags.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {tags.map((tag, index) => (
            <button
              key={`${tag}-${index}`}
              type="button"
              data-testid={`news-card-tag-${article.id}-${index}`}
              onClick={() => onFilterTag(tag)}
              className="cursor-pointer rounded bg-blue-50 px-2 py-0.5 text-[11px] text-blue-700 hover:bg-blue-100 hover:underline"
            >
              {tag}
            </button>
          ))}
        </div>
      )}
      {mark && (
        <div className="mt-2 relative rounded border border-amber-100 bg-amber-50/50 p-2">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor={noteId}
              className="text-[11px] font-semibold text-slate-600"
            >
              取り上げ方メモ
            </label>
            <span
              className="text-[10px] text-slate-400"
              data-testid={`news-note-status-${article.id}`}
            >
              {noteStatusLabel(markBusy, noteDraft, mark.note)}
            </span>
          </div>
          <textarea
            id={noteId}
            name={noteId}
            value={noteDraft}
            onChange={(event) => setNoteDraft(event.target.value)}
            onBlur={handleNoteBlur}
            readOnly={markBusy}
            rows={2}
            placeholder="どう取り上げるか（任意）"
            data-testid={`news-note-${article.id}`}
            className="mt-1 w-full resize-y rounded border border-amber-200 bg-white px-2 py-1 text-xs"
          />
        </div>
      )}
      {article.summary && (
        <div className="mt-2">
          <MarkdownPreview content={article.summary} />
        </div>
      )}
      {hasLongSummary && (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={expanded ? longSummaryId : undefined}
          data-testid={`news-toggle-${article.id}`}
          onClick={onToggle}
          className="mt-2 inline-flex cursor-pointer items-center gap-1 rounded px-1 py-0.5 text-xs font-medium text-blue-700 hover:bg-blue-50"
        >
          {expanded ? (
            <ChevronUp size={14} aria-hidden="true" />
          ) : (
            <ChevronDown size={14} aria-hidden="true" />
          )}
          {expanded ? "閉じる" : "詳しく読む"}
        </button>
      )}
      {expanded && hasLongSummary && (
        <div
          id={longSummaryId}
          className="mt-3 border-t border-slate-100 pt-3"
          data-testid={`news-long-${article.id}`}
        >
          <MarkdownPreview content={article.long_summary as string} />
        </div>
      )}
      {(expanded || !hasLongSummary) && (
        <div className="mt-3 flex justify-end">
          <button
            type="button"
            onClick={onCopyMarkdown}
            aria-label="Markdownをコピー"
            title="Markdownをコピー"
            data-testid={`news-copy-markdown-${article.id}`}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50"
          >
            {copied ? (
              <>
                <Check
                  size={14}
                  className="text-emerald-600"
                  aria-hidden="true"
                />
                <span className="text-emerald-700">コピーしました</span>
              </>
            ) : (
              <>
                <ClipboardIcon />
                <span>Markdown</span>
              </>
            )}
          </button>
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

function withPeriodChange(
  state: FilterState,
  period: PeriodPreset,
): FilterState {
  if (period === "custom" && !state.customFrom && !state.customTo) {
    const today = todayJst();
    return {
      ...state,
      period,
      customFrom: shiftYmd(today, -6),
      customTo: today,
    };
  }
  return { ...state, period };
}

function parseMinScore(raw: string): number | null {
  const value = Number(raw);
  if (raw.trim() === "" || !Number.isFinite(value)) return null;
  if (value < 0 || value > 100) return null;
  return Math.trunc(value);
}

function activeFilterCount(state: FilterState): number {
  let count = 0;
  if (state.period !== "all") count += 1;
  if (parseMinScore(state.minScore) !== null) count += 1;
  if (state.mark !== "all") count += 1;
  if (state.sourceIds.length > 0) count += 1;
  if (state.categories.length > 0) count += 1;
  if (state.tags.length > 0) count += 1;
  return count;
}

const MARK_FILTER_LABELS: Record<MarkFilter, string> = {
  all: "すべて",
  any: "印あり",
  selected: "採用のみ",
  none: "印なし",
};

function noteStatusLabel(
  busy: boolean,
  draft: string,
  savedNote: string | null,
): string {
  if (busy) return "保存中…";
  if (draft.trim() !== (savedNote ?? "")) return "未保存";
  return savedNote ? "保存済み" : "";
}

function starActionLabel(articleMark: NewsArticle["mark"]): string {
  if (!articleMark) return "候補に付ける";
  return articleMark.status === "selected" ? "候補に戻す" : "候補を解除";
}

function MarkFilterSelect({
  id,
  value,
  onChange,
  className,
}: {
  id: string;
  value: MarkFilter;
  onChange: (value: MarkFilter) => void;
  className?: string;
}) {
  return (
    <select
      value={value}
      onChange={(event) => onChange(event.target.value as MarkFilter)}
      aria-label="印"
      id={id}
      name={id}
      data-testid={id}
      className={
        className ??
        "cursor-pointer rounded border border-slate-300 px-2 py-1 text-sm"
      }
    >
      <option value="all">印: すべて</option>
      <option value="any">印あり</option>
      <option value="selected">採用のみ</option>
      <option value="none">印なし</option>
    </select>
  );
}

export default function NewsPage() {
  const isDesktop = useMediaQuery(DESKTOP_QUERY);
  const [page, setPage] = useState(1);
  const [queryInput, setQueryInput] = useState("");
  const debouncedQuery = useDebouncedValue(queryInput, 400);
  const [filters, setFilters] = useState<FilterState>(emptyFilters);
  const debouncedMinScore = useDebouncedValue(filters.minScore, 400);

  const [data, setData] = useState<NewsListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [markError, setMarkError] = useState<string | null>(null);
  const [sourceSyncWarning, setSourceSyncWarning] = useState<string | null>(
    null,
  );
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [refreshKey, setRefreshKey] = useState(0);
  const { copiedMessageId, handleCopyMessage } = useCopyMessage();

  const [desktopFiltersOpen, setDesktopFiltersOpen] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [draft, setDraft] = useState<FilterState | null>(null);
  const sheetTriggerRef = useRef<HTMLButtonElement>(null);
  const sheetWasOpenRef = useRef(false);

  const requestRef = useRef(0);
  const listScrollRef = useRef<HTMLDivElement>(null);

  const filtersSignature = useMemo(
    () =>
      JSON.stringify([
        filters.sourceIds,
        filters.categories,
        filters.tags,
        debouncedMinScore,
        filters.period,
        filters.customFrom,
        filters.customTo,
        filters.mark,
        debouncedQuery,
      ]),
    [
      filters.sourceIds,
      filters.categories,
      filters.tags,
      debouncedMinScore,
      filters.period,
      filters.customFrom,
      filters.customTo,
      filters.mark,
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
    if (filters.sourceIds.length > 0) params.source_id = filters.sourceIds;
    if (filters.categories.length > 0) params.category = filters.categories;
    if (filters.tags.length > 0) params.tag = filters.tags;
    if (filters.mark !== "all") params.mark = filters.mark;
    const minScore = parseMinScore(debouncedMinScore);
    if (minScore !== null) params.min_score = minScore;
    const range =
      filters.period === "custom"
        ? {
            from: filters.customFrom || undefined,
            to: filters.customTo || undefined,
          }
        : presetRange(filters.period);
    if (range.from) params.from_date = range.from;
    if (range.to) params.to_date = range.to;
    if (debouncedQuery.trim()) params.q = debouncedQuery.trim();

    setLoading(true);
    setError(null);
    setMarkError(null);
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
    filters.sourceIds,
    filters.categories,
    filters.tags,
    filters.period,
    filters.customFrom,
    filters.customTo,
    filters.mark,
    debouncedMinScore,
    debouncedQuery,
    refreshKey,
  ]);

  useEffect(() => {
    if (listScrollRef.current) listScrollRef.current.scrollTop = 0;
  }, [page]);

  const closeSheet = useCallback(() => {
    setSheetOpen(false);
    setDraft(null);
  }, []);

  useEffect(() => {
    if (isDesktop && sheetOpen) closeSheet();
  }, [isDesktop, sheetOpen, closeSheet]);

  useEffect(() => {
    if (sheetOpen) {
      sheetWasOpenRef.current = true;
      return;
    }
    if (sheetWasOpenRef.current) {
      sheetWasOpenRef.current = false;
      sheetTriggerRef.current?.focus();
    }
  }, [sheetOpen]);

  useEffect(() => {
    if (!sheetOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing) {
        event.stopPropagation();
        closeSheet();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sheetOpen, closeSheet]);

  useEffect(() => {
    if (!sheetOpen) return;
    const original = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = original;
    };
  }, [sheetOpen]);

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const minScoreInvalid =
    filters.minScore.trim() !== "" && parseMinScore(filters.minScore) === null;
  const draftMinScoreInvalid =
    draft !== null &&
    draft.minScore.trim() !== "" &&
    parseMinScore(draft.minScore) === null;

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

  const filterSummaryEntries = useMemo<FilterSummaryEntry[]>(() => {
    const sourceNames = new Map<number, string>();
    for (const source of data?.sources ?? []) {
      sourceNames.set(source.source_id, source.name);
    }
    const entries: FilterSummaryEntry[] = [];
    if (filters.mark !== "all") {
      entries.push({
        key: "mark",
        label: "印",
        values: [MARK_FILTER_LABELS[filters.mark]],
      });
    }
    if (filters.sourceIds.length > 0) {
      entries.push({
        key: "sources",
        label: "ソース",
        values: filters.sourceIds.map(
          (sourceId) => sourceNames.get(sourceId) ?? `#${sourceId}`,
        ),
      });
    }
    if (filters.categories.length > 0) {
      entries.push({
        key: "categories",
        label: "カテゴリ",
        values: filters.categories,
      });
    }
    if (filters.tags.length > 0) {
      entries.push({
        key: "tags",
        label: "タグ",
        values: filters.tags,
      });
    }
    return entries;
  }, [data?.sources, filters.mark, filters.sourceIds, filters.categories, filters.tags]);

  const openSheet = () => {
    setDraft(filters);
    setSheetOpen(true);
  };

  const applyDraft = () => {
    if (!draft) return;
    setFilters(draft);
    setPage(1);
    closeSheet();
  };

  const resetDraft = () => {
    setDraft(emptyFilters());
  };

  const toggleExpanded = (articleId: string) => {
    setExpandedIds((previous) => {
      const next = new Set(previous);
      if (next.has(articleId)) next.delete(articleId);
      else next.add(articleId);
      return next;
    });
  };

  const applyArticleMark = (articleId: string, mark: NewsArticle["mark"]) => {
    setData((previous) =>
      previous
        ? {
            ...previous,
            items: previous.items.map((item) =>
              item.id === articleId ? { ...item, mark } : item,
            ),
          }
        : previous,
    );
  };

  const updateMark = async (
    articleId: string,
    status: NewsMarkStatus,
    note: string,
  ) => {
    setMarkError(null);
    try {
      const { source_sync: sourceSync, ...mark } = await setNewsMark(
        articleId,
        { status, note },
      );
      applyArticleMark(articleId, mark);
      if (sourceSync === "failed") {
        setSourceSyncWarning(
          "スターは保存しましたが、元記事のマークに失敗しました。",
        );
      } else if (sourceSync === "ok") {
        // A successful queue write replaces an older failure notice. A
        // "skipped" edit (note/status on an existing star) leaves it alone.
        setSourceSyncWarning(null);
      }
      if (filters.mark !== "all") setRefreshKey((value) => value + 1);
    } catch (cause) {
      setMarkError(getApiErrorMessage(cause, "印の保存に失敗しました"));
    }
  };

  const clearMark = async (articleId: string) => {
    setMarkError(null);
    try {
      const result = await deleteNewsMark(articleId);
      applyArticleMark(articleId, null);
      if (result.source_sync === "failed") {
        setSourceSyncWarning(
          "スターは解除しましたが、元記事のマーク解除に失敗しました。",
        );
      } else if (result.source_sync === "ok") {
        setSourceSyncWarning(null);
      }
      if (filters.mark !== "all") setRefreshKey((value) => value + 1);
    } catch (cause) {
      setMarkError(getApiErrorMessage(cause, "印の解除に失敗しました"));
    }
  };

  const filterBySource = (sourceId: number) => {
    setFilters((previous) => ({ ...previous, sourceIds: [sourceId] }));
  };
  const filterByCategory = (category: string) => {
    setFilters((previous) => ({ ...previous, categories: [category] }));
  };
  const filterByTag = (tag: string) => {
    setFilters((previous) => ({ ...previous, tags: [tag] }));
  };

  const sourceGroup = (
    state: FilterState,
    onChange: (next: number[]) => void,
    options: { grow?: boolean; framed?: boolean; hideTitle?: boolean } = {},
  ) => (
    <FilterGroup
      title="ソース"
      testIdPrefix="news-source"
      options={sourceOptions}
      selected={state.sourceIds.map((value) => String(value))}
      onChange={(next) =>
        onChange(
          next
            .map((value) => Number(value))
            .filter((value) => Number.isInteger(value) && value > 0),
        )
      }
      {...options}
    />
  );

  const categoryGroup = (
    state: FilterState,
    onChange: (next: string[]) => void,
    options: { grow?: boolean; framed?: boolean; hideTitle?: boolean } = {},
  ) => (
    <FilterGroup
      title="カテゴリ"
      testIdPrefix="news-category"
      options={categoryOptions}
      selected={state.categories}
      onChange={onChange}
      {...options}
    />
  );

  const tagGroup = (
    state: FilterState,
    onChange: (next: string[]) => void,
    options: { grow?: boolean; framed?: boolean; hideTitle?: boolean } = {},
  ) => (
    <FilterGroup
      title="タグ"
      testIdPrefix="news-tag"
      options={tagOptions}
      selected={state.tags}
      onChange={onChange}
      searchable
      {...options}
    />
  );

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
            copied={copiedMessageId === article.id}
            onToggle={() => toggleExpanded(article.id)}
            onCopyMarkdown={() =>
              void handleCopyMessage(buildNewsMarkdown(article), article.id)
            }
            onFilterSource={filterBySource}
            onFilterCategory={filterByCategory}
            onFilterTag={filterByTag}
            onSetMark={(status, note) => updateMark(article.id, status, note)}
            onClearMark={() => clearMark(article.id)}
          />
        ))}
      </div>
    );
  };

  const searchInput = (
    <input
      type="search"
      value={queryInput}
      onChange={(event) => setQueryInput(event.target.value)}
      placeholder="タイトル・要約・タグ・ソースを検索"
      aria-label="NEWS を検索"
      id="news-search"
      name="news-search"
      className="w-full min-w-0 rounded border border-slate-300 px-2 py-1 text-sm"
    />
  );

  const reloadButton = (
    <button
      type="button"
      onClick={() => setRefreshKey((value) => value + 1)}
      aria-label="再読み込み"
      title="再読み込み"
      className="inline-flex cursor-pointer items-center justify-center rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
    >
      <RefreshCw size={16} aria-hidden="true" />
    </button>
  );

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white p-3 sm:p-4">
        {isDesktop ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-base font-semibold">NEWS</h1>
              <div className="w-full min-w-0 sm:w-auto sm:flex-1">{searchInput}</div>
              <label className="flex items-center gap-1 text-xs text-slate-600">
                スコア下限
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={filters.minScore}
                  onChange={(event) =>
                    setFilters((previous) => ({
                      ...previous,
                      minScore: event.target.value,
                    }))
                  }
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
                value={filters.period}
                onChange={(event) =>
                  setFilters((previous) =>
                    withPeriodChange(
                      previous,
                      event.target.value as PeriodPreset,
                    ),
                  )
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
              <MarkFilterSelect
                id="news-mark-filter"
                value={filters.mark}
                onChange={(mark) =>
                  setFilters((previous) => ({ ...previous, mark }))
                }
              />
              <button
                type="button"
                onClick={() => setRefreshKey((value) => value + 1)}
                className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
              >
                再読み込み
              </button>
            </div>
            {filters.period === "custom" && (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <label className="flex items-center gap-1">
                  開始日
                  <input
                    type="date"
                    value={filters.customFrom}
                    onChange={(event) =>
                      setFilters((previous) => ({
                        ...previous,
                        customFrom: event.target.value,
                      }))
                    }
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
                    value={filters.customTo}
                    onChange={(event) =>
                      setFilters((previous) => ({
                        ...previous,
                        customTo: event.target.value,
                      }))
                    }
                    aria-label="終了日"
                    id="news-to-date"
                    name="news-to-date"
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  />
                </label>
              </div>
            )}
          </>
        ) : (
          <>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-semibold">NEWS</h1>
              <div className="ml-auto flex items-center gap-1">
                {reloadButton}
                <button
                  ref={sheetTriggerRef}
                  type="button"
                  data-testid="news-filter-open"
                  onClick={openSheet}
                  aria-haspopup="dialog"
                  aria-expanded={sheetOpen}
                  className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-300 px-2 py-1 text-sm text-slate-700 hover:bg-slate-50"
                >
                  <SlidersHorizontal size={14} aria-hidden="true" />
                  絞り込み
                  {activeFilterCount(filters) > 0 && (
                    <span className="rounded-full bg-blue-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                      {activeFilterCount(filters)}
                    </span>
                  )}
                </button>
              </div>
            </div>
            <div className="mt-2">{searchInput}</div>
          </>
        )}
      </header>

      {isDesktop && (
        <section
          className="shrink-0 border-b border-slate-200 bg-white"
          aria-label="絞り込み条件"
        >
          <div className="flex items-center gap-2 px-3 py-2">
            <button
              type="button"
              aria-expanded={desktopFiltersOpen}
              aria-controls={
                desktopFiltersOpen ? "news-filter-panel" : undefined
              }
              data-testid="news-filter-toggle"
              onClick={() => setDesktopFiltersOpen((value) => !value)}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded px-1 py-0.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 hover:text-slate-900"
            >
              <SlidersHorizontal size={14} aria-hidden="true" />
              絞り込み
              {activeFilterCount(filters) > 0 && (
                <span className="rounded-full bg-blue-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                  {activeFilterCount(filters)}
                </span>
              )}
              {desktopFiltersOpen ? (
                <ChevronUp size={14} aria-hidden="true" />
              ) : (
                <ChevronDown size={14} aria-hidden="true" />
              )}
            </button>
            <FilterSummary entries={filterSummaryEntries} />
          </div>
          {desktopFiltersOpen && (
            <div
              id="news-filter-panel"
              className="border-t border-slate-100 p-3"
            >
              <div className="grid gap-3 md:grid-cols-3">
                {sourceGroup(filters, (next) =>
                  setFilters((previous) => ({ ...previous, sourceIds: next })),
                  { grow: true },
                )}
                {categoryGroup(filters, (next) =>
                  setFilters((previous) => ({
                    ...previous,
                    categories: next,
                  })),
                  { grow: true },
                )}
                {tagGroup(filters, (next) =>
                  setFilters((previous) => ({ ...previous, tags: next })),
                  { grow: true },
                )}
              </div>
            </div>
          )}
        </section>
      )}

      <div
        ref={listScrollRef}
        className="min-h-0 flex-1 overflow-y-auto p-3 sm:p-4"
        aria-busy={loading}
        data-testid="news-list-scroll"
      >
        {(markError || sourceSyncWarning) && (
          <div
            role="status"
            aria-live="polite"
            className="sticky top-0 z-10 -mx-3 mb-2 space-y-1 bg-slate-50 px-3 py-1 sm:-mx-4 sm:px-4"
          >
            {markError && (
              <p
                className="text-xs text-rose-600"
                data-testid="news-mark-error"
              >
                {markError}
              </p>
            )}
            {sourceSyncWarning && (
              <p
                className="text-xs text-amber-700"
                data-testid="news-source-sync-warning"
              >
                {sourceSyncWarning}
              </p>
            )}
          </div>
        )}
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

      {!isDesktop && sheetOpen && draft && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/40"
          onClick={closeSheet}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="news-filter-sheet-title"
            data-testid="news-filter-sheet"
            onClick={(event) => event.stopPropagation()}
            className="flex max-h-[85vh] w-full flex-col rounded-t-xl bg-white shadow-lg"
          >
            <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-4 py-3">
              <h2
                id="news-filter-sheet-title"
                className="text-sm font-semibold text-slate-800"
              >
                絞り込み
              </h2>
              <button
                type="button"
                onClick={closeSheet}
                aria-label="閉じる"
                data-testid="news-filter-close"
                className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
              <fieldset className="rounded border border-slate-200 p-3">
                <legend className="px-1 text-xs font-semibold text-slate-600">
                  期間
                </legend>
                <select
                  value={draft.period}
                  onChange={(event) =>
                    setDraft((previous) =>
                      previous
                        ? withPeriodChange(
                            previous,
                            event.target.value as PeriodPreset,
                          )
                        : previous,
                    )
                  }
                  aria-label="期間"
                  id="news-period"
                  name="news-period"
                  className="w-full cursor-pointer rounded border border-slate-300 px-2 py-1 text-sm"
                >
                  <option value="all">すべて</option>
                  <option value="24h">24時間</option>
                  <option value="3d">3日</option>
                  <option value="7d">7日</option>
                  <option value="custom">期間指定</option>
                </select>
                {draft.period === "custom" && (
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                    <label className="flex items-center gap-1">
                      開始日
                      <input
                        type="date"
                        value={draft.customFrom}
                        onChange={(event) =>
                          setDraft((previous) =>
                            previous
                              ? { ...previous, customFrom: event.target.value }
                              : previous,
                          )
                        }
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
                        value={draft.customTo}
                        onChange={(event) =>
                          setDraft((previous) =>
                            previous
                              ? { ...previous, customTo: event.target.value }
                              : previous,
                          )
                        }
                        aria-label="終了日"
                        id="news-to-date"
                        name="news-to-date"
                        className="rounded border border-slate-300 px-2 py-1 text-sm"
                      />
                    </label>
                  </div>
                )}
              </fieldset>

              <fieldset className="rounded border border-slate-200 p-3">
                <legend className="px-1 text-xs font-semibold text-slate-600">
                  印
                </legend>
                <MarkFilterSelect
                  id="news-mark-filter-sheet"
                  value={draft.mark}
                  onChange={(mark) =>
                    setDraft((previous) =>
                      previous ? { ...previous, mark } : previous,
                    )
                  }
                  className="w-full cursor-pointer rounded border border-slate-300 px-2 py-1 text-sm"
                />
              </fieldset>

              <fieldset className="rounded border border-slate-200 p-3">
                <legend className="px-1 text-xs font-semibold text-slate-600">
                  スコア下限
                </legend>
                <label className="flex items-center gap-2 text-xs text-slate-600">
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={draft.minScore}
                    onChange={(event) =>
                      setDraft((previous) =>
                        previous
                          ? { ...previous, minScore: event.target.value }
                          : previous,
                      )
                    }
                    aria-label="スコア下限"
                    aria-invalid={draftMinScoreInvalid}
                    id="news-min-score"
                    name="news-min-score"
                    className="w-24 rounded border border-slate-300 px-2 py-1 text-sm"
                  />
                  {draftMinScoreInvalid && (
                    <span className="text-[11px] text-rose-600">0〜100</span>
                  )}
                </label>
              </fieldset>

              <CollapsibleFilterSection
                title="ソース"
                count={draft.sourceIds.length}
                testId="news-source-section"
                onClear={() =>
                  setDraft((previous) =>
                    previous ? { ...previous, sourceIds: [] } : previous,
                  )
                }
              >
                {sourceGroup(
                  draft,
                  (next) =>
                    setDraft((previous) =>
                      previous ? { ...previous, sourceIds: next } : previous,
                    ),
                  { framed: false, hideTitle: true },
                )}
              </CollapsibleFilterSection>
              <CollapsibleFilterSection
                title="カテゴリ"
                count={draft.categories.length}
                testId="news-category-section"
                onClear={() =>
                  setDraft((previous) =>
                    previous ? { ...previous, categories: [] } : previous,
                  )
                }
              >
                {categoryGroup(
                  draft,
                  (next) =>
                    setDraft((previous) =>
                      previous ? { ...previous, categories: next } : previous,
                    ),
                  { framed: false, hideTitle: true },
                )}
              </CollapsibleFilterSection>
              <CollapsibleFilterSection
                title="タグ"
                count={draft.tags.length}
                testId="news-tag-section"
                onClear={() =>
                  setDraft((previous) =>
                    previous ? { ...previous, tags: [] } : previous,
                  )
                }
              >
                {tagGroup(
                  draft,
                  (next) =>
                    setDraft((previous) =>
                      previous ? { ...previous, tags: next } : previous,
                    ),
                  { framed: false, hideTitle: true },
                )}
              </CollapsibleFilterSection>
            </div>
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-slate-100 px-4 py-3">
              <button
                type="button"
                onClick={resetDraft}
                data-testid="news-filter-reset"
                className="cursor-pointer rounded border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
              >
                全解除
              </button>
              <button
                type="button"
                onClick={applyDraft}
                data-testid="news-filter-apply"
                className="cursor-pointer rounded bg-blue-600 px-4 py-1.5 text-xs text-white hover:bg-blue-700"
              >
                適用
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
