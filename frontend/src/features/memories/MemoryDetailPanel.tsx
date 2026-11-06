import { useCallback, useEffect, useRef, useState } from "react";
import { defaultFutureYmd } from "../../utils/date";
import { getApiErrorMessage } from "../../utils/error";
import { getMemory, reviewMemory, resolveMemory, deleteMemory, reassessMemory, renewMemory } from "../../api/client";
import type { MemoryDetail } from "../../api/types";
import type { Memory } from "../../api/types";
import MemoryEditForm from "./MemoryEditForm";

import type { Person } from "../../api/types";

export interface MemoryDetailPanelProps {
  memoryId: string;
  status: string;
  peopleOptions?: Person[];
  onChanged: (memory: MemoryDetail | null) => void;
  onCreateSuccessor?: (memory: MemoryDetail) => void;
  notify: (msg: string, kind?: "info" | "error") => void;
}

export default function MemoryDetailPanel({
  memoryId,
  status,
  peopleOptions = [],
  onChanged,
  onCreateSuccessor,
  notify,
}: MemoryDetailPanelProps) {
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [targetDetails, setTargetDetails] = useState<Record<string, Memory>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [integratedContent, setIntegratedContent] = useState("");
  const [switchDate, setSwitchDate] = useState("");
  const [renewReviewDueAt, setRenewReviewDueAt] = useState("");
  const [renewValidUntil, setRenewValidUntil] = useState("");
  const [renewContent, setRenewContent] = useState("");
  const [renewReason, setRenewReason] = useState("");
  const [renewEvidencePath, setRenewEvidencePath] = useState("");
  const [renewEvidenceQuote, setRenewEvidenceQuote] = useState("");
  const [renewEvidenceObservedAt, setRenewEvidenceObservedAt] = useState("");
  const fetchIdRef = useRef(0);
  const fetchedOnceRef = useRef(false);

  const matching = detail?.memory_id === memoryId;

  useEffect(() => {
    const currentFetchId = ++fetchIdRef.current;
    setLoading(true);
    setError(null);
    setEditing(false);
    setTargetDetails({});
    getMemory(memoryId)
      .then((d) => {
        if (currentFetchId !== fetchIdRef.current) return;
        setDetail(d);
        fetchedOnceRef.current = true;

        if (d.dedup_assessment?.integrated_content) {
          setIntegratedContent(d.dedup_assessment.integrated_content);
        } else {
          setIntegratedContent("");
        }
        setSwitchDate(d.valid_from || "");
        setRenewContent(d.content || "");
        // Set a default future date (+180 days) for renewReviewDueAt (JST basis
        // to match backend date comparison).
        setRenewReviewDueAt(defaultFutureYmd());
        setRenewValidUntil(d.valid_until || "");
        setRenewReason("");
        setRenewEvidencePath("");
        setRenewEvidenceQuote("");
        setRenewEvidenceObservedAt("");

        const targetIds = new Set<string>();
        (d.dedup_suggestions || []).forEach((s) => {
          if (s.target_memory_id) targetIds.add(s.target_memory_id);
        });
        if (d.dedup_assessment?.target_memory_id) {
          targetIds.add(d.dedup_assessment.target_memory_id);
        }

        Array.from(targetIds).forEach((tid) => {
          getMemory(tid)
            .then((td) => {
              if (currentFetchId !== fetchIdRef.current) return;
              setTargetDetails((prev) => ({ ...prev, [tid]: td }));
            })
            .catch((e) => {
              console.error(`Failed to fetch target memory ${tid}:`, e);
            });
        });
      })
      .catch((e) => {
        if (currentFetchId !== fetchIdRef.current) return;
        const msg = getApiErrorMessage(e, "詳細取得に失敗しました");
        setError(msg);
        setDetail(null);
        fetchedOnceRef.current = false;
      })
      .finally(() => {
        if (currentFetchId === fetchIdRef.current) setLoading(false);
      });
  }, [memoryId]);

  const handleUpdated = useCallback(
    (m: Memory) => {
      setDetail((prev) => (prev ? { ...prev, ...m } : prev));
      setEditing(false);
      onChanged({ ...(detail || (m as MemoryDetail)), ...m } as MemoryDetail);
    },
    [detail, onChanged],
  );

  async function handleDelete() {
    if (detail?.memory_id !== memoryId) return;
    if (!window.confirm(`記憶 ${memoryId} を完全に削除しますか？この操作は取り消せません。`)) return;
    setIsSubmitting(true);
    try {
      await deleteMemory(memoryId);
      notify(`${memoryId} を削除しました`);
      onChanged(null);
      setDetail(null);
    } catch (e) {
      const msg = getApiErrorMessage(e, "削除に失敗しました");
      notify(msg, "error");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function act(action: "approve" | "reject") {
    if (detail?.memory_id !== memoryId) return;
    setIsSubmitting(true);
    try {
      await reviewMemory(memoryId, action);
      const updated = await getMemory(memoryId);
      setDetail(updated);
      notify(`${memoryId} を${action === "approve" ? "承認" : "却下"}しました`);
      onChanged(updated);
    } catch (e) {
      const msg = getApiErrorMessage(e, "操作に失敗しました");
      notify(msg, "error");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleRenew() {
    if (detail?.memory_id !== memoryId) return;
    const hasEvidence =
      renewEvidencePath.trim() !== "" ||
      renewEvidenceQuote.trim() !== "" ||
      renewEvidenceObservedAt !== "";
    if (
      hasEvidence &&
      (!renewEvidenceQuote.trim() || !renewEvidenceObservedAt)
    ) {
      notify("根拠を更新する場合は、根拠メモと観測日の両方を入力してください", "error");
      return;
    }
    setIsSubmitting(true);
    try {
      const updated = await renewMemory(memoryId, {
        content: renewContent,
        review_due_at: renewReviewDueAt,
        valid_until: renewValidUntil || null,
        reason: renewReason || null,
        evidence:
          renewEvidenceQuote.trim() && renewEvidenceObservedAt
            ? {
                path: renewEvidencePath.trim() || undefined,
                quote: renewEvidenceQuote.trim(),
                observed_at: renewEvidenceObservedAt,
              }
            : null,
      });
      setDetail(updated);
      notify(`${memoryId} を再有効化・承認しました`);
      onChanged(updated);
    } catch (e) {
      const msg = getApiErrorMessage(e, "再有効化に失敗しました");
      notify(msg, "error");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleReassess() {
    if (detail?.memory_id !== memoryId) return;
    setIsSubmitting(true);
    try {
      const updated = await reassessMemory(memoryId);
      setDetail(updated);
      notify(`${memoryId} の再判定が完了しました`);
      onChanged(updated);
    } catch (e) {
      const msg = getApiErrorMessage(e, "再判定に失敗しました");
      notify(msg, "error");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleResolve(action: "keep_both" | "replace_existing", targetMemoryId: string) {
    await handleResolveWithParams(action, targetMemoryId);
  }

  async function handleResolveWithParams(
    action: "keep_both" | "replace_existing" | "merge_existing" | "supersede_existing",
    targetMemoryId: string,
    intContent?: string,
    swDate?: string
  ) {
    if (detail?.memory_id !== memoryId) return;
    setIsSubmitting(true);
    try {
      await resolveMemory(memoryId, action, targetMemoryId, intContent, swDate);
      const updated = await getMemory(memoryId);
      setDetail(updated);
      let actionLabel = "";
      if (action === "keep_both") actionLabel = "両方保持";
      else if (action === "replace_existing") actionLabel = "既存を候補で更新";
      else if (action === "merge_existing") actionLabel = "マージ";
      else if (action === "supersede_existing") actionLabel = "後継として保存";

      notify(`${memoryId} を「${actionLabel}」で解決しました`);
      onChanged(updated);
    } catch (e: any) {
      if (e?.status === 409 || e?.body?.detail?.code === "dedup_reassessment_required") {
        notify("対象記憶が変更されたため、再判定待ちに移行しました", "info");
        try {
          const updated = await getMemory(memoryId);
          setDetail(updated);
          onChanged(updated);
        } catch (_) {
          // ignore refetch error
        }
      } else {
        const msg = getApiErrorMessage(e, "操作に失敗しました");
        notify(msg, "error");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  if (!fetchedOnceRef.current && loading) {
    return <p className="p-6 text-sm text-slate-500">読み込み中…</p>;
  }
  if (error) {
    return <p className="p-6 text-sm text-red-600">{error}</p>;
  }
  if (!detail) {
    return null;
  }

  const hasSuggestions = (detail.dedup_suggestions || []).length > 0;

  let provenanceObj = detail.provenance;
  if (typeof provenanceObj === "string") {
    try {
      provenanceObj = JSON.parse(provenanceObj);
    } catch (_) {
      provenanceObj = undefined;
    }
  }
  const consolidation = (provenanceObj && typeof provenanceObj === "object" ? provenanceObj.consolidation : undefined) as
    | { source_candidate_ids?: string[]; target_memory_id?: string }
    | undefined;
  const sourceCandidateIds = Array.isArray(consolidation?.source_candidate_ids) ? consolidation.source_candidate_ids : [];

  const isReassessmentRequired =
    detail.status === "candidate" &&
    (detail.dedup_assessment?.reassessment_required === true ||
      (detail.dedup_assessment &&
        (detail.dedup_assessment.decision === "merge" ||
          detail.dedup_assessment.decision === "supersede") &&
        !detail.dedup_assessment.target_fingerprint) ||
      (!detail.dedup_assessment && hasSuggestions));

  return (
    <div className="flex h-full flex-col overflow-y-auto p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span className="rounded bg-slate-200 px-1">{detail.kind || "?"}</span>
        {detail.scope === "person" && (
          <span className="rounded bg-indigo-100 font-medium text-indigo-800 px-1">人物</span>
        )}
        {sourceCandidateIds.length > 0 && (
          <span className="rounded bg-purple-100 font-medium text-purple-800 px-1.5 py-0.5">
            統合候補 (元候補 {sourceCandidateIds.length}件)
          </span>
        )}
        <span>status: {detail.status}</span>
        {detail.review_policy === "permanent" && (
          <span className="rounded bg-sky-100 px-1 font-medium text-sky-800">
            恒久
          </span>
        )}
        {(detail.warnings || []).map((warning, index) => (
          <span
            key={`${warning}-${index}`}
            className="rounded bg-amber-100 px-1 font-medium text-amber-800"
          >
            {warning}
          </span>
        ))}
        {detail.memory_key && <span>key: {detail.memory_key}</span>}
        {detail.stability && <span>stability: {detail.stability}</span>}
        {typeof detail.extraction_confidence === "number" && (
          <span>conf: {detail.extraction_confidence.toFixed(2)}</span>
        )}
      </div>
      {detail.people && detail.people.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1 text-xs">
          <span className="text-slate-500">関連人物:</span>
          {detail.people.map((p) => (
            <span key={p.person_id} className="rounded bg-indigo-50 border border-indigo-200 text-indigo-800 px-1.5 py-0.5 font-medium">
              {p.display_name || p.person_id}
            </span>
          ))}
        </div>
      )}
      <h2 className="text-sm font-semibold text-slate-700">本文</h2>
      <p className="mt-1 whitespace-pre-wrap text-sm">{detail.content}</p>

      {sourceCandidateIds.length > 0 && (
        <div className="mt-3 rounded border border-purple-200 bg-purple-50 p-3 text-xs text-purple-900">
          <div className="font-semibold text-purple-900 mb-1">
            統合候補の情報 (元候補 {sourceCandidateIds.length}件)
          </div>
          <div className="mt-1">
            <span className="font-medium text-slate-700">統合元候補ID: </span>
            <span className="font-mono text-purple-800">{sourceCandidateIds.join(", ")}</span>
          </div>
          {detail.dedup_assessment?.reason && (
            <div className="mt-1">
              <span className="font-medium text-slate-700">統合理由: </span>
              <span>{detail.dedup_assessment.reason}</span>
            </div>
          )}
        </div>
      )}

      {(detail.evidence || []).length > 0 && (
        <>
          <h2 className="mt-4 text-sm font-semibold text-slate-700">根拠</h2>
          <ul className="mt-1 space-y-1 text-sm">
            {detail.evidence.map((ev, i) => (
              <li key={i} className="rounded border border-slate-200 p-2">
                <div className="text-xs text-slate-500">{ev.path}</div>
                {ev.quote && <div className="mt-1">「{ev.quote}」</div>}
                {ev.observed_at && <div className="mt-1 text-xs text-slate-500">{ev.observed_at}</div>}
              </li>
            ))}
          </ul>
        </>
      )}

      {detail.status === "expired" && (
        <div className="mt-4 rounded border border-rose-300 bg-rose-50 p-3 text-xs text-rose-900">
          <div className="font-semibold text-rose-900 mb-1">
            失効記憶 (Expired Memory) -
            {detail.expiration_reason === "valid_until_expired" && " 有効期限切れ (valid_until)"}
            {detail.expiration_reason === "review_due_at_expired" && " 定期確認期限切れ (review_due_at)"}
            {detail.expiration_reason === "evidence_stale" && " 根拠情報鮮度低下 (180日以上経過)"}
            {(detail.expiration_reason === "unknown" || !detail.expiration_reason) && " 失効 (理由不明)"}
          </div>
          <div className="text-rose-800 text-[11px] mb-3">
            この記憶は失効状態です。本文を確認し、将来の定期確認予定日 (review_due_at) を設定して再承認・再有効化できます。
          </div>

          <div className="space-y-2 bg-white p-3 rounded border border-rose-200 text-slate-800">
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">本文の確認・編集:</label>
              <textarea
                value={renewContent}
                onChange={(e) => setRenewContent(e.target.value)}
                className="w-full rounded border border-slate-300 p-2 text-sm"
                rows={3}
              />
            </div>
            <div className="flex flex-wrap gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">定期確認予定日 (必須・将来日付):</label>
                <input
                  type="date"
                  value={renewReviewDueAt}
                  min={new Date(Date.now() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10)}
                  onChange={(e) => setRenewReviewDueAt(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-sm bg-white"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">絶対有効期限 (任意・将来日付):</label>
                <input
                  type="date"
                  value={renewValidUntil}
                  min={new Date(Date.now() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10)}
                  onChange={(e) => setRenewValidUntil(e.target.value)}
                  className="rounded border border-slate-300 px-2 py-1 text-sm bg-white"
                />
              </div>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 p-2">
              <div className="text-xs font-semibold text-slate-700 mb-1">
                根拠を更新 (任意)
              </div>
              <p className="mb-2 text-[11px] text-slate-500">
                根拠情報の鮮度切れで失効した場合は、新しい根拠を追加すると再確認になります。
              </p>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div>
                  <label className="block text-[11px] text-slate-500 mb-1">根拠のパス</label>
                  <input
                    type="text"
                    value={renewEvidencePath}
                    onChange={(e) => setRenewEvidencePath(e.target.value)}
                    placeholder="summary/day/2026-11-02"
                    className="w-full rounded border border-slate-300 px-2 py-1 text-sm bg-white"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-slate-500 mb-1">観測日</label>
                  <input
                    type="date"
                    value={renewEvidenceObservedAt}
                    onChange={(e) => setRenewEvidenceObservedAt(e.target.value)}
                    className="w-full rounded border border-slate-300 px-2 py-1 text-sm bg-white"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-[11px] text-slate-500 mb-1">根拠メモ</label>
                  <textarea
                    value={renewEvidenceQuote}
                    onChange={(e) => setRenewEvidenceQuote(e.target.value)}
                    rows={2}
                    className="w-full rounded border border-slate-300 px-2 py-1 text-sm bg-white"
                  />
                </div>
              </div>
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">再承認理由 (任意):</label>
              <input
                type="text"
                value={renewReason}
                onChange={(e) => setRenewReason(e.target.value)}
                placeholder="例: 情報の再確認完了"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm bg-white"
              />
            </div>

            <button
              type="button"
              onClick={handleRenew}
              disabled={
                isSubmitting ||
                !matching ||
                !renewReviewDueAt ||
                renewReviewDueAt <= new Date(Date.now() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10) ||
                (renewValidUntil !== "" && renewValidUntil <= new Date(Date.now() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10))
              }
              className="mt-2 cursor-pointer rounded bg-emerald-700 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50 font-medium"
            >
              {isSubmitting ? "処理中…" : "再有効化・再承認"}
            </button>
            <p className="mt-2 text-[11px] text-slate-600">
              同じ事実の再確認なら「再有効化・再承認」、事実が変わったなら「後継記憶を作成」を使います。
            </p>
            <button
              type="button"
              onClick={() => onCreateSuccessor?.(detail)}
              disabled={isSubmitting || !matching || !onCreateSuccessor}
              className="mt-2 ml-2 cursor-pointer rounded bg-purple-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50 font-medium"
            >
              後継記憶を作成
            </button>
          </div>
        </div>
      )}

      {detail.status === "candidate" && isReassessmentRequired && (
        <div className="mt-4 rounded border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900">
          <div className="flex items-center justify-between">
            <div className="font-semibold text-amber-900">再判定待ち (Re-assessment Required)</div>
            <button
              type="button"
              onClick={handleReassess}
              disabled={isSubmitting || !matching}
              className="cursor-pointer rounded bg-amber-700 px-2 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSubmitting ? "処理中…" : "再判定実行"}
            </button>
          </div>
          <div className="mt-1 text-amber-800">
            対象の既存記憶が更新されたか、判定時点の指紋(fingerprint)情報が存在しません。手動で再判定を実行するか、定期保守で自動更新されます。対象メモリを書き換える操作（マージ・置換・既存更新）は無効化されています。
          </div>
          {detail.dedup_assessment?.reassessment_reason && (
            <div className="mt-1 text-[11px] text-amber-700">
              詳細: {detail.dedup_assessment.reassessment_reason}
            </div>
          )}
        </div>
      )}

      {detail.status === "candidate" && !isReassessmentRequired && (detail.review_state === "merge_proposed" || detail.review_state === "supersede_proposed" || detail.review_state === "assessment_failed") && (
        <div className="mt-2 flex justify-end">
          <button
            type="button"
            onClick={handleReassess}
            disabled={isSubmitting || !matching}
            className="cursor-pointer rounded bg-indigo-600 px-2.5 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isSubmitting ? "処理中…" : "再判定実行"}
          </button>
        </div>
      )}

      {detail.status === "candidate" && detail.dedup_assessment && (
        <>
          <h2 className="mt-4 text-sm font-semibold text-slate-700">LLM重複・置換判定</h2>
          <div className="mt-1 space-y-2">
            {detail.dedup_assessment.decision === "merge" && (
              <div className="rounded border border-blue-200 bg-blue-50 p-3">
                <div className="font-semibold text-blue-900">
                  マージ提案 (Merge)
                  {typeof detail.dedup_assessment.similarity_score === "number" && ` (類似度: ${detail.dedup_assessment.similarity_score})`}
                </div>
                {detail.dedup_assessment.reason && (
                  <div className="text-xs text-blue-800 mt-1">理由: {detail.dedup_assessment.reason}</div>
                )}

                {detail.dedup_assessment.target_memory_id && targetDetails[detail.dedup_assessment.target_memory_id] ? (
                  <div className="mt-3 border-t border-blue-200 pt-3 text-xs">
                    <div className="font-semibold text-slate-700">既存記憶 ({detail.dedup_assessment.target_memory_id}):</div>
                    <div className="mt-1 whitespace-pre-wrap text-slate-800 bg-white p-2 rounded border border-blue-100">
                      {targetDetails[detail.dedup_assessment.target_memory_id].content}
                    </div>
                  </div>
                ) : (
                  detail.dedup_assessment.target_memory_id && <div className="text-xs text-slate-500 mt-2">既存記憶を読み込み中…</div>
                )}

                <div className="mt-3 text-xs">
                  <label className="font-semibold text-slate-700 block mb-1 font-semibold text-blue-900">統合本文の編集:</label>
                  <textarea
                    value={integratedContent}
                    onChange={(e) => setIntegratedContent(e.target.value)}
                    className="w-full rounded border border-blue-300 p-2 text-sm bg-white"
                    rows={3}
                  />
                </div>

                <div className="mt-3 text-[11px] text-blue-800 space-y-1 bg-white/60 p-2 rounded border border-blue-100">
                  <div>・<strong>マージ</strong>: 統合本文で既存記憶を更新し、候補を処理完了(却下)します。</div>
                  <div>・<strong>新規として保存</strong>: 既存記憶を変更せず、候補を独立した新しい記憶として承認します。</div>
                </div>

                <div className="mt-3 flex gap-2 border-t border-blue-200 pt-3">
                  <button
                    type="button"
                    onClick={() => {
                      if (detail.dedup_assessment?.target_memory_id) {
                        handleResolveWithParams("merge_existing", detail.dedup_assessment.target_memory_id, integratedContent);
                      }
                    }}
                    disabled={isSubmitting || !matching || !integratedContent.trim() || !detail.dedup_assessment?.target_memory_id || isReassessmentRequired}
                    className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    マージ
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (detail.dedup_assessment?.target_memory_id) {
                        handleResolve("keep_both", detail.dedup_assessment.target_memory_id);
                      }
                    }}
                    disabled={isSubmitting || !matching || !detail.dedup_assessment?.target_memory_id}
                    className="cursor-pointer rounded bg-slate-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    新規として保存
                  </button>
                </div>
              </div>
            )}

            {detail.dedup_assessment.decision === "supersede" && (
              <div className="rounded border border-purple-200 bg-purple-50 p-3">
                <div className="font-semibold text-purple-900">
                  置換提案 (Supersede)
                </div>
                {detail.dedup_assessment.reason && (
                  <div className="text-xs text-purple-800 mt-1">理由: {detail.dedup_assessment.reason}</div>
                )}

                {detail.dedup_assessment.target_memory_id && targetDetails[detail.dedup_assessment.target_memory_id] ? (
                  <div className="mt-3 border-t border-purple-200 pt-3 text-xs">
                    <div className="font-semibold text-slate-700">置換される既存記憶 ({detail.dedup_assessment.target_memory_id}):</div>
                    <div className="mt-1 whitespace-pre-wrap text-slate-800 bg-white p-2 rounded border border-purple-100">
                      {targetDetails[detail.dedup_assessment.target_memory_id].content}
                    </div>
                  </div>
                ) : (
                  detail.dedup_assessment.target_memory_id && <div className="text-xs text-slate-500 mt-2">既存記憶を読み込み中…</div>
                )}

                <div className="mt-3 text-xs">
                  <label className="font-semibold text-slate-700 block mb-1 font-semibold text-purple-900">切替日 (YYYY-MM-DD):</label>
                  <input
                    type="text"
                    value={switchDate}
                    onChange={(e) => setSwitchDate(e.target.value)}
                    placeholder="YYYY-MM-DD"
                    className="rounded border border-purple-300 px-2 py-1 text-sm bg-white"
                  />
                </div>

                <div className="mt-3 text-[11px] text-purple-800 space-y-1 bg-white/60 p-2 rounded border border-purple-100">
                  <div>・<strong>後継として保存</strong>: 切替日で既存記憶を失効(superseded)とし、本候補を後継記憶として承認します。</div>
                  <div>・<strong>新規として保存</strong>: 既存記憶を変更せず、本候補を独立した新しい記憶として承認します。</div>
                </div>

                <div className="mt-3 flex gap-2 border-t border-purple-200 pt-3">
                  <button
                    type="button"
                    onClick={() => {
                      if (detail.dedup_assessment?.target_memory_id) {
                        handleResolveWithParams("supersede_existing", detail.dedup_assessment.target_memory_id, undefined, switchDate);
                      }
                    }}
                    disabled={isSubmitting || !matching || !/^\d{4}-\d{2}-\d{2}$/.test(switchDate) || !detail.dedup_assessment?.target_memory_id || isReassessmentRequired}
                    className="cursor-pointer rounded bg-purple-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    後継として保存
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (detail.dedup_assessment?.target_memory_id) {
                        handleResolve("keep_both", detail.dedup_assessment.target_memory_id);
                      }
                    }}
                    disabled={isSubmitting || !matching || !detail.dedup_assessment?.target_memory_id}
                    className="cursor-pointer rounded bg-slate-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    新規として保存
                  </button>
                </div>
              </div>
            )}

            {detail.dedup_assessment.decision === "new" && (
              <div className="rounded border border-emerald-200 bg-emerald-50 p-3">
                <div className="font-semibold text-emerald-900">
                  新規判定 (New)
                </div>
                {detail.dedup_assessment.reason && (
                  <div className="text-xs text-emerald-800 mt-1">理由: {detail.dedup_assessment.reason}</div>
                )}
                <div className="text-xs text-emerald-700 mt-2 font-medium">
                  既存の記憶に重複・類似するものはなく、新しい情報であると判定されました。通常の承認フローで処理してください。
                </div>
              </div>
            )}

            {detail.dedup_assessment.decision === "failed" && (
              <div className="rounded border border-rose-200 bg-rose-50 p-3">
                <div className="font-semibold text-rose-900">
                  LLM判定に失敗。通常レビュー可能
                </div>
                <div className="text-xs text-rose-700 mt-2">
                  類似候補のLLM分類に失敗しました。通常の承認・却下フローで処理してください。
                </div>
              </div>
            )}
          </div>
        </>
      )}

      {!detail.dedup_assessment && hasSuggestions && (
        <>
          <h2 className="mt-4 text-sm font-semibold text-slate-700">重複・置換提案</h2>
          <ul className="mt-1 space-y-2 text-sm">
            {detail.dedup_suggestions.map((s, i) => (
              <li key={i} className="rounded border border-amber-200 bg-amber-50 p-3">
                <div className="font-semibold text-amber-900">
                  {s.relation === "supersedes" ? "置換候補" : "重複候補"}: {s.target_memory_id}
                  {typeof s.score === "number" && ` (類似度: ${s.score})`}
                </div>
                {s.reason && <div className="text-xs text-amber-800 mt-1">{s.reason}</div>}

                {/* Compare target memory */}
                {targetDetails[s.target_memory_id] ? (
                  <div className="mt-3 border-t border-amber-200 pt-3 text-xs">
                    <div className="font-semibold text-slate-700">比較対象の既存記憶:</div>
                    <div className="mt-1 whitespace-pre-wrap text-slate-800 bg-white p-2 rounded border border-amber-100">
                      {targetDetails[s.target_memory_id].content}
                    </div>
                    {targetDetails[s.target_memory_id].evidence && targetDetails[s.target_memory_id].evidence.length > 0 && (
                      <div className="mt-2 text-slate-600">
                        根拠: {targetDetails[s.target_memory_id].evidence.map(e => e.path).join(", ")}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="text-xs text-slate-500 mt-2">比較用の既存記憶を取得中…</div>
                )}

                {/* Resolving action buttons inside card */}
                {detail.status === "candidate" && (
                  <div className="mt-3 flex gap-2 border-t border-amber-200 pt-3">
                    <button
                      type="button"
                      onClick={() => handleResolve("keep_both", s.target_memory_id)}
                      disabled={isSubmitting || !matching}
                      className="cursor-pointer rounded bg-emerald-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      両方保持
                    </button>
                    <button
                      type="button"
                      onClick={() => handleResolve("replace_existing", s.target_memory_id)}
                      disabled={isSubmitting || !matching || isReassessmentRequired}
                      className="cursor-pointer rounded bg-amber-600 px-3 py-1 text-xs text-white disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      既存を候補で更新
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {(detail.events || []).length > 0 && (
        <>
          <h2 className="mt-4 text-sm font-semibold text-slate-700">来歴</h2>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {detail.events.map((e) => (
              <li key={e.event_id} className="rounded border border-slate-200 p-2">
                <div>
                  {e.occurred_at} / {e.event_type} ({e.previous_status || "-"} → {e.new_status || "-"})
                </div>
                {e.reason && <div>reason: {e.reason}</div>}
                {e.changes && Object.keys(e.changes).length > 0 && (
                  <pre className="mt-1 whitespace-pre-wrap rounded bg-slate-50 p-1 text-[11px]">
                    {JSON.stringify(e.changes, null, 2)}
                  </pre>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      <div className="mt-6 space-y-3">
        {!editing ? (
          <div className="flex gap-2">
            {detail.status === "candidate" && (
              detail.dedup_assessment
                ? (detail.dedup_assessment.decision === "new" || detail.dedup_assessment.decision === "failed")
                : !hasSuggestions
            ) && (
              <>
                <button
                  type="button"
                  onClick={() => act("approve")}
                  disabled={isSubmitting || !matching}
                  className="cursor-pointer rounded bg-emerald-600 px-3 py-1 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSubmitting ? "処理中…" : "承認"}
                </button>
                <button
                  type="button"
                  onClick={() => act("reject")}
                  disabled={isSubmitting || !matching}
                  className="cursor-pointer rounded bg-rose-600 px-3 py-1 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSubmitting ? "処理中…" : "却下"}
                </button>
              </>
            )}
            {detail.status !== "expired" && detail.status !== "superseded" && (
              <button
                type="button"
                onClick={() => setEditing(true)}
                disabled={isSubmitting || !matching}
                className="cursor-pointer rounded bg-slate-900 px-3 py-1 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                編集して承認
              </button>
            )}
            <button
              type="button"
              onClick={handleDelete}
              disabled={isSubmitting || !matching}
              className="cursor-pointer rounded bg-rose-800 px-3 py-1 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              削除
            </button>
          </div>
        ) : (
          <MemoryEditForm
            memory={detail}
            peopleOptions={peopleOptions}
            onUpdated={handleUpdated}
            notify={notify}
            onCancel={() => setEditing(false)}
          />
        )}
      </div>
    </div>
  );
}
