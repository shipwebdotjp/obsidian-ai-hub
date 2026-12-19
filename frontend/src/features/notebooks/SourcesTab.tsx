import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, ChevronDown, ExternalLink, Pin, PinOff, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import {
  addNotebookPastedText,
  addNotebookWebExtractSource,
  enqueueNotebookFetch,
  getNotebookFetchJob,
  getNotebookSourceContent,
  pinNotebookPassage,
  registerNotebookSource,
  removeNotebookSource,
  searchNotebookProvider,
  setNotebookBrief,
  unpinNotebookPassage,
  updateNotebookSourcePolicy,
  uploadNotebookFile,
} from "./notebookApi";
import {
  fetchJobBadgeClass,
  fetchJobLabel,
  sourceCanFetch,
  sourceStatusBadge,
} from "./notebookStatus";
import {
  DOCUMENT_UPLOAD_ACCEPT,
  DOCUMENT_UPLOAD_MAX_BYTES,
  DOCUMENT_UPLOAD_TEXT_MAX_BYTES,
  documentUploadMaxBytes,
} from "../../utils/documentFiles";
import {
  DEFAULT_SOURCE_CONTEXT_POLICY,
  MANUAL_SOURCE_PROVIDER_KIND,
  type NotebookPinnedPassage,
  type NotebookSourceContentResponse,
  type NotebookSourceContextPolicy,
  type NotebookSourceItem,
  type SourceCandidate,
} from "./types";

/** brief の上限（API 側の cap と揃える）。 */
export const NOTEBOOK_BRIEF_MAX_CHARS = 2000;
/** 貼り付けテキストの上限（API 側の MAX_PASTED_TEXT_BYTES と揃える）。 */
export const NOTEBOOK_PASTED_TEXT_MAX_BYTES = 1024 * 1024;
/** 閲覧ビューアーで一度に描画する段落数。 */
export const SOURCE_PASSAGE_PAGE_SIZE = 20;

const POLICY_OPTIONS: { value: NotebookSourceContextPolicy; label: string }[] = [
  { value: "manual", label: "manual" },
  { value: "retrievable", label: "retrievable" },
  { value: "pinned", label: "pinned" },
];

/** 追加時のポリシー。pinned は固定した段落ができてから選ぶ。 */
const REGISTER_POLICY_OPTIONS: {
  value: NotebookSourceContextPolicy;
  label: string;
}[] = [
  { value: "retrievable", label: "retrievable" },
  { value: "manual", label: "manual" },
];


function policyValue(value: string): NotebookSourceContextPolicy {
  if (value === "retrievable" || value === "pinned") return value;
  return "manual";
}

function candidateLabel(candidate: SourceCandidate): string {
  return candidate.title || candidate.normalized_url || candidate.canonical_key;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function registerPolicyOptions() {
  return REGISTER_POLICY_OPTIONS.map((option) => (
    <option key={option.value} value={option.value}>
      {option.label}
    </option>
  ));
}

function RegisterPolicySelect({
  value,
  onChange,
  ariaLabel,
  testId,
}: {
  value: NotebookSourceContextPolicy;
  onChange: (value: NotebookSourceContextPolicy) => void;
  ariaLabel: string;
  testId?: string;
}) {
  return (
    <select
      value={value}
      onChange={(e) =>
        onChange(e.target.value as NotebookSourceContextPolicy)
      }
      aria-label={ariaLabel}
      data-testid={testId}
      className="cursor-pointer rounded border border-slate-300 px-2 py-1 text-xs"
    >
      {registerPolicyOptions()}
    </select>
  );
}

export interface SourcesTabProps {
  notebookId: string;
  sources: NotebookSourceItem[];
  /** 毎ターン注入するbrief（未指定は空）。 */
  brief?: string;
  /** 固定した段落（詳細 API が返すプレビュー）。 */
  pinnedPassages?: NotebookPinnedPassage[];
  /** アーカイブ中は新しい段落を固定できない（解除は可能）。 */
  archived?: boolean;
  onChanged: () => Promise<void> | void;
  notify: (msg: string, kind?: "info" | "error") => void;
}

interface SourceContentEntry {
  key: string;
  loading: boolean;
  data?: NotebookSourceContentResponse;
  error?: string;
}

function sourceContentKey(item: NotebookSourceItem): string {
  const representation = item.representation;
  return `${item.notebook_source_id}:${representation?.representation_id ?? ""}:${representation?.kind ?? ""}:${representation?.status ?? ""}`;
}

interface FetchJobState {
  jobId: string;
  state: string;
  inProgress: boolean;
}

export default function SourcesTab({
  notebookId,
  sources,
  brief = "",
  pinnedPassages = [],
  archived = false,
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

  const [briefDraft, setBriefDraft] = useState(brief);
  const [briefSaving, setBriefSaving] = useState(false);

  const [pinBusy, setPinBusy] = useState<string | null>(null);
  const [fetchJobs, setFetchJobs] = useState<Record<string, FetchJobState>>({});
  const [fetchRefreshing, setFetchRefreshing] = useState<string | null>(null);
  // 実行中の取得は自動で読み直す（終了状態になるまで）。
  const pollTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  // Notebook 切り替え・unmount 後に古い応答で状態を書き換えないための世代。
  const pollGeneration = useRef(0);

  const [manualOpen, setManualOpen] = useState(false);
  const [manualUrl, setManualUrl] = useState("");
  const [manualTitle, setManualTitle] = useState("");
  const [manualExcerpt, setManualExcerpt] = useState("");
  const [manualPolicy, setManualPolicy] =
    useState<NotebookSourceContextPolicy>(DEFAULT_SOURCE_CONTEXT_POLICY);
  const [manualSaving, setManualSaving] = useState(false);

  const [pastedOpen, setPastedOpen] = useState(false);
  const [pastedTitle, setPastedTitle] = useState("");
  const [pastedText, setPastedText] = useState("");
  const [pastedPolicy, setPastedPolicy] =
    useState<NotebookSourceContextPolicy>(DEFAULT_SOURCE_CONTEXT_POLICY);
  const [pastedSaving, setPastedSaving] = useState(false);
  const pastedByteLength = useMemo(
    () => new TextEncoder().encode(pastedText).length,
    [pastedText],
  );

  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadPolicy, setUploadPolicy] =
    useState<NotebookSourceContextPolicy>(DEFAULT_SOURCE_CONTEXT_POLICY);
  const [uploadSaving, setUploadSaving] = useState(false);

  const [webOpen, setWebOpen] = useState(false);
  const [webUrl, setWebUrl] = useState("");
  const [webTitle, setWebTitle] = useState("");
  const [webPolicy, setWebPolicy] =
    useState<NotebookSourceContextPolicy>(DEFAULT_SOURCE_CONTEXT_POLICY);
  const [webSaving, setWebSaving] = useState(false);

  const [expandedSourceId, setExpandedSourceId] = useState<string | null>(null);
  const [sourceContents, setSourceContents] = useState<
    Record<string, SourceContentEntry>
  >({});
  const [visiblePassages, setVisiblePassages] = useState<Record<string, number>>(
    {},
  );

  // 保存済み brief が変わったら下書きも追従する（自分の保存直後は同じ値）。
  // Notebook を切り替えたときは、brief が同じ空文字でも前の下書きを残さない。
  useEffect(() => {
    setBriefDraft(brief);
  }, [brief, notebookId]);

  // 取得 job は Notebook ごとの状態なので、切り替え時に持ち越さない。
  useEffect(() => {
    setFetchJobs({});
  }, [notebookId]);

  // 追加フォームの未送信入力も Notebook ごとの状態なので切り替え時に破棄する。
  useEffect(() => {
    setManualOpen(false);
    setManualUrl("");
    setManualTitle("");
    setManualExcerpt("");
    setManualPolicy(DEFAULT_SOURCE_CONTEXT_POLICY);
    setManualSaving(false);
    setPastedOpen(false);
    setPastedTitle("");
    setPastedText("");
    setPastedPolicy(DEFAULT_SOURCE_CONTEXT_POLICY);
    setPastedSaving(false);
    setUploadOpen(false);
    setUploadFile(null);
    setUploadTitle("");
    setUploadPolicy(DEFAULT_SOURCE_CONTEXT_POLICY);
    setUploadSaving(false);
    setWebOpen(false);
    setWebUrl("");
    setWebTitle("");
    setWebPolicy(DEFAULT_SOURCE_CONTEXT_POLICY);
    setWebSaving(false);
    setExpandedSourceId(null);
    setSourceContents({});
    setVisiblePassages({});
  }, [notebookId]);

  const clearPollTimer = (sourceId?: string) => {
    if (sourceId === undefined) {
      for (const timer of Object.values(pollTimers.current)) {
        clearTimeout(timer);
      }
      pollTimers.current = {};
      return;
    }
    const timer = pollTimers.current[sourceId];
    if (timer) {
      clearTimeout(timer);
      delete pollTimers.current[sourceId];
    }
  };

  // 画面を離れる／Notebookを切り替えたら未発火の読み直しを止め、
  // 実行中の応答が古い状態を書き戻さないよう世代を進める。
  useEffect(() => {
    return () => {
      pollGeneration.current += 1;
      clearPollTimer();
    };
  }, [notebookId]);

  const canUsePinned = brief.trim() !== "" || pinnedPassages.length > 0;
  const registeredKeys = new Set(
    sources.map(
      (item) => `${item.source.provider_kind}:${item.source.canonical_key}`,
    ),
  );
  const pinnedIds = new Set(pinnedPassages.map((pin) => pin.passage_id));
  const pinnedBySource = new Map<string, NotebookPinnedPassage[]>();
  for (const pin of pinnedPassages) {
    if (!pin.source_id) continue;
    const list = pinnedBySource.get(pin.source_id) ?? [];
    list.push(pin);
    pinnedBySource.set(pin.source_id, list);
  }

  const loadSourceContent = useCallback(
    async (item: NotebookSourceItem) => {
      const sourceKey = item.notebook_source_id;
      const key = sourceContentKey(item);
      const generation = pollGeneration.current;
      setSourceContents((prev) => ({
        ...prev,
        [sourceKey]: { key, loading: true },
      }));
      try {
        const data = await getNotebookSourceContent(notebookId, sourceKey);
        if (generation !== pollGeneration.current) return;
        setSourceContents((prev) => {
          const current = prev[sourceKey];
          if (!current || current.key !== key) return prev;
          return { ...prev, [sourceKey]: { key, loading: false, data } };
        });
      } catch (err) {
        if (generation !== pollGeneration.current) return;
        setSourceContents((prev) => {
          const current = prev[sourceKey];
          if (!current || current.key !== key) return prev;
          return {
            ...prev,
            [sourceKey]: {
              key,
              loading: false,
              error: errorMessage(err, "資料の本文の読み込みに失敗しました。"),
            },
          };
        });
      }
    },
    [notebookId],
  );

  const toggleSourceContent = (item: NotebookSourceItem) => {
    const sourceKey = item.notebook_source_id;
    if (expandedSourceId === sourceKey) {
      setExpandedSourceId(null);
      return;
    }
    setExpandedSourceId(sourceKey);
    const key = sourceContentKey(item);
    const entry = sourceContents[sourceKey];
    if (!entry || entry.key !== key) {
      void loadSourceContent(item);
    }
  };

  // 展開中に取得状態が進んで representation が変わったら本文を取り直す。
  useEffect(() => {
    if (expandedSourceId === null) return;
    const item = sources.find(
      (candidate) => candidate.notebook_source_id === expandedSourceId,
    );
    if (!item) {
      setExpandedSourceId(null);
      return;
    }
    const key = sourceContentKey(item);
    const entry = sourceContents[expandedSourceId];
    if (!entry || entry.key !== key) {
      void loadSourceContent(item);
    }
  }, [expandedSourceId, sources, sourceContents, loadSourceContent]);

  const refreshAfterAdd = async (generation: number) => {
    try {
      await onChanged();
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料一覧の更新に失敗しました。"), "error");
    }
  };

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
    const generation = pollGeneration.current;
    setRegisteringKey(key);
    try {
      await registerNotebookSource(notebookId, {
        candidate,
        context_policy: DEFAULT_SOURCE_CONTEXT_POLICY,
      });
      if (generation !== pollGeneration.current) return;
      setResults((prev) =>
        prev.filter(
          (item) =>
            `${item.provider_kind}:${item.canonical_key}` !== key,
        ),
      );
      notify("資料をNotebookに追加しました。", "info");
      await refreshAfterAdd(generation);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      if (generation === pollGeneration.current) setRegisteringKey(null);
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
    const generation = pollGeneration.current;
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
      if (generation !== pollGeneration.current) return;
      setManualUrl("");
      setManualTitle("");
      setManualExcerpt("");
      setManualOpen(false);
      notify("資料をNotebookに追加しました。", "info");
      await refreshAfterAdd(generation);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      if (generation === pollGeneration.current) setManualSaving(false);
    }
  };

  const handlePastedAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (pastedSaving) return;
    if (!pastedText.trim()) {
      notify("貼り付けるテキストを入力してください。", "error");
      return;
    }
    if (pastedByteLength > NOTEBOOK_PASTED_TEXT_MAX_BYTES) {
      notify(
        `テキストが大きすぎます（上限 ${NOTEBOOK_PASTED_TEXT_MAX_BYTES} バイト）。`,
        "error",
      );
      return;
    }
    const generation = pollGeneration.current;
    setPastedSaving(true);
    try {
      await addNotebookPastedText(notebookId, {
        title: pastedTitle.trim() || undefined,
        text: pastedText,
        context_policy: pastedPolicy,
      });
      if (generation !== pollGeneration.current) return;
      setPastedTitle("");
      setPastedText("");
      setPastedOpen(false);
      notify("資料をNotebookに追加しました。", "info");
      await refreshAfterAdd(generation);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      if (generation === pollGeneration.current) setPastedSaving(false);
    }
  };

  const handleUploadAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (uploadSaving) return;
    if (!uploadFile) {
      notify("アップロードするファイルを選択してください。", "error");
      return;
    }
    const maxBytes = documentUploadMaxBytes(uploadFile.name);
    if (uploadFile.size > maxBytes) {
      notify(
        `ファイルが大きすぎます（上限 ${maxBytes / (1024 * 1024)}MB）。`,
        "error",
      );
      return;
    }
    const generation = pollGeneration.current;
    setUploadSaving(true);
    try {
      await uploadNotebookFile(notebookId, {
        file: uploadFile,
        title: uploadTitle.trim() || undefined,
        context_policy: uploadPolicy,
      });
      if (generation !== pollGeneration.current) return;
      setUploadFile(null);
      setUploadTitle("");
      setUploadOpen(false);
      notify("資料をNotebookに追加しました。", "info");
      await refreshAfterAdd(generation);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      if (generation === pollGeneration.current) setUploadSaving(false);
    }
  };

  const handleBriefSave = async (next: string) => {
    if (briefSaving) return;
    setBriefSaving(true);
    try {
      const saved = await setNotebookBrief(notebookId, next);
      const stored = saved.notebook?.brief ?? next.trim();
      setBriefDraft(stored);
      notify(stored ? "briefを保存しました。" : "briefを解除しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "briefの保存に失敗しました。"), "error");
    } finally {
      setBriefSaving(false);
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
      clearPollTimer(item.source.source_id);
      setFetchJobs((prev) => {
        if (!(item.source.source_id in prev)) return prev;
        const next = { ...prev };
        delete next[item.source.source_id];
        return next;
      });
      notify("資料をNotebookから外しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "資料の削除に失敗しました。"), "error");
    } finally {
      setBusySourceId(null);
    }
  };

  const handlePin = async (passageId: string) => {
    if (pinBusy) return;
    setPinBusy(passageId);
    try {
      await pinNotebookPassage(notebookId, passageId);
      notify("段落を固定しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "段落の固定に失敗しました。"), "error");
    } finally {
      setPinBusy(null);
    }
  };

  const handleUnpin = async (passageId: string) => {
    if (pinBusy) return;
    setPinBusy(passageId);
    try {
      await unpinNotebookPassage(notebookId, passageId);
      notify("段落の固定を解除しました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "固定の解除に失敗しました。"), "error");
    } finally {
      setPinBusy(null);
    }
  };

  const readFetchJob = async (sourceId: string, jobId: string) => {
    const generation = pollGeneration.current;
    try {
      const detail = await getNotebookFetchJob(notebookId, jobId);
      if (generation !== pollGeneration.current) return;
      setFetchJobs((prev) => {
        return {
          ...prev,
          [sourceId]: {
            jobId,
            state: detail.state,
            inProgress: detail.in_progress,
          },
        };
      });
      clearPollTimer(sourceId);
      if (detail.in_progress) {
        // Follow the job while the worker owns it; a terminal state or
        // unmount cancels the next read.
        pollTimers.current[sourceId] = setTimeout(() => {
          delete pollTimers.current[sourceId];
          void readFetchJob(sourceId, jobId);
        }, 4000);
      }
      // A terminal state changes the Source card (representation) and may add
      // passages, so the detail has to reload; otherwise the row would show a
      // stale "参照のみ" badge next to a finished job.
      if (
        detail.state !== "pending" &&
        detail.state !== "fetching" &&
        detail.state !== "none"
      ) {
        await onChanged();
      }
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      // Keep the last known state but stop pretending it is still running.
      clearPollTimer(sourceId);
      setFetchJobs((prev) => {
        const previous = prev[sourceId];
        if (!previous) return prev;
        return { ...prev, [sourceId]: { ...previous, inProgress: false } };
      });
      notify(errorMessage(err, "取得状況の読み込みに失敗しました。"), "error");
    }
  };

  const seedFetchJob = (sourceId: string, jobId: string, state: string) => {
    setFetchJobs((prev) => ({
      ...prev,
      [sourceId]: {
        jobId,
        state,
        inProgress: state === "pending" || state === "fetching",
      },
    }));
  };

  const handleFetch = async (item: NotebookSourceItem) => {
    const sourceId = item.source.source_id;
    if (busySourceId) return;
    const generation = pollGeneration.current;
    setBusySourceId(item.notebook_source_id);
    try {
      const job = await enqueueNotebookFetch(notebookId, sourceId);
      if (generation !== pollGeneration.current) return;
      seedFetchJob(sourceId, job.job_id, job.state);
      notify("全文取得を受け付けました。", "info");
      await readFetchJob(sourceId, job.job_id);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "全文取得を開始できませんでした。"), "error");
    } finally {
      setBusySourceId(null);
    }
  };

  const handleFetchRefresh = async (item: NotebookSourceItem) => {
    const sourceId = item.source.source_id;
    const job = fetchJobs[sourceId];
    if (!job || fetchRefreshing || busySourceId) return;
    setFetchRefreshing(sourceId);
    try {
      await readFetchJob(sourceId, job.jobId);
    } finally {
      setFetchRefreshing(null);
    }
  };

  const handleWebAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (webSaving) return;
    const url = webUrl.trim();
    if (!url) {
      notify("URLを入力してください。", "error");
      return;
    }
    const generation = pollGeneration.current;
    setWebSaving(true);
    try {
      const result = await addNotebookWebExtractSource(notebookId, {
        url,
        title: webTitle.trim() || undefined,
        context_policy: webPolicy,
      });
      if (generation !== pollGeneration.current) return;
      setWebUrl("");
      setWebTitle("");
      setWebOpen(false);
      const sourceId = result.source.source_id;
      const job = result.fetch_job;
      if (job?.job_id) {
        seedFetchJob(sourceId, job.job_id, job.state);
      }
      notify(
        job
          ? "Webページを追加し、全文取得を開始しました。"
          : "資料をNotebookに追加しました。",
        "info",
      );
      await refreshAfterAdd(generation);
      if (generation === pollGeneration.current && job?.job_id) {
        void readFetchJob(sourceId, job.job_id);
      }
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      notify(errorMessage(err, "資料の追加に失敗しました。"), "error");
    } finally {
      if (generation === pollGeneration.current) setWebSaving(false);
    }
  };

  return (
    <div className="h-full space-y-4 overflow-y-auto p-4">
      <section className="rounded-lg border border-slate-200 bg-white p-3">
        <h3 className="mb-1 text-xs font-bold text-slate-700">Notebookのbrief</h3>
        <p className="mb-2 text-[11px] text-slate-500">
          毎ターンAgentへ渡す短い前提です。空にすると無効になります。
        </p>
        <textarea
          value={briefDraft}
          onChange={(e) => setBriefDraft(e.target.value)}
          rows={3}
          maxLength={NOTEBOOK_BRIEF_MAX_CHARS}
          placeholder="例: 祈りをテーマに15分で話す。聞き手は高齢者が中心。"
          aria-label="Notebookのbrief"
          data-testid="notebook-brief-input"
          className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
        />
        <div className="mt-2 flex items-center justify-between gap-2">
          <span className="text-[10px] text-slate-400">
            {briefDraft.length} / {NOTEBOOK_BRIEF_MAX_CHARS}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleBriefSave("")}
              disabled={briefSaving || (!brief && !briefDraft)}
              data-testid="notebook-brief-clear"
              className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              解除
            </button>
            <button
              type="button"
              onClick={() => void handleBriefSave(briefDraft)}
              disabled={briefSaving || briefDraft === brief}
              data-testid="notebook-brief-save"
              className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {briefSaving ? "保存中…" : "保存"}
            </button>
          </div>
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h3 className="text-xs font-bold text-slate-700">
            固定した段落 ({pinnedPassages.length})
          </h3>
          {!canUsePinned && (
            <span
              data-testid="pinned-policy-hint"
              className="text-[10px] text-slate-500"
            >
              briefまたは固定した段落があると pinned を選べます
            </span>
          )}
        </div>
        {pinnedPassages.length === 0 ? (
          <p className="rounded border border-dashed border-slate-200 p-3 text-[11px] text-slate-500">
            固定した段落はありません。全文取得後に検索結果や資料の段落から固定できます。
          </p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {pinnedPassages.map((pin) => (
              <li
                key={pin.passage_id}
                data-testid="pinned-passage-row"
                data-passage-id={pin.passage_id}
                className="flex items-start gap-2 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[11px] font-semibold text-slate-700">
                    {pin.source_title || pin.source_id || pin.passage_id}
                    {pin.position_label ? `（${pin.position_label}）` : ""}
                  </p>
                  <p className="mt-0.5 line-clamp-2 text-[11px] text-slate-500">
                    {pin.text}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleUnpin(pin.passage_id)}
                  disabled={pinBusy !== null}
                  aria-label="段落の固定を解除"
                  data-testid="pinned-passage-unpin"
                  className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50"
                >
                  <PinOff className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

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
                  <div className="flex shrink-0 items-center gap-1">
                    {candidate.passage_id && registeredKeys.has(key) && (
                      <button
                        type="button"
                        onClick={() => void handlePin(candidate.passage_id!)}
                        disabled={pinBusy !== null}
                        aria-label="この段落を固定"
                        data-testid="provider-search-pin"
                        data-passage-id={candidate.passage_id}
                        className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                      >
                        <Pin className="h-3 w-3" />
                        固定
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void handleRegister(candidate)}
                      disabled={registeringKey !== null}
                      data-testid="provider-search-add"
                      className="inline-flex cursor-pointer items-center gap-1 rounded bg-slate-900 px-2 py-1 text-[11px] text-white hover:bg-slate-700 disabled:opacity-50"
                    >
                      <Plus className="h-3 w-3" />
                      追加
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        <div className="mt-3 border-t border-slate-100 pt-2">
          <button
            type="button"
            onClick={() => setWebOpen((v) => !v)}
            aria-expanded={webOpen}
            data-testid="web-form-toggle"
            className="cursor-pointer text-xs font-medium text-blue-700 hover:underline"
          >
            WebページをURLで追加（全文取得）
          </button>
          {webOpen && (
            <form onSubmit={handleWebAdd} className="mt-2 space-y-2">
              <p className="text-[10px] text-slate-500">
                URLを登録し、Tavilyで本文を取得します。外部サービスへURLが送信されます。
              </p>
              <input
                type="url"
                value={webUrl}
                onChange={(e) => setWebUrl(e.target.value)}
                placeholder="https://example.com/..."
                aria-label="WebページのURL"
                data-testid="web-url"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <input
                type="text"
                value={webTitle}
                onChange={(e) => setWebTitle(e.target.value)}
                placeholder="題名（任意）"
                aria-label="Webページ資料の題名"
                data-testid="web-title"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2">
                <RegisterPolicySelect
                  value={webPolicy}
                  onChange={setWebPolicy}
                  ariaLabel="Webページ資料の文脈ポリシー"
                  testId="web-policy"
                />
                <button
                  type="submit"
                  disabled={webSaving || !webUrl.trim()}
                  data-testid="web-submit"
                  className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {webSaving ? "追加中…" : "追加して全文取得"}
                </button>
              </div>
            </form>
          )}
        </div>

        <div className="mt-2 border-t border-slate-100 pt-2">
          <button
            type="button"
            onClick={() => setManualOpen((v) => !v)}
            data-testid="manual-form-toggle"
            className="cursor-pointer text-xs font-medium text-blue-700 hover:underline"
          >
            参照URLのみ追加（本文取得なし）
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
                <RegisterPolicySelect
                  value={manualPolicy}
                  onChange={setManualPolicy}
                  ariaLabel="手入力資料の文脈ポリシー"
                />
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

        <div className="mt-2 border-t border-slate-100 pt-2">
          <button
            type="button"
            onClick={() => setPastedOpen((v) => !v)}
            aria-expanded={pastedOpen}
            data-testid="pasted-form-toggle"
            className="cursor-pointer text-xs font-medium text-blue-700 hover:underline"
          >
            テキストを貼り付けて追加
          </button>
          {pastedOpen && (
            <form onSubmit={handlePastedAdd} className="mt-2 space-y-2">
              <input
                type="text"
                value={pastedTitle}
                onChange={(e) => setPastedTitle(e.target.value)}
                placeholder="題名（任意）"
                aria-label="貼り付け資料の題名"
                data-testid="pasted-text-title"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <textarea
                value={pastedText}
                onChange={(e) => setPastedText(e.target.value)}
                rows={6}
                placeholder="資料の本文を貼り付けてください"
                aria-label="貼り付け資料の本文"
                data-testid="pasted-text-body"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <RegisterPolicySelect
                    value={pastedPolicy}
                    onChange={setPastedPolicy}
                    ariaLabel="貼り付け資料の文脈ポリシー"
                    testId="pasted-text-policy"
                  />
                  <span
                    data-testid="pasted-text-size"
                    className={`text-[10px] ${
                      pastedByteLength > NOTEBOOK_PASTED_TEXT_MAX_BYTES
                        ? "text-rose-600"
                        : "text-slate-400"
                    }`}
                  >
                    {pastedByteLength} / {NOTEBOOK_PASTED_TEXT_MAX_BYTES} バイト
                  </span>
                </div>
                <button
                  type="submit"
                  disabled={pastedSaving}
                  data-testid="pasted-text-submit"
                  className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {pastedSaving ? "追加中…" : "追加"}
                </button>
              </div>
            </form>
          )}
        </div>

        <div className="mt-2 border-t border-slate-100 pt-2">
          <button
            type="button"
            onClick={() => setUploadOpen((v) => !v)}
            aria-expanded={uploadOpen}
            data-testid="upload-form-toggle"
            className="cursor-pointer text-xs font-medium text-blue-700 hover:underline"
          >
            ファイルをアップロードして追加
          </button>
          {uploadOpen && (
            <form onSubmit={handleUploadAdd} className="mt-2 space-y-2">
              <p className="text-[10px] text-slate-500">
                TXT / Markdown（最大 {Math.floor(DOCUMENT_UPLOAD_TEXT_MAX_BYTES / (1024 * 1024))}MB）、PDF / DOCX（最大 {Math.floor(DOCUMENT_UPLOAD_MAX_BYTES / (1024 * 1024))}MB）。スキャン PDF の
                OCR は未対応です。
              </p>
              <input
                type="file"
                accept={DOCUMENT_UPLOAD_ACCEPT}
                onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                aria-label="アップロードするファイル"
                data-testid="upload-file-input"
                className="block w-full text-xs text-slate-700 file:mr-2 file:cursor-pointer file:rounded file:border-0 file:bg-slate-100 file:px-2 file:py-1 file:text-xs"
              />
              <input
                type="text"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
                placeholder="題名（任意）"
                aria-label="アップロード資料の題名"
                data-testid="upload-title"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2">
                <RegisterPolicySelect
                  value={uploadPolicy}
                  onChange={setUploadPolicy}
                  ariaLabel="アップロード資料の文脈ポリシー"
                  testId="upload-policy"
                />
                <button
                  type="submit"
                  disabled={uploadSaving || !uploadFile}
                  data-testid="upload-submit"
                  className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {uploadSaving ? "アップロード中…" : "追加"}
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
              const pins = pinnedBySource.get(source.source_id) ?? [];
              const job = fetchJobs[source.source_id];
              const rowBusy = busySourceId === item.notebook_source_id;
              const isExpanded =
                expandedSourceId === item.notebook_source_id;
              const contentEntry = sourceContents[item.notebook_source_id];
              const contentMatches =
                contentEntry?.key === sourceContentKey(item);
              const visibleLimit =
                visiblePassages[item.notebook_source_id] ??
                SOURCE_PASSAGE_PAGE_SIZE;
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
                        onClick={() => toggleSourceContent(item)}
                        aria-expanded={isExpanded}
                        aria-controls={`source-content-${item.notebook_source_id}`}
                        data-testid="source-view-toggle"
                        className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                      >
                        <BookOpen className="h-3 w-3" />
                        {isExpanded ? "閉じる" : "閲覧"}
                        <ChevronDown
                          className={`h-3 w-3 transition-transform ${
                            isExpanded ? "rotate-180" : ""
                          }`}
                        />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleRemove(item)}
                        disabled={rowBusy}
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
                        disabled={rowBusy}
                        aria-label="資料の文脈ポリシー"
                        data-testid="source-policy"
                        className="cursor-pointer rounded border border-slate-300 bg-white px-1 py-0.5 text-[11px] disabled:opacity-50"
                      >
                        {POLICY_OPTIONS.map((option) => (
                          <option
                            key={option.value}
                            value={option.value}
                            disabled={
                              option.value === "pinned" &&
                              !canUsePinned &&
                              item.context_policy !== "pinned"
                            }
                          >
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    {sourceCanFetch(
                      source.provider_kind,
                      item.capabilities,
                    ) && (
                      <button
                        type="button"
                        onClick={() => void handleFetch(item)}
                        disabled={Boolean(busySourceId) || Boolean(job?.inProgress)}
                        data-testid="source-fetch"
                        className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                      >
                        <RefreshCw className="h-3 w-3" />
                        全文を取得
                      </button>
                    )}
                    {job && (
                      <span className="inline-flex items-center gap-1">
                        <span
                          data-testid="source-fetch-state"
                          data-state={job.state}
                          className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${fetchJobBadgeClass(
                            job.state,
                          )}`}
                        >
                          {fetchJobLabel(job.state)}
                          {job.inProgress ? "…" : ""}
                        </span>
                        <button
                          type="button"
                          onClick={() => void handleFetchRefresh(item)}
                          disabled={fetchRefreshing !== null || Boolean(busySourceId)}
                          aria-label="取得状況を更新"
                          data-testid="source-fetch-refresh"
                          className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-slate-100 disabled:opacity-50"
                        >
                          <RefreshCw className="h-3 w-3" />
                        </button>
                      </span>
                    )}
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
                  {isExpanded && (
                    <div
                      id={`source-content-${item.notebook_source_id}`}
                      data-testid="source-content"
                      className="space-y-2 rounded border border-slate-200 bg-slate-50 p-2"
                    >
                      {contentEntry?.loading && (
                        <p className="text-[11px] text-slate-500">
                          本文を読み込み中…
                        </p>
                      )}
                      {!contentEntry?.loading &&
                        contentMatches &&
                        contentEntry?.error && (
                          <div className="space-y-1">
                            <p className="rounded border border-rose-200 bg-rose-50 p-2 text-[11px] text-rose-700">
                              {contentEntry.error}
                            </p>
                            <button
                              type="button"
                              onClick={() => void loadSourceContent(item)}
                              data-testid="source-content-retry"
                              className="cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                            >
                              再読み込み
                            </button>
                          </div>
                        )}
                      {!contentEntry?.loading &&
                        contentMatches &&
                        contentEntry?.data &&
                        contentEntry.data.passages.length > 0 && (
                          <div className="space-y-2">
                            {contentEntry.data.passages
                              .slice(0, visibleLimit)
                              .map((passage) => {
                                const pinned = pinnedIds.has(
                                  passage.passage_id,
                                );
                                const pinDisabled =
                                  pinBusy !== null ||
                                  (!pinned && archived);
                                return (
                                  <article
                                    key={passage.passage_id}
                                    data-testid="source-passage"
                                    data-passage-id={passage.passage_id}
                                    className="rounded border border-slate-200 bg-white p-2"
                                  >
                                    <div className="mb-1 flex items-center justify-between gap-2">
                                      <span className="text-[10px] font-semibold text-slate-500">
                                        {passage.position_label ??
                                          `passage ${passage.ordinal + 1}`}
                                      </span>
                                      <button
                                        type="button"
                                        onClick={() =>
                                          pinned
                                            ? void handleUnpin(
                                                passage.passage_id,
                                              )
                                            : void handlePin(
                                                passage.passage_id,
                                              )
                                        }
                                        disabled={pinDisabled}
                                        title={
                                          !pinned && archived
                                            ? "アーカイブ中は段落を固定できません"
                                            : undefined
                                        }
                                        aria-label={
                                          pinned
                                            ? "段落の固定を解除"
                                            : "この段落を固定"
                                        }
                                        data-testid="source-passage-pin"
                                        data-pinned={pinned ? "true" : "false"}
                                        className={`inline-flex cursor-pointer items-center gap-1 rounded border px-2 py-0.5 text-[11px] disabled:cursor-not-allowed disabled:opacity-50 ${
                                          pinned
                                            ? "border-slate-800 bg-slate-800 text-white hover:bg-slate-700"
                                            : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                                        }`}
                                      >
                                        {pinned ? (
                                          <PinOff className="h-3 w-3" />
                                        ) : (
                                          <Pin className="h-3 w-3" />
                                        )}
                                        {pinned ? "固定解除" : "固定"}
                                      </button>
                                    </div>
                                    <p className="whitespace-pre-wrap break-words text-[11px] leading-relaxed text-slate-700">
                                      {passage.text}
                                    </p>
                                  </article>
                                );
                              })}
                            {visibleLimit <
                              contentEntry.data.passages.length && (
                              <button
                                type="button"
                                onClick={() =>
                                  setVisiblePassages((prev) => ({
                                    ...prev,
                                    [item.notebook_source_id]:
                                      visibleLimit + SOURCE_PASSAGE_PAGE_SIZE,
                                  }))
                                }
                                data-testid="source-content-more"
                                className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                              >
                                さらに表示（残り{" "}
                                {contentEntry.data.passages.length -
                                  visibleLimit}
                                段落）
                              </button>
                            )}
                          </div>
                        )}
                      {!contentEntry?.loading &&
                        contentMatches &&
                        contentEntry?.data &&
                        contentEntry.data.passages.length === 0 &&
                        contentEntry.data.body && (
                          <p className="whitespace-pre-wrap break-words rounded border border-slate-200 bg-white p-2 text-[11px] leading-relaxed text-slate-700">
                            {contentEntry.data.body}
                          </p>
                        )}
                      {!contentEntry?.loading &&
                        contentMatches &&
                        contentEntry?.data &&
                        contentEntry.data.passages.length === 0 &&
                        !contentEntry.data.body && (
                          <p className="rounded border border-dashed border-slate-200 bg-white p-2 text-[11px] text-slate-500">
                            閲覧できる本文はありません。
                            {source.normalized_url
                              ? "原典のURLから確認してください。"
                              : ""}
                          </p>
                        )}
                    </div>
                  )}
                  {pins.length > 0 && (
                    <ul className="space-y-1 rounded border border-slate-100 bg-slate-50 p-2">
                      {pins.map((pin) => (
                        <li
                          key={pin.passage_id}
                          data-testid="source-pinned-passage"
                          className="flex items-start gap-2 text-[11px] text-slate-600"
                        >
                          <Pin className="mt-0.5 h-3 w-3 shrink-0 text-slate-400" />
                          <span className="min-w-0 flex-1 line-clamp-2">
                            {pin.position_label ? `（${pin.position_label}）` : ""}
                            {pin.text}
                          </span>
                          <button
                            type="button"
                            onClick={() => void handleUnpin(pin.passage_id)}
                            disabled={pinBusy !== null}
                            aria-label="段落の固定を解除"
                            data-testid="source-pinned-passage-unpin"
                            className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50"
                          >
                            <PinOff className="h-3 w-3" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
