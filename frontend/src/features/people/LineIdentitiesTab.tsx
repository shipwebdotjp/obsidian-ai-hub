import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Person } from "../../api/types";
import { getErrorMessage } from "../../utils/error";
import {
  LineIdentity,
  LineIdentityStatus,
  LineRoom,
  LineRoomSender,
} from "./types";
import * as peopleApi from "./peopleApi";
import PersonCombobox from "./PersonCombobox";

interface LineIdentitiesTabProps {
  people: Person[];
}

const STATUS_ORDER: LineIdentityStatus[] = ["unresolved", "confirmed", "ignored"];
const STATUS_LABELS: Record<LineIdentityStatus, string> = {
  unresolved: "未確定",
  confirmed: "確定済み",
  ignored: "除外済み",
};
const STATUS_BADGES: Record<LineIdentityStatus, string> = {
  unresolved: "bg-amber-50 text-amber-700 border-amber-200",
  confirmed: "bg-green-50 text-green-700 border-green-200",
  ignored: "bg-slate-100 text-slate-600 border-slate-200",
};
const EMPTY_MESSAGES: Record<LineIdentityStatus, string> = {
  unresolved:
    "未確定の候補はありません。「候補を再検出」で完全一致の候補を作成できます。",
  confirmed: "確定済みの対応はありません。",
  ignored: "除外済みの対応はありません。",
};

function senderPlaceholder(
  roomKey: string,
  loadingSenders: boolean,
  senderCount: number
): string {
  if (!roomKey) return "先にルームを選択";
  if (loadingSenders) return "読み込み中...";
  if (senderCount === 0) return "送信者が見つかりません";
  return "送信者を選択";
}

function formatDateTime(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("ja-JP", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function LineIdentitiesTab({ people }: LineIdentitiesTabProps) {
  const [identities, setIdentities] = useState<LineIdentity[]>([]);
  const [rooms, setRooms] = useState<LineRoom[]>([]);
  const [senders, setSenders] = useState<LineRoomSender[]>([]);
  const [statusFilter, setStatusFilter] = useState<LineIdentityStatus>("unresolved");
  const [loading, setLoading] = useState(true);
  const [identitiesLoadFailed, setIdentitiesLoadFailed] = useState(false);
  const [identitiesError, setIdentitiesError] = useState<string | null>(null);
  const [loadingRooms, setLoadingRooms] = useState(true);
  const [loadingSenders, setLoadingSenders] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [actionId, setActionId] = useState<string | null>(null);
  const [bulkConfirming, setBulkConfirming] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const headerCheckboxRef = useRef<HTMLInputElement>(null);

  const [showAddForm, setShowAddForm] = useState(false);
  const [personId, setPersonId] = useState("");
  const [roomKey, setRoomKey] = useState("");
  const [senderName, setSenderName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const counts = useMemo(() => {
    const result: Record<LineIdentityStatus, number> = {
      unresolved: 0,
      confirmed: 0,
      ignored: 0,
    };
    for (const identity of identities) {
      result[identity.status] += 1;
    }
    return result;
  }, [identities]);

  const visibleIdentities = identities.filter(
    (identity) => identity.status === statusFilter
  );
  const selectableVisible = visibleIdentities.filter(
    (identity) => identity.status !== "confirmed"
  );
  const selectedVisible = selectableVisible.filter((identity) =>
    selectedIds.has(identity.identity_id)
  );
  const confirmableSelected = selectedVisible;
  const allVisibleSelected =
    selectableVisible.length > 0 &&
    selectableVisible.every((identity) => selectedIds.has(identity.identity_id));
  const someVisibleSelected = selectedVisible.length > 0;

  const selectedSender = senders.find((sender) => sender.sender_name === senderName);

  useEffect(() => {
    if (headerCheckboxRef.current) {
      headerCheckboxRef.current.indeterminate =
        someVisibleSelected && !allVisibleSelected;
    }
  }, [someVisibleSelected, allVisibleSelected]);

  useEffect(() => {
    setSelectedIds(new Set());
  }, [statusFilter]);

  const loadIdentities = useCallback(async () => {
    setLoading(true);
    setIdentitiesLoadFailed(false);
    setIdentitiesError(null);
    try {
      setIdentities(await peopleApi.fetchLineIdentities());
      setSelectedIds(new Set());
    } catch (e) {
      setIdentitiesLoadFailed(true);
      setIdentitiesError(getErrorMessage(e, "LINE対応の読み込みに失敗しました。"));
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshSenders = useCallback(async (key: string) => {
    if (!key) return;
    try {
      setSenders(await peopleApi.fetchLineRoomSenders(key));
    } catch (e) {
      setError(getErrorMessage(e, "送信者一覧の更新に失敗しました。"));
    }
  }, []);

  useEffect(() => {
    void loadIdentities();
    const loadRooms = async () => {
      try {
        setRooms(await peopleApi.fetchLineRooms());
      } catch (e) {
        setError(getErrorMessage(e, "LINEルームの読み込みに失敗しました。"));
      } finally {
        setLoadingRooms(false);
      }
    };
    void loadRooms();
  }, [loadIdentities]);

  useEffect(() => {
    setSenderName("");
    if (!roomKey) {
      setSenders([]);
      return;
    }
    let cancelled = false;
    setLoadingSenders(true);
    const loadSenders = async () => {
      try {
        const result = await peopleApi.fetchLineRoomSenders(roomKey);
        if (!cancelled) setSenders(result);
      } catch (e) {
        if (!cancelled) {
          setSenders([]);
          setError(getErrorMessage(e, "送信者一覧の読み込みに失敗しました。"));
        }
      } finally {
        if (!cancelled) setLoadingSenders(false);
      }
    };
    void loadSenders();
    return () => {
      cancelled = true;
    };
  }, [roomKey]);

  const handleSuggest = async () => {
    setSuggesting(true);
    setError(null);
    setNotice(null);
    try {
      const created = await peopleApi.suggestLineIdentities();
      if (created.length > 0) {
        setStatusFilter("unresolved");
      }
      setNotice(
        created.length > 0
          ? `完全一致の候補を ${created.length} 件作成しました。内容を確認して確定してください。`
          : "新しい完全一致の候補はありませんでした。"
      );
      await loadIdentities();
      void refreshSenders(roomKey);
    } catch (e) {
      setError(getErrorMessage(e, "候補の再検出に失敗しました。"));
    } finally {
      setSuggesting(false);
    }
  };

  const handleStatusChange = async (
    identity: LineIdentity,
    nextStatus: LineIdentityStatus
  ) => {
    setActionId(identity.identity_id);
    setError(null);
    setNotice(null);
    try {
      let updated: LineIdentity;
      if (nextStatus === "confirmed") {
        updated = await peopleApi.confirmLineIdentity(identity.identity_id);
      } else if (nextStatus === "ignored") {
        updated = await peopleApi.ignoreLineIdentity(identity.identity_id);
      } else {
        updated = await peopleApi.reopenLineIdentity(identity.identity_id);
      }
      setIdentities((current) =>
        current.map((item) => (item.identity_id === updated.identity_id ? updated : item))
      );
      setSelectedIds((current) => {
        const next = new Set(current);
        next.delete(identity.identity_id);
        return next;
      });
      void refreshSenders(roomKey);
      setNotice(`${updated.person_display_name} さんの対応を「${STATUS_LABELS[updated.status]}」にしました。`);
    } catch (e) {
      setError(getErrorMessage(e, "対応の更新に失敗しました。"));
    } finally {
      setActionId(null);
    }
  };

  const handleToggleAll = () => {
    if (allVisibleSelected) {
      setSelectedIds(new Set());
      return;
    }
    setSelectedIds(
      new Set(selectableVisible.map((identity) => identity.identity_id))
    );
  };

  const handleToggleOne = (identityId: string) => {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(identityId)) {
        next.delete(identityId);
      } else {
        next.add(identityId);
      }
      return next;
    });
  };

  const handleBulkConfirm = async () => {
    if (confirmableSelected.length === 0 || bulkConfirming) return;
    setBulkConfirming(true);
    setError(null);
    setNotice(null);
    try {
      const targets = confirmableSelected;
      const results = await Promise.allSettled(
        targets.map((identity) => peopleApi.confirmLineIdentity(identity.identity_id))
      );
      const updatedById = new Map<string, LineIdentity>();
      const failedIds: string[] = [];
      results.forEach((result, index) => {
        if (result.status === "fulfilled") {
          updatedById.set(result.value.identity_id, result.value);
        } else {
          failedIds.push(targets[index].identity_id);
        }
      });
      setIdentities((current) =>
        current.map((item) => updatedById.get(item.identity_id) ?? item)
      );
      setSelectedIds(new Set(failedIds));
      if (updatedById.size > 0) {
        setNotice(`${updatedById.size}件の対応を確定しました。`);
      }
      if (failedIds.length > 0) {
        setError(`${failedIds.length}件の確定に失敗しました。選び直して再実行してください。`);
      }
      void refreshSenders(roomKey);
    } finally {
      setBulkConfirming(false);
    }
  };

  const handleAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!personId || !roomKey || !senderName) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const created = await peopleApi.createLineIdentity({
        person_id: personId,
        room_key: roomKey,
        sender_name: senderName,
      });
      setIdentities((current) => {
        const next = current.filter((item) => item.identity_id !== created.identity_id);
        return [created, ...next];
      });
      setSenderName("");
      setStatusFilter("confirmed");
      void refreshSenders(roomKey);
      setNotice(
        `${created.person_display_name} さんと「${created.sender_name}」を確定済みとして登録しました。`
      );
    } catch (e) {
      setError(getErrorMessage(e, "手動対応の追加に失敗しました。"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-slate-800">LINE送信者との対応</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            LINEの表示名は人物の識別子ではありません。完全一致の候補を確認し、確定した対応だけが人物候補・記憶の抽出に使われます。
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={handleSuggest}
            disabled={suggesting}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
          >
            {suggesting ? "検出中..." : "候補を再検出"}
          </button>
          <button
            onClick={() => setShowAddForm((value) => !value)}
            className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-700 cursor-pointer"
          >
            {showAddForm ? "手動対応を閉じる" : "＋ 手動対応を追加"}
          </button>
        </div>
      </div>

      {notice && (
        <div className="rounded-lg border border-green-200 bg-green-50 p-3 text-xs font-medium text-green-800">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs font-medium text-red-800">
          {error}
        </div>
      )}

      {showAddForm && (
        <form
          onSubmit={handleAdd}
          className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4"
        >
          <p className="text-xs font-semibold text-slate-700">手動で確定済みの対応を追加</p>
          <div className="grid gap-3 md:grid-cols-3">
            <div className="block text-xs">
              <span className="mb-1 block font-medium text-slate-600">AI Hub の人物</span>
              <PersonCombobox
                people={people}
                value={personId}
                onChange={setPersonId}
                ariaLabel="AI Hub の人物"
                placeholder="人物を検索して選択"
              />
            </div>
            <label className="block text-xs">
              <span className="mb-1 block font-medium text-slate-600">LINEルーム</span>
              <select
                name="line-room"
                value={roomKey}
                onChange={(event) => setRoomKey(event.target.value)}
                disabled={loadingRooms}
                className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-xs disabled:opacity-50"
              >
                <option value="">{loadingRooms ? "読み込み中..." : "ルームを選択"}</option>
                {rooms.map((room) => (
                  <option key={room.room_key} value={room.room_key}>
                    {room.display_name}（{room.message_count}件）
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs">
              <span className="mb-1 block font-medium text-slate-600">相手側の送信者名</span>
              <select
                name="line-sender"
                value={senderName}
                onChange={(event) => setSenderName(event.target.value)}
                disabled={!roomKey || loadingSenders}
                className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-xs disabled:opacity-50"
              >
                <option value="">
                  {senderPlaceholder(roomKey, loadingSenders, senders.length)}
                </option>
                {senders.map((sender) => (
                  <option key={sender.sender_name} value={sender.sender_name}>
                    {sender.sender_name}（{sender.message_count}件）
                    {sender.identities.length > 0
                      ? ` / 既存: ${sender.identities
                          .map((identity) => `${identity.person_display_name}(${STATUS_LABELS[identity.status]})`)
                          .join(", ")}`
                      : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {selectedSender && selectedSender.identities.length > 0 && (
            <p className="text-xs text-slate-500">
              この送信者名には既存の対応があります。別の人物として登録することもできますが、グループ内で同名の別人がいる場合だけにしてください。
            </p>
          )}
          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={!personId || !roomKey || !senderName || submitting}
              className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
            >
              {submitting ? "登録中..." : "確定済みとして登録"}
            </button>
            <span className="text-xs text-slate-500">登録後、この対応は抽出対象になります。</span>
          </div>
        </form>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div className="flex flex-wrap items-center gap-2">
          {STATUS_ORDER.map((status) => {
            const active = statusFilter === status;
            return (
              <button
                key={status}
                onClick={() => setStatusFilter(status)}
                className={`rounded-full px-3 py-1 text-xs font-medium cursor-pointer ${
                  active
                    ? "bg-slate-800 text-white"
                    : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                }`}
              >
                {STATUS_LABELS[status]}（{counts[status]}）
              </button>
            );
          })}
        </div>
        <button
          onClick={() => void handleBulkConfirm()}
          disabled={confirmableSelected.length === 0 || bulkConfirming}
          className="rounded-lg bg-green-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-green-700 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          {bulkConfirming
            ? "確定中..."
            : `チェックしたものを確定（${confirmableSelected.length}）`}
        </button>
      </div>

      {loading ? (
        <div className="p-8 text-center text-xs text-slate-500">LINE対応を読み込み中...</div>
      ) : identitiesLoadFailed ? (
        <div className="rounded-lg border border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
          {identitiesError || "LINE対応を読み込めませんでした。"}
          <button
            onClick={() => void loadIdentities()}
            className="ml-2 rounded border border-slate-300 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
          >
            再読み込み
          </button>
        </div>
      ) : visibleIdentities.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
          {EMPTY_MESSAGES[statusFilter]}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="min-w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-500">
              <tr>
                <th className="w-10 px-3 py-2 font-medium">
                  <input
                    ref={headerCheckboxRef}
                    type="checkbox"
                    aria-label="表示中をすべて選択"
                    checked={allVisibleSelected}
                    onChange={handleToggleAll}
                    disabled={bulkConfirming || selectableVisible.length === 0}
                    className="h-3.5 w-3.5 cursor-pointer rounded border-slate-300 disabled:cursor-not-allowed"
                  />
                </th>
                <th className="px-3 py-2 font-medium">AI Hub の人物</th>
                <th className="px-3 py-2 font-medium">LINE送信者名</th>
                <th className="px-3 py-2 font-medium">トークルーム</th>
                <th className="px-3 py-2 font-medium">状態</th>
                <th className="px-3 py-2 font-medium">登録日時</th>
                <th className="px-3 py-2 font-medium">確定日時</th>
                <th className="px-3 py-2 font-medium">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visibleIdentities.map((identity) => {
                const busy = actionId === identity.identity_id || bulkConfirming;
                return (
                  <tr key={identity.identity_id} className="align-middle">
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        aria-label={`${identity.person_display_name} と ${identity.sender_name} を選択`}
                        checked={selectedIds.has(identity.identity_id)}
                        onChange={() => handleToggleOne(identity.identity_id)}
                        disabled={bulkConfirming || identity.status === "confirmed"}
                        className="h-3.5 w-3.5 cursor-pointer rounded border-slate-300 disabled:cursor-not-allowed"
                      />
                    </td>
                    <td className="px-3 py-2 font-medium text-slate-800">
                      {identity.person_display_name}
                    </td>
                    <td className="px-3 py-2 text-slate-700">{identity.sender_name}</td>
                    <td className="px-3 py-2 text-slate-600">{identity.room_display_name}</td>
                    <td className="px-3 py-2">
                      <span
                        className={`inline-block rounded-full border px-2 py-0.5 text-[11px] font-medium ${STATUS_BADGES[identity.status]}`}
                      >
                        {STATUS_LABELS[identity.status]}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-slate-500">{formatDateTime(identity.created_at)}</td>
                    <td className="px-3 py-2 text-slate-500">{formatDateTime(identity.confirmed_at)}</td>
                    <td className="px-3 py-2">
                      <div className="flex flex-wrap gap-1">
                        {identity.status === "unresolved" && (
                          <button
                            onClick={() => handleStatusChange(identity, "confirmed")}
                            disabled={busy}
                            className="rounded bg-green-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-green-700 disabled:opacity-50 cursor-pointer"
                          >
                            確定
                          </button>
                        )}
                        {identity.status !== "unresolved" && (
                          <button
                            onClick={() => handleStatusChange(identity, "unresolved")}
                            disabled={busy}
                            className="rounded border border-slate-300 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                          >
                            未確定に戻す
                          </button>
                        )}
                        {identity.status !== "ignored" && (
                          <button
                            onClick={() => handleStatusChange(identity, "ignored")}
                            disabled={busy}
                            className="rounded border border-red-200 px-2 py-1 text-[11px] font-medium text-red-600 hover:bg-red-50 disabled:opacity-50 cursor-pointer"
                          >
                            除外
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <p className="text-xs text-slate-500">
        除外は削除ではありません。以後の抽出対象から外れますが、すでに作成済みの会話束・候補・メモリは残ります。「未確定に戻す」で再確認できます。
      </p>
    </div>
  );
}
