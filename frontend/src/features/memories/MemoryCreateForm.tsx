import { useState } from "react";
import { ApiError, createMemory } from "../../api/client";
import type {
  MemoryCreatePayload,
  MemoryDetail,
  Person,
  ReviewPolicy,
  Stability,
} from "../../api/types";
import { defaultFutureYmd } from "../../utils/date";
import { getApiErrorMessage } from "../../utils/error";
import { splitList } from "../../utils/list";
import { applyReviewPolicy } from "../../utils/reviewPolicy";

const STABILITIES: Stability[] = ["stable", "tentative", "explicitly_settled"];
const DEFAULT_KINDS = [
  "preference",
  "decision_policy",
  "fact",
  "commitment",
  "pattern",
  "episode",
];

export interface MemoryCreateFormProps {
  sourceMemory?: MemoryDetail | null;
  peopleOptions?: Person[];
  kinds?: string[];
  topicsOptions?: string[];
  onCreated: (memory: MemoryDetail) => void;
  onCancel: () => void;
  notify: (msg: string, kind?: "info" | "error") => void;
  onOpenExisting?: (memoryId: string) => void;
}

export default function MemoryCreateForm({
  sourceMemory = null,
  peopleOptions = [],
  kinds = DEFAULT_KINDS,
  topicsOptions = [],
  onCreated,
  onCancel,
  notify,
  onOpenExisting,
}: MemoryCreateFormProps) {
  const isSuccessor = Boolean(sourceMemory);
  const [scope, setScope] = useState<"user" | "person">(
    sourceMemory?.scope === "person" ? "person" : "user",
  );
  const [kind, setKind] = useState(sourceMemory?.kind || kinds[0] || "fact");
  const [selectedPersonIds, setSelectedPersonIds] = useState<string[]>(
    (sourceMemory?.people || []).map((p) => p.person_id),
  );
  const [content, setContent] = useState("");
  const [topicsText, setTopicsText] = useState(
    (sourceMemory?.topics || []).join(", "),
  );
  const [tagsText, setTagsText] = useState(
    (sourceMemory?.tags || []).join(", "),
  );
  const [evidencePath, setEvidencePath] = useState("");
  const [evidenceQuote, setEvidenceQuote] = useState("");
  const [observedAt, setObservedAt] = useState("");
  const [stability, setStability] = useState<Stability>(
    sourceMemory?.stability || "tentative",
  );
  const [memoryKey, setMemoryKey] = useState("");
  const [reviewPolicy, setReviewPolicy] = useState<ReviewPolicy>("scheduled");
  const [validFrom, setValidFrom] = useState("");
  const [validUntil, setValidUntil] = useState("");
  const [reviewDueAt, setReviewDueAt] = useState(defaultFutureYmd());
  const [busy, setBusy] = useState(false);

  function togglePerson(personId: string) {
    setSelectedPersonIds((prev) =>
      prev.includes(personId)
        ? prev.filter((id) => id !== personId)
        : [...prev, personId],
    );
  }

  function changeReviewPolicy(value: ReviewPolicy) {
    setReviewPolicy(value);
    const next = applyReviewPolicy(value, {
      validUntil,
      reviewDueAt,
      stability,
    });
    setValidUntil(next.validUntil);
    setReviewDueAt(next.reviewDueAt);
    setStability(next.stability);
  }

  function changeObservedAt(value: string) {
    const previous = observedAt;
    setObservedAt(value);
    setValidFrom((current) =>
      current === "" || current === previous ? value : current,
    );
  }

  async function save() {
    if (scope === "person" && selectedPersonIds.length === 0) {
      notify("人物メモリには最低1人の関連人物が必要です", "error");
      return;
    }
    if (!content.trim() || !evidenceQuote.trim() || !observedAt) {
      notify("本文・根拠メモ・観測日は必須です", "error");
      return;
    }
    const effectiveValidFrom = validFrom || observedAt || null;
    if (
      reviewPolicy !== "permanent" &&
      reviewDueAt &&
      effectiveValidFrom &&
      reviewDueAt < effectiveValidFrom
    ) {
      notify("定期確認予定日は有効開始日以降を指定してください", "error");
      return;
    }
    setBusy(true);
    const reviewDuePayload =
      reviewPolicy === "permanent" ? null : reviewDueAt || null;
    const payload: MemoryCreatePayload = {
      content: content.trim(),
      scope,
      kind,
      person_ids: selectedPersonIds,
      topics: splitList(topicsText, /[,\n]/),
      tags: splitList(tagsText, /[,\n]/),
      evidence: {
        path: evidencePath.trim() || undefined,
        quote: evidenceQuote.trim(),
        observed_at: observedAt,
      },
      stability,
      memory_key: memoryKey.trim() || null,
      valid_from: effectiveValidFrom,
      valid_until: reviewPolicy === "permanent" ? null : validUntil || null,
      review_due_at: reviewDuePayload,
      review_policy: reviewPolicy,
      supersedes_memory_id: sourceMemory?.memory_id ?? null,
    };

    try {
      const created = await createMemory(payload);
      onCreated(created);
      notify(
        isSuccessor ? "後継記憶を作成しました" : "メモリを作成しました",
        "info",
      );
    } catch (e) {
      const msg = getApiErrorMessage(e, "メモリの作成に失敗しました");
      notify(msg, "error");
      if (e instanceof ApiError && e.status === 409 && onOpenExisting) {
        const detail = e.body?.detail;
        const targetId =
          detail?.existing_memory_id ||
          detail?.successor_memory_id ||
          detail?.source_memory_id;
        if (targetId) onOpenExisting(targetId);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <h2 className="text-base font-semibold">
        {isSuccessor ? "後継記憶を作成" : "新規メモリ"}
      </h2>
      {isSuccessor && sourceMemory && (
        <div className="rounded border border-purple-200 bg-purple-50 p-3 text-xs text-purple-900">
          <div className="font-semibold">置換元の記憶</div>
          <div className="mt-1 whitespace-pre-wrap text-slate-800">
            {sourceMemory.content}
          </div>
          {(sourceMemory.evidence || []).length > 0 && (
            <ul className="mt-2 space-y-1 text-slate-700">
              {sourceMemory.evidence.map((ev, i) => (
                <li key={i}>
                  {ev.path}
                  {ev.quote ? ` — 「${ev.quote}」` : ""}
                </li>
              ))}
            </ul>
          )}
          <div className="mt-2">
            本文・根拠は空から入力してください。同じ事実の再確認なら「再有効化・再承認」を使えます。
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div>
          <label className="block text-xs text-slate-500">スコープ</label>
          <select
            className="w-full cursor-pointer rounded border border-slate-300 p-2 text-sm"
            value={scope}
            onChange={(e) => setScope(e.target.value as "user" | "person")}
          >
            <option value="user">利用者全体</option>
            <option value="person">人物</option>
          </select>
        </div>
        <div>
          <label className="block text-xs text-slate-500">種別</label>
          <select
            className="w-full cursor-pointer rounded border border-slate-300 p-2 text-sm"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            {kinds.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </div>
      </div>

      {(scope === "person" || peopleOptions.length > 0) && (
        <div>
          <label className="block text-xs text-slate-500 mb-1">
            関連人物 {scope === "person" && "(必須: 1人以上)"}
          </label>
          {peopleOptions.length === 0 ? (
            <p className="text-xs text-slate-400">関連付け可能な人物がいません。</p>
          ) : (
            <div className="flex max-h-32 flex-wrap gap-2 overflow-y-auto rounded border border-slate-200 bg-slate-50 p-2">
              {peopleOptions.map((p) => {
                const checked = selectedPersonIds.includes(p.person_id);
                return (
                  <label
                    key={p.person_id}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded border px-2 py-1 text-xs ${
                      checked
                        ? "border-indigo-300 bg-indigo-100 font-medium text-indigo-900"
                        : "border-slate-200 bg-white text-slate-700"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => togglePerson(p.person_id)}
                      className="cursor-pointer"
                    />
                    <span>{p.display_name}</span>
                  </label>
                );
              })}
            </div>
          )}
          {scope === "person" && (
            <p className="mt-1 text-[11px] text-slate-500">
              この記憶は人物文脈でのみ使われ、全体検索・全体文脈には出ません。
            </p>
          )}
        </div>
      )}

      <div>
        <label className="block text-xs text-slate-500">本文</label>
        <textarea
          className="w-full rounded border border-slate-300 p-2 text-sm"
          rows={4}
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label className="block text-xs text-slate-500">
            根拠のパス（任意。空なら手動根拠）
          </label>
          <input
            className="w-full rounded border border-slate-300 p-2 text-sm"
            value={evidencePath}
            onChange={(e) => setEvidencePath(e.target.value)}
            placeholder="summary/day/2026-11-02"
          />
        </div>
        <div className="sm:col-span-2">
          <label className="block text-xs text-slate-500">根拠メモ（必須）</label>
          <textarea
            className="w-full rounded border border-slate-300 p-2 text-sm"
            rows={2}
            value={evidenceQuote}
            onChange={(e) => setEvidenceQuote(e.target.value)}
          />
        </div>
        <div>
          <label className="block text-xs text-slate-500">観測日（必須）</label>
          <input
            type="date"
            className="w-full rounded border border-slate-300 p-2 text-sm"
            value={observedAt}
            onChange={(e) => changeObservedAt(e.target.value)}
          />
        </div>
        <div>
          <label className="block text-xs text-slate-500">有効開始日（任意）</label>
          <input
            type="date"
            className="w-full rounded border border-slate-300 p-2 text-sm"
            value={validFrom}
            onChange={(e) => setValidFrom(e.target.value)}
          />
        </div>
      </div>

      <details className="rounded border border-slate-200 p-3">
        <summary className="cursor-pointer text-sm font-medium text-slate-700">
          詳細設定
        </summary>
        <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div>
            <label className="block text-xs text-slate-500">memory_key</label>
            <input
              className="w-full rounded border border-slate-300 p-2 text-sm"
              value={memoryKey}
              onChange={(e) => setMemoryKey(e.target.value)}
              placeholder={
                isSuccessor && sourceMemory?.memory_key
                  ? `旧: ${sourceMemory.memory_key}`
                  : "例: ohtaki-haruko-husband-death"
              }
            />
          </div>
          <div>
            <label className="block text-xs text-slate-500">stability</label>
            <select
              className="w-full cursor-pointer rounded border border-slate-300 p-2 text-sm"
              value={stability}
              onChange={(e) => setStability(e.target.value as Stability)}
            >
              {STABILITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs text-slate-500">Topics (カンマ区切り)</label>
            <input
              className="w-full rounded border border-slate-300 p-2 text-sm"
              value={topicsText}
              onChange={(e) => setTopicsText(e.target.value)}
              list="memory-create-topics"
            />
            <datalist id="memory-create-topics">
              {topicsOptions.map((t) => (
                <option key={t} value={t} />
              ))}
            </datalist>
          </div>
          <div>
            <label className="block text-xs text-slate-500">Tags (カンマ区切り)</label>
            <input
              className="w-full rounded border border-slate-300 p-2 text-sm"
              value={tagsText}
              onChange={(e) => setTagsText(e.target.value)}
            />
          </div>
          <div>
            <label className="block text-xs text-slate-500">定期確認の扱い</label>
            <select
              className="w-full cursor-pointer rounded border border-slate-300 p-2 text-sm"
              value={reviewPolicy}
              onChange={(e) =>
                changeReviewPolicy(e.target.value as ReviewPolicy)
              }
            >
              <option value="scheduled">定期確認する</option>
              <option value="permanent">恒久（期限なし）</option>
            </select>
          </div>
          <div>
            <label className="block text-xs text-slate-500">絶対有効期限（任意）</label>
            <input
              type="date"
              className="w-full rounded border border-slate-300 p-2 text-sm disabled:bg-slate-100"
              value={validUntil}
              onChange={(e) => setValidUntil(e.target.value)}
              disabled={reviewPolicy === "permanent"}
            />
          </div>
          <div>
            <label className="block text-xs text-slate-500">定期確認予定日</label>
            <input
              type="date"
              className="w-full rounded border border-slate-300 p-2 text-sm disabled:bg-slate-100"
              value={reviewDueAt}
              onChange={(e) => setReviewDueAt(e.target.value)}
              disabled={reviewPolicy === "permanent"}
            />
          </div>
        </div>
      </details>

      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          disabled={busy}
          className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm disabled:cursor-not-allowed disabled:opacity-50"
        >
          キャンセル
        </button>
        <button
          type="button"
          onClick={save}
          disabled={
            busy ||
            !content.trim() ||
            !evidenceQuote.trim() ||
            !observedAt ||
            (scope === "person" && selectedPersonIds.length === 0)
          }
          className={`cursor-pointer rounded px-3 py-1 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50 ${
            isSuccessor
              ? "bg-purple-600 hover:bg-purple-700"
              : "bg-blue-600 hover:bg-blue-700"
          }`}
        >
          {busy
            ? "保存中…"
            : isSuccessor
              ? "後継記憶を作成"
              : "保存する"}
        </button>
      </div>
    </div>
  );
}
