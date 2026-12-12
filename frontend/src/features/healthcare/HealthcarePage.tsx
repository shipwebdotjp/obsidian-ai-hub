import { useCallback, useEffect, useRef, useState } from "react";
import { getApiErrorMessage } from "../../utils/error";
import { formatDateTime } from "../../utils/date";
import {
  getHealthcareCorrelation,
  getHealthcareImportStatus,
  getHealthcareOverview,
  listHealthcareSummaries,
} from "../../api/client";
import type {
  HealthcareCorrelationResponse,
  HealthcareImportStatusResponse,
  HealthcareOverviewResponse,
  HealthcareSummaryItem,
} from "../../api/types";
import HealthcareImportDialog from "./HealthcareImportDialog";
import { HealthcareScatterChart } from "./HealthcareScatterChart";
import { MetricCard } from "./MetricCard";

type Preset = "7" | "30" | "90" | "year" | "custom";

// Keep in sync with the backend maximum (GET /healthcare/summaries).
const SUMMARIES_LIMIT = 100;

const PERIOD_TYPE_LABEL: Record<HealthcareSummaryItem["period_type"], string> = {
  month: "月次",
  quarter: "四半期",
  year: "年次",
};
type MetricKey = HealthcareOverviewResponse["metrics"][number]["key"];
const DEFAULT_CORR_X: MetricKey = "steps";
const DEFAULT_CORR_Y: MetricKey = "sleep";

function toISODate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function subtractDaysISO(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return toISODate(d);
}

export default function HealthcarePage() {
  const [activeTab, setActiveTab] = useState<"trend" | "correlation" | "summaries">(
    "trend",
  );
  const [preset, setPreset] = useState<Preset>("30");
  const [startDate, setStartDate] = useState(() => subtractDaysISO(29));
  const [endDate, setEndDate] = useState(() => toISODate(new Date()));
  const [data, setData] = useState<HealthcareOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [corrMetricX, setCorrMetricX] = useState<MetricKey>(DEFAULT_CORR_X);
  const [corrMetricY, setCorrMetricY] = useState<MetricKey>(DEFAULT_CORR_Y);
  const [corrData, setCorrData] = useState<HealthcareCorrelationResponse | null>(null);
  const [corrLoading, setCorrLoading] = useState(false);
  const [corrError, setCorrError] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [importStatus, setImportStatus] = useState<HealthcareImportStatusResponse | null>(null);
  const [importStatusError, setImportStatusError] = useState<string | null>(null);
  const [summaries, setSummaries] = useState<HealthcareSummaryItem[]>([]);
  const [summariesLoading, setSummariesLoading] = useState(false);
  const [summariesError, setSummariesError] = useState<string | null>(null);

  const requestRef = useRef(0);
  const statusRequestRef = useRef(0);
  const summariesRequestRef = useRef(0);
  const corrRequestRef = useRef(0);

  const load = useCallback((start: string, end: string) => {
    const reqId = ++requestRef.current;
    setLoading(true);
    setError(null);
    getHealthcareOverview({ start_date: start, end_date: end })
      .then((res) => {
        if (reqId !== requestRef.current) return;
        setData(res);
      })
      .catch((e) => {
        if (reqId !== requestRef.current) return;
        setError(getApiErrorMessage(e, "ヘルスケアデータの取得に失敗しました"));
      })
      .finally(() => {
        if (reqId === requestRef.current) setLoading(false);
      });
  }, []);

  const loadCorrelation = useCallback((start: string, end: string, mx: string, my: string) => {
    const reqId = ++corrRequestRef.current;
    setCorrLoading(true);
    setCorrError(null);
    getHealthcareCorrelation({ metric_x: mx, metric_y: my, start_date: start, end_date: end })
      .then((res) => {
        if (reqId !== corrRequestRef.current) return;
        setCorrData(res);
      })
      .catch((e) => {
        if (reqId !== corrRequestRef.current) return;
        setCorrError(getApiErrorMessage(e, "相関データの取得に失敗しました"));
      })
      .finally(() => {
        if (reqId === corrRequestRef.current) setCorrLoading(false);
      });
  }, []);

  const loadImportStatus = useCallback(() => {
    const reqId = ++statusRequestRef.current;
    setImportStatusError(null);
    getHealthcareImportStatus()
      .then((res) => {
        if (reqId !== statusRequestRef.current) return;
        setImportStatus(res);
      })
      .catch((e) => {
        if (reqId !== statusRequestRef.current) return;
        // 取得失敗で前回値を消すと「停滞していない」と誤解されるため保持する。
        setImportStatusError(
          getApiErrorMessage(e, "取り込み状況の取得に失敗しました"),
        );
      });
  }, []);

  useEffect(() => {
    load(startDate, endDate);
    loadImportStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (activeTab !== "correlation") return;
    loadCorrelation(startDate, endDate, corrMetricX, corrMetricY);
  }, [activeTab, startDate, endDate, corrMetricX, corrMetricY, loadCorrelation]);

  const loadSummaries = useCallback(() => {
    const reqId = ++summariesRequestRef.current;
    setSummariesLoading(true);
    setSummariesError(null);
    listHealthcareSummaries(SUMMARIES_LIMIT)
      .then((res) => {
        if (reqId !== summariesRequestRef.current) return;
        setSummaries(res.items);
      })
      .catch((e) => {
        if (reqId !== summariesRequestRef.current) return;
        setSummariesError(getApiErrorMessage(e, "要約の取得に失敗しました"));
      })
      .finally(() => {
        if (reqId === summariesRequestRef.current) setSummariesLoading(false);
      });
  }, []);

  useEffect(() => {
    if (activeTab !== "summaries") return;
    loadSummaries();
  }, [activeTab, loadSummaries]);

  const handlePreset = (p: Preset) => {
    setPreset(p);
    if (p === "custom") return;
    let start: string;
    const end = toISODate(new Date());
    if (p === "7") start = subtractDaysISO(6);
    else if (p === "30") start = subtractDaysISO(29);
    else if (p === "90") start = subtractDaysISO(89);
    else {
      // year: Jan 1 to today
      const now = new Date();
      start = `${now.getFullYear()}-01-01`;
    }
    setStartDate(start);
    setEndDate(end);
    load(start, end);
    // correlation data is re-fetched by the activeTab/date useEffect
  };

  const handleApplyCustom = () => {
    if (!startDate || !endDate) {
      const msg = "開始日と終了日を指定してください";
      if (activeTab === "correlation") setCorrError(msg);
      else setError(msg);
      return;
    }
    if (startDate > endDate) {
      const msg = "開始日は終了日以前を指定してください";
      if (activeTab === "correlation") setCorrError(msg);
      else setError(msg);
      return;
    }
    setPreset("custom");
    load(startDate, endDate);
    // correlation data is re-fetched by the activeTab/date useEffect
  };

  const hasAnyData = data?.metrics.some((m) => m.buckets.some((b) => b.value !== null)) ?? false;
  const metricOptions = data?.metrics ?? [];

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <div className="shrink-0 border-b border-slate-200 bg-white px-6 py-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="text-lg font-bold text-slate-900">ヘルスケア</h1>
            <p className="mt-1 text-xs text-slate-500">一定期間の生体指標の推移を概観できます。Quantity 型（歩数・心拍・エネルギーなど）と Category 型（睡眠・スタンド）を日次で集計しています。</p>
          </div>
          <button
            onClick={() => setImportOpen(true)}
            data-testid="healthcare-import-open"
            className="shrink-0 rounded bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 cursor-pointer"
          >
            インポート
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {importStatus && (
          <div
            data-testid="healthcare-import-status"
            className={`rounded-xl border p-4 shadow-sm ${
              importStatus.is_stale
                ? "border-amber-300 bg-amber-50"
                : "border-slate-200 bg-white"
            }`}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-800">取り込み状況</h2>
                <p className="mt-1 text-xs text-slate-600">
                  最終取込:{" "}
                  {importStatus.last_finished_at
                    ? formatDateTime(importStatus.last_finished_at)
                    : "まだありません"}
                  {importStatus.days_since !== null && (
                    <span className="ml-1 text-slate-500">
                      （{importStatus.days_since}日前）
                    </span>
                  )}
                </p>
                <p className="mt-1 text-xs text-slate-600">
                  データ最新日: {importStatus.latest_record_date ?? "—"}
                  <span className="ml-3 text-slate-500">
                    記録 {importStatus.record_count.toLocaleString()} 件
                  </span>
                </p>
              </div>
              {importStatus.is_stale ? (
                <p className="text-xs font-semibold text-amber-800">
                  {importStatus.stale_after_days}日以上取り込んでいません。iPhone の
                  ヘルスケアから書き出して取り込んでください。
                </p>
              ) : (
                <p className="text-xs text-slate-500">
                  {importStatus.stale_after_days}日を超えるとリマインダーを送ります。
                </p>
              )}
            </div>
          </div>
        )}

        {importStatusError && (
          <p className="text-xs text-rose-600">{importStatusError}</p>
        )}

        {/* Filter bar (the summaries tab is period based, not range based) */}
        {activeTab !== "summaries" && (
        <div className="rounded-xl border border-slate-200 bg-white p-4 flex flex-col md:flex-row md:items-center justify-between gap-4 shadow-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-500 mr-2">集計期間:</span>
            <button
              onClick={() => handlePreset("7")}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold ${preset === "7" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"} cursor-pointer`}
            >
              7日間
            </button>
            <button
              onClick={() => handlePreset("30")}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold ${preset === "30" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"} cursor-pointer`}
            >
              30日間
            </button>
            <button
              onClick={() => handlePreset("90")}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold ${preset === "90" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"} cursor-pointer`}
            >
              90日間
            </button>
            <button
              onClick={() => handlePreset("year")}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold ${preset === "year" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"} cursor-pointer`}
            >
              今年
            </button>
            <button
              onClick={() => setPreset("custom")}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold ${preset === "custom" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"} cursor-pointer`}
            >
              期間指定
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="rounded-md border border-slate-300 px-2 py-1 focus:border-blue-500 focus:outline-none"
              aria-label="開始日"
            />
            <span className="text-slate-400">～</span>
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="rounded-md border border-slate-300 px-2 py-1 focus:border-blue-500 focus:outline-none"
              aria-label="終了日"
            />
            <button
              onClick={handleApplyCustom}
              className="rounded-md bg-blue-600 px-3 py-1 font-semibold text-white hover:bg-blue-700 cursor-pointer"
            >
              適用
            </button>
          </div>
        </div>
        )}

        {/* Tab nav */}
        <div className="flex gap-1 border-b border-slate-200">
          <button
            onClick={() => setActiveTab("trend")}
            className={`rounded-t px-4 py-2 text-sm font-semibold ${activeTab === "trend" ? "border-b-2 border-slate-900 bg-white text-slate-900" : "text-slate-500 hover:bg-slate-100"} cursor-pointer`}
          >
            推移
          </button>
          <button
            onClick={() => setActiveTab("correlation")}
            className={`rounded-t px-4 py-2 text-sm font-semibold ${activeTab === "correlation" ? "border-b-2 border-slate-900 bg-white text-slate-900" : "text-slate-500 hover:bg-slate-100"} cursor-pointer`}
          >
            相関
          </button>
          <button
            onClick={() => setActiveTab("summaries")}
            className={`rounded-t px-4 py-2 text-sm font-semibold ${activeTab === "summaries" ? "border-b-2 border-slate-900 bg-white text-slate-900" : "text-slate-500 hover:bg-slate-100"} cursor-pointer`}
          >
            要約
          </button>
        </div>

        {activeTab === "trend" && (
          <>
            {loading && <p className="text-sm text-slate-500">ヘルスケアデータをロード中…</p>}
            {error && <p className="text-sm text-red-600">{error}</p>}

            {data && !loading && !error && (
              <>
                <div className="flex items-center justify-between">
                  <p className="text-xs text-slate-500">
                    {data.start_date} ～ {data.end_date}
                    <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                      {data.granularity === "day" ? "日別" : data.granularity === "week" ? "週別" : "月別"}
                    </span>
                  </p>
                  {!hasAnyData && (
                    <p className="text-xs text-amber-600">
                      この期間のデータがありません。Apple Health の export をインポートすると表示されます。
                    </p>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                  {data.metrics.map((m) => (
                    <MetricCard key={m.key} metric={m} />
                  ))}
                </div>

                {!hasAnyData && (
                  <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
                    <p className="text-sm font-semibold text-slate-700">ヘルスケアデータがまだありません</p>
                    <p className="mt-1 text-xs text-slate-500">
                      Apple Health から書き出した export.zip を取り込むと表示されます。
                    </p>
                    <button
                      onClick={() => setImportOpen(true)}
                      className="mt-3 rounded bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 cursor-pointer"
                    >
                      インポート
                    </button>
                  </div>
                )}
              </>
            )}
          </>
        )}

        {activeTab === "correlation" && (
          <div className="space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <h3 className="text-sm font-bold text-slate-800">相関散布図</h3>
              <p className="mt-1 text-xs text-slate-500">2つの指標の日次値をペアにし、散布図と Pearson 相関係数・回帰直線で相関を概観します（常に日次、両方が揃った日のみプロット）。</p>
              <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
                <label className="flex items-center gap-1.5">
                  <span className="font-semibold text-slate-600">X軸</span>
                  <select
                    value={corrMetricX}
                    onChange={(e) => setCorrMetricX(e.target.value as MetricKey)}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs focus:border-blue-500 focus:outline-none cursor-pointer"
                    aria-label="X軸メトリック"
                  >
                    {metricOptions.length > 0 ? (
                      metricOptions.map((m) => (
                        <option key={m.key} value={m.key} disabled={m.key === corrMetricY}>
                          {m.label} ({m.unit})
                        </option>
                      ))
                    ) : (
                      <>
                        <option value="steps">歩数 (count)</option>
                        <option value="sleep">睡眠時間 (h)</option>
                      </>
                    )}
                  </select>
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="font-semibold text-slate-600">Y軸</span>
                  <select
                    value={corrMetricY}
                    onChange={(e) => setCorrMetricY(e.target.value as MetricKey)}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs focus:border-blue-500 focus:outline-none cursor-pointer"
                    aria-label="Y軸メトリック"
                  >
                    {metricOptions.length > 0 ? (
                      metricOptions.map((m) => (
                        <option key={m.key} value={m.key} disabled={m.key === corrMetricX}>
                          {m.label} ({m.unit})
                        </option>
                      ))
                    ) : (
                      <>
                        <option value="sleep">睡眠時間 (h)</option>
                        <option value="steps">歩数 (count)</option>
                      </>
                    )}
                  </select>
                </label>
              </div>
            </div>

            {corrLoading && <p className="text-sm text-slate-500">相関データをロード中…</p>}
            {corrError && <p className="text-sm text-red-600">{corrError}</p>}

            {corrData && !corrLoading && !corrError && (
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <HealthcareScatterChart data={corrData} />
              </div>
            )}

            {!corrLoading && !corrError && !corrData && (
              <p className="text-sm text-slate-500">期間と2指標を選択すると散布図が表示されます。</p>
            )}
          </div>
        )}
        {activeTab === "summaries" && (
          <div className="space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-800">期間要約</h3>
                  <p className="mt-1 text-xs text-slate-500">
                    暦月・四半期・年ごとに、集計値から作成した振り返りです。四半期・年次は下位の要約をまとめて作ります。日次ジョブが未作成の期間だけを生成します。
                  </p>
                </div>
                <button
                  onClick={loadSummaries}
                  disabled={summariesLoading}
                  data-testid="healthcare-summaries-refresh"
                  className="shrink-0 rounded bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                >
                  再読み込み
                </button>
              </div>
            </div>

            {summariesLoading && <p className="text-sm text-slate-500">要約をロード中…</p>}
            {summariesError && <p className="text-sm text-red-600">{summariesError}</p>}

            {!summariesLoading && !summariesError && summaries.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
                <p className="text-sm font-semibold text-slate-700">まだ要約がありません</p>
                <p className="mt-1 text-xs text-slate-500">
                  定期ジョブ（health_summaries）が完了済みの期間を作成します。手動で作る場合は
                  <code className="mx-1 rounded bg-slate-100 px-1 py-0.5">
                    uv run -m obsidian_ai_hub --health-summaries
                  </code>
                  を実行してください。
                </p>
              </div>
            )}

            {summaries.length >= SUMMARIES_LIMIT && (
              <p className="text-xs text-slate-500">
                最新 {SUMMARIES_LIMIT} 件までを表示しています。それより前の要約は API
                （/healthcare/summaries/&#123;period_type&#125;/&#123;period_key&#125;）で取得できます。
              </p>
            )}

            {summaries.map((item) => (
              <article
                key={item.summary_id}
                data-testid="healthcare-summary-item"
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="text-sm font-bold text-slate-800">
                    {item.period_label}
                  </h4>
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                    {PERIOD_TYPE_LABEL[item.period_type]}
                  </span>
                  <span className="text-xs text-slate-400">
                    {item.period_start} 〜 {item.period_end}
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                  {item.narrative}
                </p>
                {item.highlights.length > 0 && (
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-600">
                    {item.highlights.map((highlight, index) => (
                      <li key={index}>{highlight}</li>
                    ))}
                  </ul>
                )}
              </article>
            ))}
          </div>
        )}
      </div>

      <HealthcareImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={() => {
          load(startDate, endDate);
          loadImportStatus();
          if (activeTab === "correlation") {
            loadCorrelation(startDate, endDate, corrMetricX, corrMetricY);
          }
        }}
      />
    </div>
  );
}
