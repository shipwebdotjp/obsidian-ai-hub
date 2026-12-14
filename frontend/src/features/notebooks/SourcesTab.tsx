import { useState } from "react";
import { ExternalLink, Plus, Search, Trash2 } from "lucide-react";
import {
  registerNotebookSource,
  removeNotebookSource,
  searchNotebookProvider,
  updateNotebookSourcePolicy,
} from "./notebookApi";
import { sourceStatusBadge } from "./notebookStatus";
import {
  MANUAL_SOURCE_PROVIDER_KIND,
  type NotebookSourceContextPolicy,
  type NotebookSourceItem,
  type SourceCandidate,
} from "./types";

const POLICY_OPTIONS: { value: NotebookSourceContextPolicy; label: string }[] = [
  { value: "manual", label: "manual" },
  { value: "retrievable", label: "retrievable" },
];

function policyValue(value: string): NotebookSourceContextPolicy {
  return value === "retrievable" ? "retrievable" : "manual";
}

function candidateLabel(candidate: SourceCandidate): string {
  return candidate.title || candidate.normalized_url || candidate.canonical_key;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export interface SourcesTabProps {
  notebookId: string;
  sources: NotebookSourceItem[];
  onChanged: () => Promise<void> | void;
  notify: (msg: string, kind?: "info" | "error") => void;
}

export default function SourcesTab({
  notebookId,
  sources,
  onChanged,
  notify,
}: SourcesTabProps) {
  const [query, setQuery] = useState("");
  const [k, setK] = useState(10);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [results, setResults] = useState<SourceCandidate[]>([]);
  const [provider, setProvider] = useState<string | null>(null);
  const [registeringKey, setRegisteringKey] = useState<string | null>(null);
  const [busySourceId, setBusySourceId] = useState<string | null>(null);

  const [manualOpen, setManualOpen] = useState(false);
  const [manualUrl, setManualUrl] = useState("");
  const [manualTitle, setManualTitle] = useState("");
  const [manualExcerpt, setManualExcerpt] = useState("");
  const [manualPolicy, setManualPolicy] =
    useState<NotebookSourceContextPolicy>("manual");
  const [manualSaving, setManualSaving] = useState(false);

  const handleSearch = async () => {
    const q = query.trim();
    if (!q || searching) return;
    setSearching(true);
    setSearchError(null);
    try {
      const res = await searchNotebookProvider(notebookId, q, k);
      setResults(res.items);
      setProvider(res.provider);
    } catch (err) {
      setSearchError(errorMessage(err, "資料検索に失敗しました。"));
      setResults([]);
    } finally {
      setSearching(false);
    }
  };

  const handleRegister = async (candidate: SourceCandidate) => {
    const key = `${candidate.provider_kind}:${candidate.canonical_key}`;
    if (registeringKey) return;
    setRegisteringKey(key);
    try {
      await registerNotebookSource(notebookId, {
        candidate,
        context_policy: "manual",
      });
      setResults((prev) =>
        prev.filter(
          (item) =>
            `${item.provider_kind}:${item.canonical_key}` !== key,
        ),
      );
      notify("資料をNotebookに追加しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      setRegisteringKey(null);
    }
  };

  const handleManualAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (manualSaving) return;
    const url = manualUrl.trim();
    if (!url) {
      notify("URLを入力してください。", "error");
      return;
    }
    setManualSaving(true);
    try {
      const candidate: SourceCandidate = {
        provider_kind: MANUAL_SOURCE_PROVIDER_KIND,
        canonical_key: url,
        normalized_url: url,
        title: manualTitle.trim() || undefined,
        excerpt: manualExcerpt.trim() || undefined,
      };
      await registerNotebookSource(notebookId, {
        candidate,
        context_policy: manualPolicy,
      });
      setManualUrl("");
      setManualTitle("");
      setManualExcerpt("");
      setManualOpen(false);
      notify("資料をNotebookに追加しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      setManualSaving(false);
    }
  };

  const handlePolicyChange = async (
    item: NotebookSourceItem,
    next: NotebookSourceContextPolicy,
  ) => {
    if (busySourceId) return;
    setBusySourceId(item.notebook_source_id);
    try {
      await updateNotebookSourcePolicy(
        notebookId,
        item.notebook_source_id,
        next,
      );
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "文脈ポリシーの更新に失敗しました。"), "error");
    } finally {
      setBusySourceId(null);
    }
  };

  const handleRemove = async (item: NotebookSourceItem) => {
    if (busySourceId) return;
    setBusySourceId(item.notebook_source_id);
    try {
      await removeNotebookSource(notebookId, item.notebook_source_id);
      notify("資料をNotebookから外しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "資料の削除に失敗しました。"), "error");
    } finally {
      setBusySourceId(null);
    }
  };

  return (
    <div className="space-y-4 p-4">
      <section className="rounded-lg border border-slate-200 bg-white p-3">
        <h3 className="mb-2 text-xs font-bold text-slate-700">資料を検索して追加</h3>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSearch();
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <div className="flex min-w-0 flex-1 items-center gap-1 rounded border border-slate-300 px-2 py-1">
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="出版物・資料を検索"
              aria-label="提供元の資料検索"
              data-testid="provider-search-input"
              className="min-w-0 flex-1 bg-transparent text-sm focus:outline-none"
            />
          </div>
          <select
            value={k}
            onChange={(e) => setK(Number(e.target.value))}
            aria-label="検索件数"
            className="cursor-pointer rounded border border-slate-300 px-2 py-1 text-xs"
          >
            <option value={5}>5件</option>
            <option value={10}>10件</option>
            <option value={20}>20件</option>
          </select>
          <button
            type="submit"
            disabled={searching || !query.trim()}
            data-testid="provider-search-submit"
            className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {searching ? "検索中…" : "検索"}
          </button>
        </form>

        {provider && (
          <p className="mt-2 text-[10px] text-slate-400">提供元: {provider}</p>
        )}
        {searchError && (
          <p className="mt-2 rounded border border-rose-200 bg-rose-50 p-2 text-xs text-rose-700">
            {searchError}
          </p>
        )}
        {results.length > 0 && (
          <ul className="mt-2 divide-y divide-slate-100 rounded border border-slate-200">
            {results.map((candidate) => {
              const key = `${candidate.provider_kind}:${candidate.canonical_key}`;
              return (
                <li
                  key={key}
                  data-testid="provider-search-result"
                  className="flex items-start gap-2 p-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-semibold text-slate-800">
                      {candidateLabel(candidate)}
                    </p>
                    {candidate.position_label && (
                      <p className="text-[10px] text-slate-500">
                        位置: {candidate.position_label}
                      </p>
                    )}
                    {candidate.excerpt && (
                      <p className="mt-0.5 line-clamp-2 text-[11px] text-slate-500">
                        {candidate.excerpt}
                      </p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleRegister(candidate)}
                    disabled={registeringKey !== null}
                    data-testid="provider-search-add"
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded bg-slate-900 px-2 py-1 text-[11px] text-white hover:bg-slate-700 disabled:opacity-50"
                  >
                    <Plus className="h-3 w-3" />
                    追加
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        <div className="mt-3 border-t border-slate-100 pt-2">
          <button
            type="button"
            onClick={() => setManualOpen((v) => !v)}
            data-testid="manual-form-toggle"
            className="cursor-pointer text-xs font-medium text-blue-700 hover:underline"
          >
            URLを手入力して追加
          </button>
          {manualOpen && (
            <form onSubmit={handleManualAdd} className="mt-2 space-y-2">
              <input
                type="url"
                value={manualUrl}
                onChange={(e) => setManualUrl(e.target.value)}
                placeholder="https://example.com/..."
                aria-label="資料URL"
                data-testid="manual-url"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <input
                type="text"
                value={manualTitle}
                onChange={(e) => setManualTitle(e.target.value)}
                placeholder="題名（任意）"
                aria-label="資料の題名"
                data-testid="manual-title"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <textarea
                value={manualExcerpt}
                onChange={(e) => setManualExcerpt(e.target.value)}
                rows={2}
                placeholder="抜粋（任意）"
                aria-label="資料の抜粋"
                data-testid="manual-excerpt"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2">
                <select
                  value={manualPolicy}
                  onChange={(e) =>
                    setManualPolicy(e.target.value as NotebookSourceContextPolicy)
                  }
                  aria-label="手入力資料の文脈ポリシー"
                  className="cursor-pointer rounded border border-slate-300 px-2 py-1 text-xs"
                >
                  {POLICY_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  disabled={manualSaving}
                  data-testid="manual-submit"
                  className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {manualSaving ? "追加中…" : "追加"}
                </button>
              </div>
            </form>
          )}
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-xs font-bold text-slate-700">
          登録済みの資料 ({sources.length})
        </h3>
        {sources.length === 0 ? (
          <p className="rounded border border-dashed border-slate-200 p-4 text-xs text-slate-500">
            登録された資料はありません。検索結果またはURLから追加してください。
          </p>
        ) : (
          <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200 bg-white">
            {sources.map((item) => {
              const badge = sourceStatusBadge(item.representation);
              const source = item.source;
              const link = source.normalized_url;
              return (
                <li
                  key={item.notebook_source_id}
                  data-testid="source-row"
                  className="space-y-2 p-3 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-slate-800">
                        {source.title || source.canonical_key}
                      </p>
                      <p className="mt-0.5 text-[10px] text-slate-400">
                        {source.provider_kind} / {source.canonical_key}
                        {source.language ? ` / ${source.language}` : ""}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <span
                        data-testid="source-status"
                        data-status={badge.status}
                        className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${badge.className}`}
                      >
                        {badge.label}
                      </span>
                      <button
                        type="button"
                        onClick={() => void handleRemove(item)}
                        disabled={busySourceId === item.notebook_source_id}
                        aria-label="Notebookから資料を外す"
                        data-testid="source-remove"
                        className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="flex items-center gap-1 text-[11px] text-slate-600">
                      文脈:
                      <select
                        value={policyValue(item.context_policy)}
                        onChange={(e) =>
                          void handlePolicyChange(
                            item,
                            e.target.value as NotebookSourceContextPolicy,
                          )
                        }
                        disabled={busySourceId === item.notebook_source_id}
                        aria-label="資料の文脈ポリシー"
                        data-testid="source-policy"
                        className="cursor-pointer rounded border border-slate-300 bg-white px-1 py-0.5 text-[11px] disabled:opacity-50"
                      >
                        {POLICY_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    {link && (
                      <a
                        href={link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-blue-700 hover:underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        原典を開く
                      </a>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
