import { useEffect, useMemo, useState } from "react";
import { ExternalLink, RefreshCw, X } from "lucide-react";
import { listTrendingKeywords, listTrendingOss } from "../../api/client";
import type {
  TrendKeyword,
  TrendKeywordListResponse,
  TrendOssListResponse,
  TrendOssRepo,
} from "../../api/types";
import MasterDetailLayout from "../../components/MasterDetailLayout";
import MarkdownPreview from "../../components/MarkdownPreview";
import { useDebouncedValue } from "../../hooks/useDebouncedValue";
import { DEFAULT_LIST_RATIO } from "../../hooks/usePaneResize";
import { formatDateTime } from "../../utils/date";
import { getApiErrorMessage } from "../../utils/error";
import { safeExternalUrl } from "../../utils/url";

const OSS_LIMIT = 50;
const KEYWORD_LIMIT = 30;

type TrendTab = "oss" | "keyword";

function TabButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`cursor-pointer rounded px-3 py-1 text-sm ${
        active
          ? "bg-slate-900 text-white"
          : "text-slate-700 hover:bg-slate-100"
      }`}
    >
      {children}
    </button>
  );
}

function ExternalLinkIcon({ href }: { href: string | null }) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label="原文を開く"
      title="原文を開く"
      className="shrink-0 cursor-pointer text-slate-500 hover:text-blue-700"
    >
      <ExternalLink size={14} aria-hidden="true" />
    </a>
  );
}

function TagChips({
  tags,
  onSelect,
}: {
  tags: string[];
  onSelect?: (tag: string) => void;
}) {
  if (tags.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1">
      {tags.map((tag) => (
        <button
          key={tag}
          type="button"
          onClick={() => onSelect?.(tag)}
          disabled={!onSelect}
          className={`rounded bg-blue-50 px-2 py-0.5 text-[11px] text-blue-700 ${
            onSelect ? "cursor-pointer hover:bg-blue-100 hover:underline" : ""
          }`}
        >
          {tag}
        </button>
      ))}
    </div>
  );
}

function OssRow({
  item,
  selected,
  onSelect,
}: {
  item: TrendOssRepo;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      data-testid={`trend-oss-row-${item.id}`}
      data-selected={selected ? "true" : "false"}
      onClick={onSelect}
      className={`relative w-full cursor-pointer border-l-4 px-3 py-2 text-left ${
        selected
          ? "border-l-slate-800 bg-slate-200"
          : "border-l-transparent hover:bg-slate-50"
      }`}
    >
      <span className="flex items-start gap-2">
        <span className="mt-0.5 w-7 shrink-0 text-right text-xs font-semibold tabular-nums text-slate-500">
          {item.rank}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="break-all text-sm font-semibold text-slate-900">
              {item.full_name}
            </span>
            {item.is_new && (
              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800">
                新着
              </span>
            )}
            {item.stars !== null && (
              <span className="text-[11px] tabular-nums text-amber-700">
                ⭐ {item.stars.toLocaleString("ja-JP")}
              </span>
            )}
          </span>
          {item.description && (
            <span className="mt-0.5 block truncate text-xs text-slate-600">
              {item.description}
            </span>
          )}
          {item.tags.length > 0 && (
            <span className="mt-1 flex flex-wrap gap-1">
              {item.tags.slice(0, 4).map((tag) => (
                <span
                  key={tag}
                  className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600"
                >
                  {tag}
                </span>
              ))}
            </span>
          )}
        </span>
      </span>
    </button>
  );
}

function keywordBadge(item: TrendKeyword): { text: string; className: string } {
  switch (item.label) {
    case "NEW":
      return { text: "新出", className: "bg-emerald-100 text-emerald-800" };
    case "RISING":
      return {
        text: `上昇 ${item.velocity.toFixed(1)}×`,
        className: "bg-amber-100 text-amber-800",
      };
    case "RESURGENT":
      return { text: "再燃", className: "bg-violet-100 text-violet-800" };
    case "RECURRING":
      return { text: "定番", className: "bg-slate-100 text-slate-700" };
    default:
      return item.is_new
        ? { text: "新規", className: "bg-emerald-100 text-emerald-800" }
        : {
            text: `${item.velocity.toFixed(1)}×`,
            className: "bg-blue-100 text-blue-800",
          };
  }
}

function KeywordRow({
  item,
  selected,
  onSelect,
}: {
  item: TrendKeyword;
  selected: boolean;
  onSelect: () => void;
}) {
  const badge = keywordBadge(item);
  return (
    <button
      type="button"
      aria-pressed={selected}
      data-testid={`trend-keyword-row-${encodeURIComponent(item.concept_key ?? item.tag)}`}
      data-selected={selected ? "true" : "false"}
      onClick={onSelect}
      className={`relative w-full cursor-pointer border-l-4 px-3 py-2 text-left ${
        selected
          ? "border-l-slate-800 bg-slate-200"
          : "border-l-transparent hover:bg-slate-50"
      }`}
    >
      <span className="flex items-center justify-between gap-2">
        <span className="min-w-0 break-words text-sm font-semibold text-slate-900">
          {item.tag}
        </span>
        <span
          className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${badge.className}`}
        >
          {badge.text}
        </span>
      </span>
      <span className="mt-0.5 block text-[11px] tabular-nums text-slate-500">
        直近 {item.recent_count} 件 / 基準 {item.baseline_count} 件 ・ 関連記事{" "}
        {item.article_total} 件
      </span>
    </button>
  );
}

function OssDetail({
  item,
  onSelectTag,
}: {
  item: TrendOssRepo;
  onSelectTag: (tag: string) => void;
}) {
  const url = safeExternalUrl(item.url);
  return (
    <div data-testid="trend-oss-detail" className="space-y-3">
      <div className="flex items-start gap-2">
        <h2 className="min-w-0 break-all text-base font-semibold text-slate-900">
          {item.full_name}
        </h2>
        <ExternalLinkIcon href={url} />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-700">
          #{item.rank}
        </span>
        {item.stars !== null && (
          <span className="tabular-nums text-amber-700">
            ⭐ {item.stars.toLocaleString("ja-JP")}
          </span>
        )}
        {item.first_seen && (
          <span>初出 {formatDateTime(item.first_seen, { omitYear: true })}</span>
        )}
        {item.is_new && (
          <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
            新着
          </span>
        )}
      </div>
      {item.description && (
        <p className="text-sm text-slate-700">{item.description}</p>
      )}
      <TagChips tags={item.tags} onSelect={onSelectTag} />
      {item.summary && (
        <div className="rounded border border-slate-200 p-3">
          <MarkdownPreview content={item.summary} />
        </div>
      )}
      {item.long_summary && (
        <div className="rounded border border-slate-200 p-3">
          <MarkdownPreview content={item.long_summary} />
        </div>
      )}
    </div>
  );
}

function KeywordDetail({
  item,
  windowLabel,
}: {
  item: TrendKeyword;
  windowLabel: string;
}) {
  const badge = keywordBadge(item);
  return (
    <div data-testid="trend-keyword-detail" className="space-y-3">
      <h2 className="break-words text-base font-semibold text-slate-900">
        {item.tag}
      </h2>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        <span
          className={`rounded px-1.5 py-0.5 font-semibold tabular-nums ${badge.className}`}
        >
          {badge.text}
        </span>
        <span className="tabular-nums">
          直近 {item.recent_count} 件 / 基準 {item.baseline_count} 件
        </span>
        <span>{windowLabel}</span>
      </div>

      <section>
        <h3 className="text-xs font-semibold text-slate-600">関連する記事</h3>
        {item.articles.length === 0 ? (
          <p className="mt-1 text-xs text-slate-500">
            保持期間内に関連する記事はありません。
          </p>
        ) : (
          <ul className="mt-2 space-y-2">
            {item.articles.map((article) => {
              const url = safeExternalUrl(article.url);
              return (
                <li
                  key={article.id}
                  className="rounded border border-slate-200 p-3"
                >
                  <div className="flex items-start gap-2">
                    <span className="min-w-0 flex-1 text-sm font-medium text-slate-900">
                      {article.title}
                    </span>
                    <ExternalLinkIcon href={url} />
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                    {article.source_name && <span>{article.source_name}</span>}
                    {article.published_at && (
                      <span>
                        {formatDateTime(article.published_at, {
                          omitYear: true,
                        })}
                      </span>
                    )}
                    <span className="tabular-nums">{article.score}</span>
                  </div>
                  {article.summary && (
                    <div className="mt-1">
                      <MarkdownPreview content={article.summary} />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {item.article_total > item.articles.length && (
          <p className="mt-2 text-[11px] text-slate-500">
            ほか {item.article_total - item.articles.length} 件の関連記事があります。
          </p>
        )}
      </section>
    </div>
  );
}

export default function TrendsPage() {
  const [tab, setTab] = useState<TrendTab>("oss");
  const [ossQueryInput, setOssQueryInput] = useState("");
  const [keywordQueryInput, setKeywordQueryInput] = useState("");
  const ossQuery = useDebouncedValue(ossQueryInput, 400);
  const keywordQuery = useDebouncedValue(keywordQueryInput, 400);
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [selectedOssId, setSelectedOssId] = useState<string | null>(null);
  const [selectedKeyword, setSelectedKeyword] = useState<string | null>(null);

  const [ossData, setOssData] = useState<TrendOssListResponse | null>(null);
  const [ossLoading, setOssLoading] = useState(false);
  const [ossError, setOssError] = useState<string | null>(null);
  const [keywordData, setKeywordData] =
    useState<TrendKeywordListResponse | null>(null);
  const [keywordLoading, setKeywordLoading] = useState(false);
  const [keywordError, setKeywordError] = useState<string | null>(null);

  useEffect(() => {
    if (tab !== "oss") return;
    let cancelled = false;
    setOssLoading(true);
    setOssError(null);
    listTrendingOss({
      q: ossQuery.trim() || undefined,
      tag: tagFilter ? [tagFilter] : undefined,
      limit: OSS_LIMIT,
    })
      .then((response) => {
        if (cancelled) return;
        setOssData(response);
      })
      .catch((cause) => {
        if (cancelled) return;
        setOssError(
          getApiErrorMessage(cause, "OSS トレンドの取得に失敗しました"),
        );
      })
      .finally(() => {
        if (!cancelled) setOssLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [tab, ossQuery, tagFilter, refreshKey]);

  useEffect(() => {
    if (tab !== "keyword") return;
    let cancelled = false;
    setKeywordLoading(true);
    setKeywordError(null);
    listTrendingKeywords({
      q: keywordQuery.trim() || undefined,
      limit: KEYWORD_LIMIT,
    })
      .then((response) => {
        if (cancelled) return;
        setKeywordData(response);
      })
      .catch((cause) => {
        if (cancelled) return;
        setKeywordError(
          getApiErrorMessage(cause, "キーワードトレンドの取得に失敗しました"),
        );
      })
      .finally(() => {
        if (!cancelled) setKeywordLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [tab, keywordQuery, refreshKey]);

  const selectedOss = useMemo(
    () => ossData?.items.find((item) => item.id === selectedOssId) ?? null,
    [ossData, selectedOssId],
  );
  const selectedKeywordItem = useMemo(
    () =>
      keywordData?.items.find(
        (item) => (item.concept_key ?? item.tag) === selectedKeyword,
      ) ?? null,
    [keywordData, selectedKeyword],
  );

  const keywordWindow = keywordData?.window;
  const windowLabel = keywordWindow
    ? `直近 ${keywordWindow.recent_days} 日 vs その前 ${keywordWindow.baseline_days} 日（${keywordWindow.min_recent} 件以上）`
    : "";

  useEffect(() => {
    setSelectedOssId(null);
  }, [ossQuery, tagFilter, refreshKey]);

  useEffect(() => {
    setSelectedKeyword(null);
  }, [keywordQuery, refreshKey]);

  const selectTag = (tag: string) => {
    setTagFilter(tag);
    setSelectedOssId(null);
  };

  const reload = () => setRefreshKey((value) => value + 1);

  const renderOssList = () => {
    if (ossError) {
      return (
        <div
          className="rounded border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700"
          data-testid="trend-oss-error"
        >
          <p>{ossError}</p>
          <button
            type="button"
            onClick={reload}
            className="mt-2 cursor-pointer rounded border border-rose-300 px-3 py-1 text-xs"
          >
            再読み込み
          </button>
        </div>
      );
    }
    if (ossLoading && !ossData) {
      return (
        <p className="p-4 text-sm text-slate-500" data-testid="trend-oss-loading">
          読み込み中…
        </p>
      );
    }
    if (ossData && ossData.items.length === 0) {
      return (
        <p className="p-4 text-sm text-slate-500" data-testid="trend-oss-empty">
          条件に一致する OSS はありません。
        </p>
      );
    }
    return (
      <div className="divide-y divide-slate-100">
        {ossData?.items.map((item) => (
          <OssRow
            key={item.id}
            item={item}
            selected={item.id === selectedOssId}
            onSelect={() => setSelectedOssId(item.id)}
          />
        ))}
      </div>
    );
  };

  const renderKeywordList = () => {
    if (keywordError) {
      return (
        <div
          className="rounded border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700"
          data-testid="trend-keyword-error"
        >
          <p>{keywordError}</p>
          <button
            type="button"
            onClick={reload}
            className="mt-2 cursor-pointer rounded border border-rose-300 px-3 py-1 text-xs"
          >
            再読み込み
          </button>
        </div>
      );
    }
    if (keywordLoading && !keywordData) {
      return (
        <p
          className="p-4 text-sm text-slate-500"
          data-testid="trend-keyword-loading"
        >
          読み込み中…
        </p>
      );
    }
    if (keywordData && keywordData.items.length === 0) {
      return (
        <p
          className="p-4 text-sm text-slate-500"
          data-testid="trend-keyword-empty"
        >
          急増しているキーワードはありません。
        </p>
      );
    }
    return (
      <div className="divide-y divide-slate-100">
        {keywordData?.items.map((item) => {
          const keywordId = item.concept_key ?? item.tag;
          return (
            <KeywordRow
              key={keywordId}
              item={item}
              selected={keywordId === selectedKeyword}
              onSelect={() => setSelectedKeyword(keywordId)}
            />
          );
        })}
      </div>
    );
  };

  const mobileOpen =
    tab === "oss" ? selectedOss !== null : selectedKeywordItem !== null;

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white p-3 sm:p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-base font-semibold">トレンド</h1>
          <div
            role="group"
            aria-label="トレンドの種類"
            className="flex items-center gap-1"
          >
            <TabButton active={tab === "oss"} onClick={() => setTab("oss")}>
              OSS
            </TabButton>
            <TabButton
              active={tab === "keyword"}
              onClick={() => setTab("keyword")}
            >
              キーワード
            </TabButton>
          </div>
          {tab === "oss" && tagFilter && (
            <span className="inline-flex items-center gap-1 rounded bg-blue-50 px-2 py-0.5 text-xs text-blue-700">
              タグ: {tagFilter}
              <button
                type="button"
                aria-label="タグ絞り込みを解除"
                onClick={() => setTagFilter(null)}
                className="cursor-pointer rounded hover:bg-blue-100"
              >
                <X size={12} aria-hidden="true" />
              </button>
            </span>
          )}
          <input
            type="search"
            value={tab === "oss" ? ossQueryInput : keywordQueryInput}
            onChange={(event) =>
              tab === "oss"
                ? setOssQueryInput(event.target.value)
                : setKeywordQueryInput(event.target.value)
            }
            placeholder={
              tab === "oss"
                ? "リポジトリ・説明・タグを検索"
                : "キーワードを検索"
            }
            aria-label="トレンドを検索"
            id="trend-search"
            name="trend-search"
            className="w-full min-w-0 rounded border border-slate-300 px-2 py-1 text-sm sm:w-auto sm:flex-1"
          />
          <button
            type="button"
            onClick={reload}
            aria-label="再読み込み"
            title="再読み込み"
            className="inline-flex cursor-pointer items-center justify-center rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw size={16} aria-hidden="true" />
          </button>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          {tab === "oss"
            ? `GitHub Trending（週間）${
                ossData?.fetched_at
                  ? ` ・ 最終取得 ${formatDateTime(ossData.fetched_at, {
                      omitYear: true,
                    })}`
                  : ""
              }`
            : windowLabel}
        </p>
      </header>

      <div className="flex min-h-0 flex-1 flex-col">
        <MasterDetailLayout
          mobileOpen={mobileOpen}
          onBack={() => {
            setSelectedOssId(null);
            setSelectedKeyword(null);
          }}
          mobileTitle={tab === "oss" ? "OSS 詳細" : "キーワード詳細"}
          paneOptions={{
            defaultSize: DEFAULT_LIST_RATIO,
            minSize: 280,
            minOther: 320,
            storageKey: "trends",
          }}
          list={
            <div className="flex h-full min-h-0 flex-col">
              <div
                className="min-h-0 flex-1 overflow-y-auto"
                aria-busy={tab === "oss" ? ossLoading : keywordLoading}
                data-testid="trend-list-scroll"
              >
                {tab === "oss" ? renderOssList() : renderKeywordList()}
              </div>
            </div>
          }
          detail={
            <div className="h-full overflow-y-auto p-3 sm:p-4">
              {tab === "oss" ? (
                selectedOss ? (
                  <OssDetail item={selectedOss} onSelectTag={selectTag} />
                ) : (
                  <p className="text-sm text-slate-500">
                    一覧から OSS を選択してください。
                  </p>
                )
              ) : selectedKeywordItem ? (
                <KeywordDetail
                  item={selectedKeywordItem}
                  windowLabel={windowLabel}
                />
              ) : (
                <p className="text-sm text-slate-500">
                  一覧からキーワードを選択してください。
                </p>
              )}
            </div>
          }
        />
      </div>
    </div>
  );
}
