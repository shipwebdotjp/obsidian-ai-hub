import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Person } from "../../api/types";
import { ROUTES } from "../../constants/routes";
import Modal from "../../components/Modal";
import PaginationBar from "../../components/PaginationBar";
import { usePagination } from "../../hooks/usePagination";
import { getApiErrorMessage } from "../../utils/error";
import PersonCombobox from "./PersonCombobox";
import RelationGraph from "./RelationGraph";
import RelationsNetworkGraph from "./RelationsNetworkGraph";
import RelationEvidenceSection from "./RelationEvidenceSection";
import { formatPeriodDate } from "./PersonRelationsSection";
import { getRelationDirection } from "./relationDirection";
import * as peopleApi from "./peopleApi";
import {
  PersonRelation,
  PersonRelationSummary,
  PersonRelationType,
  RelationStatus,
} from "./types";

type Tab = "list" | "graph" | "network";

const NETWORK_PAGE_SIZE = 100;
const NETWORK_MAX_RELATIONS = 500;

const STATUS_OPTIONS: { value: RelationStatus; label: string }[] = [
  { value: "active", label: "継続中" },
  { value: "upcoming", label: "開始前" },
  { value: "ended", label: "終了" },
  { value: "undated", label: "期間不明" },
];

const STATUS_BADGE: Record<RelationStatus, string> = {
  active: "bg-emerald-50 text-emerald-700 border-emerald-200",
  upcoming: "bg-blue-50 text-blue-700 border-blue-200",
  ended: "bg-slate-100 text-slate-600 border-slate-200",
  undated: "bg-purple-50 text-purple-700 border-purple-200",
};

const STATUS_LABEL: Record<RelationStatus, string> = {
  active: "継続中",
  upcoming: "開始前",
  ended: "終了",
  undated: "期間不明",
};

function StatusBadge({ status }: { status: RelationStatus }) {
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold ${STATUS_BADGE[status]}`}
    >
      {STATUS_LABEL[status]}
    </span>
  );
}

function EvidenceCount({ count }: { count: number }) {
  return (
    <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
      根拠 {count} 件
    </span>
  );
}

interface RelationDetailModalProps {
  relation: PersonRelation | null;
  people: Person[];
  loading: boolean;
  error: string | null;
  onClose: () => void;
}

function RelationDetailModal({
  relation,
  people,
  loading,
  error,
  onClose,
}: RelationDetailModalProps) {
  const personName = (personId: string) =>
    people.find((p) => p.person_id === personId)?.display_name || personId;
  return (
    <Modal
      labelledBy="relation-detail-title"
      onClose={onClose}
      cardClassName="w-full max-w-2xl rounded-xl bg-white p-5 shadow-lg space-y-4"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 id="relation-detail-title" className="text-base font-bold text-slate-900">
            関係の詳細
          </h2>
          {relation && (
            <p className="mt-1 text-xs text-slate-500">
              {relation.relation_type?.forward_label || "関係"}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 cursor-pointer"
        >
          閉じる
        </button>
      </div>

      {loading && <p className="text-xs text-slate-500">読み込み中…</p>}
      {error && <p className="text-xs text-rose-700">{error}</p>}

      {relation && !loading && (
        <div className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="flex flex-wrap items-center gap-2 text-sm font-bold text-slate-900">
              <Link
                to={`${ROUTES.PEOPLE}?person=${encodeURIComponent(relation.subject_person_id)}`}
                className="underline decoration-slate-300 hover:text-blue-700"
              >
                {personName(relation.subject_person_id)}
              </Link>
              <span className="text-xs font-semibold text-slate-500">
                {relation.relation_type?.forward_label || "関係"}
              </span>
              <Link
                to={`${ROUTES.PEOPLE}?person=${encodeURIComponent(relation.object_person_id)}`}
                className="underline decoration-slate-300 hover:text-blue-700"
              >
                {personName(relation.object_person_id)}
              </Link>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
              <StatusBadge status={relation.status} />
              <span>
                期間:{" "}
                {formatPeriodDate(relation.started_on) || "未指定"} ～{" "}
                {formatPeriodDate(relation.ended_on) || "現在"}
              </span>
              {relation.note && <span>メモ: {relation.note}</span>}
            </div>
          </div>
          <RelationEvidenceSection evidence={relation.evidence || []} />
        </div>
      )}
    </Modal>
  );
}

export default function RelationsExplorerPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const pageRef = useRef<HTMLDivElement>(null);
  const tabParam = searchParams.get("tab");
  const tab: Tab =
    tabParam === "graph" || tabParam === "network" ? tabParam : "list";
  const centerParam = searchParams.get("person");

  const [people, setPeople] = useState<Person[]>([]);
  const [relationTypes, setRelationTypes] = useState<PersonRelationType[]>([]);
  const [principalId, setPrincipalId] = useState<string | null>(null);
  const [baseError, setBaseError] = useState<string | null>(null);

  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [relationTypeId, setRelationTypeId] = useState("");
  const [status, setStatus] = useState<RelationStatus | "all">("all");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [includeInactiveTypes, setIncludeInactiveTypes] = useState(false);

  const [listItems, setListItems] = useState<PersonRelationSummary[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [graphItems, setGraphItems] = useState<PersonRelationSummary[]>([]);
  const [graphTotal, setGraphTotal] = useState(0);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState<string | null>(null);

  const [networkItems, setNetworkItems] = useState<PersonRelationSummary[]>([]);
  const [networkTotal, setNetworkTotal] = useState(0);
  const [networkLoading, setNetworkLoading] = useState(false);
  const [networkError, setNetworkError] = useState<string | null>(null);

  const [detailId, setDetailId] = useState<string | null>(null);
  const [detail, setDetail] = useState<PersonRelation | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // `q` (name search) and `person_id` are intentionally excluded from the
  // whole-network fetch: applying them would show a partial graph that looks
  // like the complete network. The list and 1 hop views add them explicitly.
  const buildSharedFilters = () => ({
    relation_type_id: relationTypeId || undefined,
    status: status === "all" ? undefined : status,
    from: fromDate || undefined,
    to: toDate || undefined,
    include_inactive_types: includeInactiveTypes || undefined,
  });

  useEffect(() => {
    if (pageRef.current) pageRef.current.scrollTop = 0;
  }, [tab]);

  const effectiveCenterId = centerParam ?? principalId ?? "";
  const filtersKey = [
    debouncedQ,
    relationTypeId,
    status,
    fromDate,
    toDate,
    includeInactiveTypes ? "1" : "0",
  ].join("|");
  const pagination = usePagination(filtersKey, 50);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [peopleData, typesData, principalData] = await Promise.all([
          peopleApi.fetchPeople(),
          peopleApi.fetchPersonRelationTypes(),
          peopleApi.fetchPrincipalPerson(),
        ]);
        if (cancelled) return;
        setPeople(peopleData);
        setRelationTypes(typesData);
        setPrincipalId(principalData.principal_person_id);
      } catch (e) {
        if (!cancelled) setBaseError(getApiErrorMessage(e, "人物データの取得に失敗しました"));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQ(q), 250);
    return () => window.clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    if (tab !== "list") return;
    let cancelled = false;
    setListLoading(true);
    setListError(null);
    peopleApi
      .fetchPersonRelationList({
        ...buildSharedFilters(),
        q: debouncedQ || undefined,
        limit: pagination.limit,
        offset: pagination.offset,
      })
      .then((res) => {
        if (cancelled) return;
        setListItems(res.items);
        pagination.setTotal(res.total);
      })
      .catch((e) => {
        if (cancelled) return;
        setListError(getApiErrorMessage(e, "関係の取得に失敗しました"));
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    tab,
    debouncedQ,
    relationTypeId,
    status,
    fromDate,
    toDate,
    includeInactiveTypes,
    pagination.limit,
    pagination.offset,
    pagination.setTotal,
  ]);

  useEffect(() => {
    if (tab !== "graph" || !effectiveCenterId) return;
    let cancelled = false;
    setGraphLoading(true);
    setGraphError(null);
    peopleApi
      .fetchPersonRelationList({
        ...buildSharedFilters(),
        person_id: effectiveCenterId,
        // Backend max. The UI shows a truncation notice when total exceeds it.
        limit: 100,
        offset: 0,
      })
      .then((res) => {
        if (cancelled) return;
        setGraphItems(res.items);
        setGraphTotal(res.total);
      })
      .catch((e) => {
        if (cancelled) return;
        setGraphError(getApiErrorMessage(e, "1 hop関係の取得に失敗しました"));
      })
      .finally(() => {
        if (!cancelled) setGraphLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    tab,
    effectiveCenterId,
    relationTypeId,
    status,
    fromDate,
    toDate,
    includeInactiveTypes,
  ]);

  useEffect(() => {
    if (tab !== "network") return;
    let cancelled = false;
    setNetworkLoading(true);
    setNetworkError(null);

    (async () => {
      try {
        const filters = buildSharedFilters();
        const first = await peopleApi.fetchPersonRelationList({
          ...filters,
          limit: NETWORK_PAGE_SIZE,
          offset: 0,
        });
        const seen = new Set(first.items.map((item) => item.relation_id));
        const collected = [...first.items];
        const offsets: number[] = [];
        for (
          let offset =
            first.items.length > 0 ? first.items.length : NETWORK_PAGE_SIZE;
          offset < first.total && offset < NETWORK_MAX_RELATIONS;
          offset += NETWORK_PAGE_SIZE
        ) {
          offsets.push(offset);
        }

        const pages = await Promise.all(
          offsets.map((offset) =>
            peopleApi.fetchPersonRelationList({
              ...filters,
              limit: NETWORK_PAGE_SIZE,
              offset,
            }),
          ),
        );
        for (const page of pages) {
          for (const item of page.items) {
            if (seen.has(item.relation_id)) continue;
            seen.add(item.relation_id);
            collected.push(item);
          }
        }

        if (cancelled) return;
        setNetworkItems(collected.slice(0, NETWORK_MAX_RELATIONS));
        setNetworkTotal(first.total);
      } catch (e) {
        if (!cancelled) {
          setNetworkError(getApiErrorMessage(e, "全体図の取得に失敗しました"));
        }
      } finally {
        if (!cancelled) setNetworkLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [
    tab,
    relationTypeId,
    status,
    fromDate,
    toDate,
    includeInactiveTypes,
  ]);

  useEffect(() => {
    if (!detailId) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    let cancelled = false;
    setDetail(null);
    setDetailLoading(true);
    setDetailError(null);
    peopleApi
      .fetchPersonRelationDetail(detailId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((e) => {
        if (!cancelled) setDetailError(getApiErrorMessage(e, "関係の詳細取得に失敗しました"));
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [detailId]);

  const centerPerson = useMemo(() => {
    if (!effectiveCenterId) return null;
    const person = people.find((p) => p.person_id === effectiveCenterId);
    if (person) {
      return { person_id: person.person_id, display_name: person.display_name };
    }
    const relation = graphItems.find(
      (r) =>
        r.subject.person_id === effectiveCenterId ||
        r.object.person_id === effectiveCenterId,
    );
    if (relation) {
      return relation.subject.person_id === effectiveCenterId
        ? relation.subject
        : relation.object;
    }
    return null;
  }, [effectiveCenterId, people, graphItems]);

  const selectableTypes = includeInactiveTypes
    ? relationTypes
    : relationTypes.filter((t) => t.is_active);

  const updateSearch = (next: URLSearchParams) => {
    setSearchParams(next, { replace: true });
  };

  const setTab = (nextTab: Tab) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", nextTab);
    updateSearch(next);
  };

  const setCenterPerson = (personId: string) => {
    const next = new URLSearchParams(searchParams);
    // An empty value is an explicit "no center" and must not fall back to the
    // principal person. Absence of the parameter is the only "use principal"
    // case.
    next.set("person", personId);
    next.set("tab", "graph");
    updateSearch(next);
  };

  const centerPersonPath = (personId: string) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", "graph");
    next.set("person", personId);
    return `${ROUTES.RELATION_EXPLORER}?${next.toString()}`;
  };

  const handleIncludeInactiveTypes = (checked: boolean) => {
    setIncludeInactiveTypes(checked);
    if (!checked) {
      const selected = relationTypes.find((t) => t.relation_type_id === relationTypeId);
      if (selected && !selected.is_active) setRelationTypeId("");
    }
  };

  const openDetail = (relationId: string) => {
    setDetailId(relationId);
  };

  const closeDetail = () => {
    setDetailId(null);
  };

  return (
    <div ref={pageRef} className="h-full overflow-y-auto bg-slate-50 p-4 sm:p-6">
      <div className="mx-auto max-w-6xl space-y-4">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-bold text-slate-900">関係エクスプローラー</h1>
            <p className="mt-1 text-xs text-slate-500">
              人物間の関係を横断して探し、1 hopと全体のつながりを確認できます。
            </p>
          </div>
          <Link
            to={ROUTES.PEOPLE}
            className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            人物管理へ
          </Link>
        </header>

        {baseError && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {baseError}
          </div>
        )}

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="flex flex-wrap items-end gap-3">
            {tab === "list" && (
              <label className="min-w-[220px] flex-1 text-xs font-semibold text-slate-600">
                人物名
                <input
                  type="search"
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder="名前・別名で検索"
                  className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm font-normal focus:border-slate-900 focus:outline-none"
                />
              </label>
            )}

            {tab === "graph" && (
              <label className="min-w-[260px] flex-1 text-xs font-semibold text-slate-600">
                中心人物
                <div className="mt-1">
                  <PersonCombobox
                    people={people}
                    value={centerParam ?? principalId ?? ""}
                    onChange={setCenterPerson}
                    ariaLabel="1 hopグラフの中心人物"
                    placeholder="中心人物を選択"
                  />
                </div>
              </label>
            )}

            <label className="min-w-[160px] text-xs font-semibold text-slate-600">
              関係タイプ
              <select
                value={relationTypeId}
                onChange={(e) => setRelationTypeId(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm font-normal text-slate-700 focus:border-slate-900 focus:outline-none"
              >
                <option value="">すべて</option>
                {selectableTypes.map((t) => (
                  <option key={t.relation_type_id} value={t.relation_type_id}>
                    {t.forward_label}
                    {!t.is_active ? "（無効）" : ""}
                  </option>
                ))}
              </select>
            </label>

            <label className="min-w-[130px] text-xs font-semibold text-slate-600">
              状態
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as RelationStatus | "all")}
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm font-normal text-slate-700 focus:border-slate-900 focus:outline-none"
              >
                <option value="all">すべて</option>
                {STATUS_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="text-xs font-semibold text-slate-600">
              期間 From
              <input
                type="date"
                value={fromDate}
                onChange={(e) => setFromDate(e.target.value)}
                className="mt-1 block rounded border border-slate-300 px-2.5 py-1.5 text-sm font-normal focus:border-slate-900 focus:outline-none"
              />
            </label>
            <label className="text-xs font-semibold text-slate-600">
              期間 To
              <input
                type="date"
                value={toDate}
                onChange={(e) => setToDate(e.target.value)}
                className="mt-1 block rounded border border-slate-300 px-2.5 py-1.5 text-sm font-normal focus:border-slate-900 focus:outline-none"
              />
            </label>

            <label className="flex items-center gap-2 pb-1.5 text-xs font-semibold text-slate-600">
              <input
                type="checkbox"
                checked={includeInactiveTypes}
                onChange={(e) => handleIncludeInactiveTypes(e.target.checked)}
                className="h-4 w-4 cursor-pointer rounded border-slate-300"
              />
              無効な関係タイプも表示
            </label>
          </div>
        </div>

        <div className="flex gap-1 border-b border-slate-200">
          <button
            type="button"
            onClick={() => setTab("list")}
            className={`cursor-pointer border-b-2 px-4 py-2 text-sm font-semibold ${
              tab === "list"
                ? "border-slate-900 text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-800"
            }`}
          >
            全関係
          </button>
          <button
            type="button"
            onClick={() => setTab("graph")}
            className={`cursor-pointer border-b-2 px-4 py-2 text-sm font-semibold ${
              tab === "graph"
                ? "border-slate-900 text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-800"
            }`}
          >
            1 hop
          </button>
          <button
            type="button"
            data-testid="relation-tab-network"
            onClick={() => setTab("network")}
            className={`cursor-pointer border-b-2 px-4 py-2 text-sm font-semibold ${
              tab === "network"
                ? "border-slate-900 text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-800"
            }`}
          >
            全体図
          </button>
        </div>

        {tab === "list" && (
          <section className="space-y-3">
            {listError && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {listError}
              </div>
            )}
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              {listLoading ? (
                <div className="p-6 text-center text-xs text-slate-400">読み込み中…</div>
              ) : listItems.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  条件に一致する関係はありません。
                </div>
              ) : (
                <div className="divide-y divide-slate-100">
                  {listItems.map((relation) => (
                    <div
                      key={relation.relation_id}
                      data-testid="relation-row"
                      className="relative block w-full p-3 text-left transition hover:bg-slate-50"
                    >
                      <button
                        type="button"
                        tabIndex={-1}
                        aria-hidden="true"
                        data-testid="relation-row-open"
                        onMouseDown={(event) => event.preventDefault()}
                        onClick={() => openDetail(relation.relation_id)}
                        className="absolute inset-0 cursor-pointer rounded-none"
                      />
                      <div className="pointer-events-none relative flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5 text-sm font-bold text-slate-900">
                            <Link
                              to={centerPersonPath(relation.subject.person_id)}
                              className="pointer-events-auto relative z-10 underline decoration-slate-300 hover:text-blue-700"
                            >
                              {relation.subject.display_name}
                            </Link>
                            <span className="text-xs font-semibold text-slate-500">
                              {relation.relation_type.forward_label}
                            </span>
                            <Link
                              to={centerPersonPath(relation.object.person_id)}
                              className="pointer-events-auto relative z-10 underline decoration-slate-300 hover:text-blue-700"
                            >
                              {relation.object.display_name}
                            </Link>
                            {!relation.relation_type.is_active && (
                              <span className="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                                無効タイプ
                              </span>
                            )}
                          </div>
                          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                            <StatusBadge status={relation.status} />
                            <span>
                              期間:{" "}
                              {formatPeriodDate(relation.started_on) || "未指定"} ～{" "}
                              {formatPeriodDate(relation.ended_on) || "現在"}
                            </span>
                          </div>
                        </div>
                        <div className="flex items-center gap-2">
                          <EvidenceCount count={relation.evidence_count} />
                          <button
                            type="button"
                            data-testid="relation-detail-button"
                            onClick={(event) => {
                              event.stopPropagation();
                              openDetail(relation.relation_id);
                            }}
                            aria-label={`${relation.subject.display_name} と ${relation.object.display_name} の関係詳細を開く`}
                            className="pointer-events-auto relative z-10 cursor-pointer rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] text-slate-700 hover:bg-slate-50"
                          >
                            詳細
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
            <PaginationBar
              page={pagination.page}
              totalPages={pagination.totalPages}
              total={pagination.total}
              limit={pagination.limit}
              onPageChange={pagination.setPage}
              disabled={listLoading}
            />
          </section>
        )}

        {tab === "graph" && (
          <section className="space-y-3">
            {graphError && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {graphError}
              </div>
            )}
            {!effectiveCenterId ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
                中心人物を選択すると1 hopグラフを表示します。
              </div>
            ) : graphLoading ? (
              <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-400">
                読み込み中…
              </div>
            ) : centerPerson ? (
              <>
                <RelationGraph
                  center={centerPerson}
                  relations={graphItems}
                  onSelectPerson={setCenterPerson}
                />
                {graphItems.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 bg-white p-6 text-center text-xs text-slate-500">
                    条件に一致する1 hop関係はありません。
                  </div>
                ) : (
                  <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
                    <div className="divide-y divide-slate-100">
                      {graphItems.map((relation) => {
                        const direction = getRelationDirection(
                          effectiveCenterId,
                          relation,
                        );
                        return (
                          <button
                            key={relation.relation_id}
                            type="button"
                            onClick={() => openDetail(relation.relation_id)}
                            className="block w-full cursor-pointer p-3 text-left transition hover:bg-slate-50"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5 text-sm font-bold text-slate-900">
                                <span>{direction.other.display_name}</span>
                                <span className="text-xs font-semibold text-slate-500">
                                  {direction.label}
                                </span>
                                <StatusBadge status={relation.status} />
                              </div>
                              <EvidenceCount count={relation.evidence_count} />
                            </div>
                            <div className="mt-1 text-[11px] text-slate-500">
                              期間:{" "}
                              {formatPeriodDate(relation.started_on) || "未指定"} ～{" "}
                              {formatPeriodDate(relation.ended_on) || "現在"}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                    {graphTotal > graphItems.length && (
                      <div className="border-t border-slate-200 bg-slate-50 px-3 py-2 text-center text-[11px] text-slate-500">
                        他 {graphTotal - graphItems.length} 件（1 hopの表示は先頭{" "}
                        {graphItems.length} 件まで）
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
                中心人物の情報を取得できませんでした。
              </div>
            )}
          </section>
        )}

        {tab === "network" && (
          <section className="space-y-3">
            {networkError && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {networkError}
              </div>
            )}
            {networkLoading ? (
              <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-400">
                読み込み中…
              </div>
            ) : networkError && networkItems.length === 0 ? null : networkItems.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
                条件に一致する関係はありません。
              </div>
            ) : (
              <>
                <RelationsNetworkGraph
                  relations={networkItems}
                  onSelectPerson={setCenterPerson}
                  onSelectRelation={openDetail}
                />
                {networkTotal > networkItems.length && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                    表示上限のため {networkTotal - networkItems.length} 件の関係を取得していません。フィルターで絞り込んでください。
                  </div>
                )}
              </>
            )}
          </section>
        )}
      </div>

      {detailId && (
        <RelationDetailModal
          relation={detail}
          people={people}
          loading={detailLoading}
          error={detailError}
          onClose={closeDetail}
        />
      )}
    </div>
  );
}
