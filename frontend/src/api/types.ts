import type { QuestionItem } from "../components/InConversationQuestionCard";
import type { NotebookAnswerSource } from "../features/notebooks/types";

export type Stability = "stable" | "tentative" | "explicitly_settled";

export type InjectionMode = "relevant" | "always";

export type ReviewPolicy = "scheduled" | "permanent";

export type MemoryStatus = "candidate" | "approved" | "rejected" | "expired" | "superseded";

export type CandidateReviewState =
  | "ready"
  | "merge_proposed"
  | "supersede_proposed"
  | "reassessment_required"
  | "assessment_failed";

export interface Evidence {
  path: string;
  quote?: string;
  observed_at?: string;
}

export interface DedupSuggestion {
  target_memory_id: string;
  relation: string;
  reason?: string;
  score?: number;
}

export interface DedupAssessment {
  decision: "merge" | "new" | "supersede" | "failed";
  target_memory_id?: string;
  target_fingerprint?: string | null;
  reassessment_required?: boolean | null;
  reassessment_reason?: string | null;
  similarity_score?: number;
  reason?: string;
  integrated_content?: string;
  failure_kind?: "request_failed" | "response_invalid";
}

export interface MemoryEvent {
  event_id: string;
  occurred_at: string;
  actor?: string;
  event_type: string;
  memory_id: string;
  previous_status?: string;
  new_status?: string;
  changes?: Record<string, unknown>;
  reason?: string;
}

export interface MemoryPersonRef {
  person_id: string;
  display_name: string;
}

export interface Memory {
  memory_id: string;
  status: MemoryStatus;
  scope?: "user" | "person";
  kind?: string;
  memory_key?: string;
  content: string;
  topics: string[];
  tags: string[];
  evidence: Evidence[];
  valid_from?: string;
  valid_until?: string;
  review_due_at?: string;
  review_policy?: ReviewPolicy;
  stability?: Stability;
  sensitivity?: string;
  extraction_confidence?: number;
  injection_mode?: InjectionMode;
  supersedes?: string;
  contradicts: string[];
  dedup_suggestions: DedupSuggestion[];
  dedup_assessment?: DedupAssessment | null;
  review_state?: CandidateReviewState | null;
  expiration_reason?: "valid_until_expired" | "review_due_at_expired" | "evidence_stale" | "unknown" | null;
  provenance?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
  reviewed_by?: string;
  reviewed_at?: string;
  people?: MemoryPersonRef[];
}

export interface RenewPayload {
  content?: string | null;
  review_due_at: string;
  valid_until?: string | null;
  reason?: string | null;
  evidence?: ManualEvidenceInput | null;
}

export interface MemoryDetail extends Memory {
  events: MemoryEvent[];
  warnings?: string[];
}

export interface ManualEvidenceInput {
  path?: string;
  quote: string;
  observed_at: string;
}

export interface MemoryCreatePayload {
  content: string;
  scope: "user" | "person";
  kind: string;
  person_ids: string[];
  topics: string[];
  tags: string[];
  evidence: ManualEvidenceInput;
  stability?: Stability;
  memory_key?: string | null;
  valid_from?: string | null;
  valid_until?: string | null;
  review_due_at?: string | null;
  review_policy: ReviewPolicy;
  injection_mode?: InjectionMode;
  sensitivity?: string;
  supersedes_memory_id?: string | null;
}

export interface MemoryListResponse {
  items: Memory[];
  total: number;
}

export interface EditPayload {
  content?: string;
  topics?: string[];
  tags?: string[];
  valid_from?: string | null;
  valid_until?: string | null;
  review_due_at?: string | null;
  review_policy?: ReviewPolicy;
  stability?: Stability;
  injection_mode?: InjectionMode;
  person_ids?: string[];
}

export interface BatchReviewRequest {
  memory_ids: string[];
  action: "approve" | "reject";
}

export interface BatchReviewResponse {
  updated: string[];
  not_found: string[];
  events: number;
}

export interface DeleteResponse {
  found: boolean;
  deleted: boolean;
  events_deleted: number;
  memory?: Memory | null;
}

export interface BatchDeleteResponse {
  deleted: string[];
  not_found: string[];
  events_deleted: number;
}

export interface BatchDeleteRequest {
  memory_ids: string[];
}

export interface MemoryOptionsResponse {
  kinds: string[];
  topics: string[];
}

export interface RenderCopilotProfileResponse {
  updated_files: string[];
}

export type ResearchStatus = "candidate" | "approved" | "rejected" | "duplicate";
export type ResearchJobStatus = "pending" | "running" | "succeeded" | "failed";
export type ResearchMode = "auto" | "internal" | "web" | "deep" | "project";

export interface ResearchJob {
  job_id: string;
  status: ResearchJobStatus;
  generated_title?: string;
  mode?: string;
  markdown?: string;
  error?: string;
  started_at?: string;
  finished_at?: string;
  project_id?: number | null;
  vault_id?: string | null;
  relative_path?: string | null;
}

export interface ResearchThemeReference {
  theme_id: string;
  theme: string;
}

export interface ResearchTheme {
  theme_id: string;
  status: ResearchStatus;
  theme: string;
  direction?: string;
  kind?: string;
  why_now?: string;
  confidence?: number;
  normalized_key: string;
  duplicate_of_theme_id?: string;
  duplicate_of_theme?: ResearchThemeReference | null;
  duplicate_reason?: string;
  related_theme_ids: string[];
  created_at?: string;
  updated_at?: string;
  reviewed_at?: string;
  reviewed_by?: string;
  latest_job?: ResearchJob | null;
  origin?: string;
  hitl_run_id?: string;
  project_id?: number | null;
}

export interface ResearchListResponse {
  items: ResearchTheme[];
  total: number;
}

export interface ResearchReviewRequest {
  action: "approve" | "reject";
  reason?: string;
}

export interface ResearchRunAcceptedResponse {
  theme: ResearchTheme;
  job: ResearchJob;
}

// Vault Search

export interface VaultSearchHitMetadata {
  collection_name?: string;
  source_path?: string;
  file_path?: string;
  relative_path?: string;
  vault_id?: string;
  vault_name?: string;
  chunk_index?: number;
  mtime?: number;
  content_hash?: string;
}

export interface VaultSearchHit {
  content: string;
  metadata: VaultSearchHitMetadata;
  score: number;
}

export interface VaultSearchResponse {
  items: VaultSearchHit[];
  total: number;
}

export interface VaultFileResponse {
  content: string;
  relative_path: string;
  vault_id?: string;
  vault_name: string;
  /** 取得時点の生バイト revision。保存時に expected_revision として送り返す。 */
  revision: string;
}

export interface VaultFileSaveRequest {
  vault_id?: string;
  path: string;
  content: string;
  expected_revision: string;
}

export interface VaultFileWriteResponse {
  vault_id: string;
  relative_path: string;
  bytes_written: number;
  revision: string;
}

export interface VaultFileListItem {
  vault_id?: string;
  relative_path: string;
  size: number;
  mtime: number;
}

export interface VaultFilesResponse {
  items: VaultFileListItem[];
  total: number;
}

export interface VaultInfo {
  vault_id: string;
  display_name: string;
  is_primary: boolean;
}

export interface VaultListResponse {
  items: VaultInfo[];
  total: number;
}

export type SummaryPeriodType = "day" | "week" | "month";

export interface SummaryPerson {
  name: string;
  note: string;
  person_id?: string | null;
  resolution_status?: string | null;
  candidate_id?: string | null;
}

export interface SummaryItem {
  summary_item_id: string;
  kind: string;
  body: string;
  display_order: number;
}

export interface SummaryProjectNote {
  project_id: number;
  display_name: string;
  note: string;
  display_order: number;
}

export interface SummaryProjectNoteInput {
  project_id: number;
  note: string;
}

export interface Project {
  project_id: number;
  normalized_name: string;
  display_name: string;
  domain: "work" | "personal";
  status: "inquiry" | "active" | "paused" | "completed" | "cancelled";
  goal?: string | null;
  description?: string | null;
  keywords: string[];
  start_date?: string | null;
  target_date?: string | null;
  completed_date?: string | null;
  project_path?: string | null;
  reference_url?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectCandidate {
  candidate_id: number;
  display_name: string;
  normalized_name: string;
  domain: "work" | "personal";
  status: "unresolved" | "resolved" | "rejected";
  goal?: string | null;
  description?: string | null;
  keywords: string[];
  start_date?: string | null;
  target_date?: string | null;
  completed_date?: string | null;
  evidence?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SummaryListItem {
  summary_id: string;
  period_type: SummaryPeriodType;
  period_key: string;
  period_start?: string | null;
  period_end?: string | null;
  generated_at?: string | null;
  summary?: string | null;
  keywords: string[];
  mood?: string | null;
  sleep_raw?: string | null;
  sleep_hours?: number | null;
  topics: string[];
  projects: string[];
  project_notes: SummaryProjectNote[];
  project_candidates?: ProjectCandidate[];
  people: SummaryPerson[];
}

export interface SummaryDetail extends SummaryListItem {
  items: SummaryItem[];
}

// --- Dashboard interfaces ---

export interface DashboardActivityLog {
  activity_id: string;
  occurred_at: string;
  start_at?: string | null;
  end_at?: string | null;
  duration_seconds?: number | null;
  app_name: string | null;
  window_title: string | null;
  summary: string | null;
  category: string | null;
  keywords: string[];
  project_id?: number | null;
  project_name?: string | null;
}

export interface TodayActivity {
  date: string;
  active_minutes: number;
  inactive_minutes: number;
  logs: DashboardActivityLog[];
}

export interface DashboardHomeResponse {
  previous_month_summary: SummaryDetail | null;
  latest_week_summary: SummaryDetail | null;
  yesterday_summary: SummaryDetail | null;
  today_activity: TodayActivity;
}

export interface BrowseDayItem {
  date: string;
  has_summary: boolean;
  summary_id: string | null;
  summary: string | null;
  topics: string[];
}

export interface DashboardBrowseResponse {
  selectable_years: string[];
  selected_year: string;
  selected_month: string | null;
  months: SummaryDetail[];
  weeks: SummaryDetail[];
  days: BrowseDayItem[];
  missing_summary_targets?: MissingSummaryTarget[];
}

export interface MissingSummaryTarget {
  period_type: SummaryPeriodType;
  period_key: string;
  period_start: string;
  period_end: string;
}

export interface SummaryGenerateRequest {
  period_type: SummaryPeriodType;
  target_date?: string;
  target_month?: string;
}

export interface DashboardDayDetailsResponse {
  date: string;
  summary: SummaryDetail | null;
  active_minutes: number;
  inactive_minutes: number;
  logs: DashboardActivityLog[];
}

export interface StatsBucket {
  key: string;
  display_label: string;
  start_date: string;
  end_date: string;
  active_minutes: number;
  inactive_minutes: number;
  daily_summary_count: number;
  topic_counts: Record<string, number>;
  keyword_counts: Record<string, number>;
}

export interface HourlyCategoryBucket {
  hour: number;
  total_log_count: number;
  category_counts: Record<string, number>;
}

export interface DashboardStatsResponse {
  granularity: "day" | "week" | "month";
  buckets: StatsBucket[];
  candidate_topics: string[];
  candidate_keywords: string[];
  activity_categories: string[];
  hourly_category_buckets: HourlyCategoryBucket[];
}

// --- Healthcare types ---

export interface HealthcareBucket {
  key: string;
  display_label: string;
  start_date: string;
  end_date: string;
  value: number | null;
  avg: number | null;
  min: number | null;
  max: number | null;
  sum: number | null;
  count: number;
}

export interface HealthcareMetricSeries {
  key: string;
  label: string;
  type: string;
  unit: string;
  aggregation: "sum" | "avg";
  latest_value: number | null;
  previous_value: number | null;
  delta_pct: number | null;
  buckets: HealthcareBucket[];
}

export interface HealthcareOverviewResponse {
  start_date: string;
  end_date: string;
  granularity: "day" | "week" | "month";
  metrics: HealthcareMetricSeries[];
}

export interface HealthcareCorrelationPoint {
  date: string;
  x: number;
  y: number;
}

export interface HealthcareCorrelationResponse {
  metric_x: string;
  metric_y: string;
  x_label: string;
  y_label: string;
  x_unit: string;
  y_unit: string;
  x_type: string;
  y_type: string;
  start_date: string;
  end_date: string;
  granularity: "day";
  n: number;
  pearson_r: number | null;
  regression_slope: number | null;
  regression_intercept: number | null;
  points: HealthcareCorrelationPoint[];
}

export interface HealthcareImportStats {
  records: number;
  workouts: number;
  activity_summaries: number;
  ecg_files: number;
  ignored_duplicates: number;
  metadata_entries: number;
  hrv_beats: number;
  records_inserted: number;
  workouts_inserted: number;
  activity_summaries_inserted: number;
}

export interface HealthcareImportResponse {
  import_id: string;
  status: "succeeded";
  source: string;
  stats: HealthcareImportStats;
}

export interface HealthcareSummaryItem {
  summary_id: string;
  period_type: "month" | "quarter" | "year";
  period_key: string;
  period_label: string;
  period_start: string;
  period_end: string;
  generated_at: string;
  provider: string;
  model: string;
  narrative: string;
  highlights: string[];
  flags: Record<string, unknown>;
}

export interface HealthcareSummaryListResponse {
  items: HealthcareSummaryItem[];
}

export interface HealthcareImportStatusResponse {
  last_import_id: string | null;
  last_finished_at: string | null;
  last_export_date: string | null;
  days_since: number | null;
  latest_record_date: string | null;
  record_count: number;
  stale_after_days: number;
  is_stale: boolean;
}

// --- Summary Edit/Delete types ---

export interface SummaryItemInput {
  kind: string;
  body: string;
  display_order: number;
}

export interface SummaryPersonInput {
  person_id: string;
  note: string;
}

export interface SummaryUpdatePayload {
  summary?: string | null;
  keywords?: string[];
  mood?: string | null;
  sleep_raw?: string | null;
  items?: SummaryItemInput[];
  topics?: string[];
  people?: SummaryPersonInput[];
  project_notes?: SummaryProjectNoteInput[];
}

export interface SummaryDeleteResponse {
  deleted: boolean;
  summary_id: string;
}

export interface EditOptionsResponse {
  topics: string[];
  item_kinds: {
    day: string[];
    week: string[];
    month: string[];
  };
}

// --- People type ---

export interface PersonAlias {
  normalized_name: string;
  display_name: string;
}

export interface Person {
  person_id: string;
  display_name: string;
  normalized_name: string;
  vault_id: string | null;
  aliases: PersonAlias[];
  summary_count: number;
}

// --- Scheduler Job Types ---

export type RecurringJobScheduleType =
  | "minutely"
  | "hourly"
  | "daily"
  | "weekly"
  | "monthly";

export type CronFieldValue = number | string | Array<number | string>;

export interface RecurringJobSchedule {
  type: RecurringJobScheduleType;
  second?: CronFieldValue;
  minute?: CronFieldValue;
  hour?: CronFieldValue;
  weekday?: CronFieldValue;
  day?: CronFieldValue;
}

export interface AgentJobSource {
  agent_id: string;
  session_id?: string | null;
  run_id?: string | null;
  registered_at?: string | null;
}

export interface WorkflowJobTarget {
  workflow_id: string;
  inputs: Record<string, unknown>;
  workflow_name?: string | null;
  published_revision_id?: string | null;
}

export interface TaskAgentJobTarget {
  prompt: string;
}

export interface DispatchInfo {
  status: string;
  scheduled_for: string;
  run_id?: string | null;
  failure_reason?: string | null;
}

export interface RecurringJob {
  id: string;
  enabled: boolean;
  schedule: RecurringJobSchedule;
  command?: string | null;
  workflow?: WorkflowJobTarget | null;
  task_agent?: TaskAgentJobTarget | null;
  is_preset: boolean;
  preset_flag?: string | null;
  preset_name?: string | null;
  next_run?: string | null;
  agent_source?: AgentJobSource | null;
  latest_dispatch?: DispatchInfo | null;
}

export interface SchedulableWorkflow {
  workflow_id: string;
  name: string;
  description?: string | null;
  revision_id: string;
  version: number;
  inputs_schema: Record<string, unknown>;
}

export interface SchedulableWorkflowListResponse {
  items: SchedulableWorkflow[];
  total: number;
}

export interface SchedulerJobConfigResponse {
  jobs: RecurringJob[];
  filepath: string;
  revision: string;
}

export interface SchedulerJobConfigUpdateResponse {
  success: boolean;
  revision: string;
}

export type RecurringJobUpdate = Pick<
  RecurringJob,
  "id" | "enabled" | "schedule" | "command" | "workflow" | "task_agent" | "agent_source"
>;

export type OneShotJobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted"
  | "dispatched";

export interface OneShotJobSummary {
  job_id: string;
  target_kind: "command" | "workflow" | "task_agent";
  command?: string | null;
  workflow_id?: string | null;
  inputs: Record<string, unknown>;
  workflow_run_id?: string | null;
  task_id?: string | null;
  run_at_utc: string;
  status: OneShotJobStatus;
  agent_id?: string | null;
  session_id?: string | null;
  run_id?: string | null;
  source: "agent" | "manual";
  source_job_id?: string | null;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  exit_code?: number | null;
  output_truncated: boolean;
  error_summary?: string | null;
}

export interface OneShotJobSegment {
  cwd?: string | null;
  args: string[];
  exit_code?: number | null;
  stdout: string;
  stderr: string;
  truncated_stdout: boolean;
  truncated_stderr: boolean;
}

export interface OneShotJobDetail extends OneShotJobSummary {
  segments: OneShotJobSegment[];
}

export interface OneShotJobListResponse {
  items: OneShotJobSummary[];
  total: number;
}

export interface JobState {
  job_id: string;
  last_check_at: string;
  consecutive_empty_count: number;
  last_processed_at: string | null;
  last_error_at: string | null;
  last_error_message: string | null;
  last_error_type: string | null;
  processed_count: number;
  skipped_count: number;
  failed_count: number;
  updated_at: string;
}

export interface CommandSegment {
  cwd?: string | null;
  args: string[];
}

export interface CommandPreviewResponse {
  segments: CommandSegment[];
  is_preset: boolean;
  preset_flag?: string | null;
  preset_name?: string | null;
}

// --- HITL types ---

export interface HitlQuestion {
  question_id: string;
  run_id: string;
  question_set_id: string;
  question_key: string;
  status: string;
  question_type: string;
  display_text: string;
  choices: any[] | null;
  answer: any | null;
  is_required: number;
  expires_at: string | null;
  answered_at: string | null;
  created_at: string;
  updated_at: string;
  sequence: number;
  title: string | null;
  prompt: string | null;
  context: unknown | null;
}

export interface HitlRun {
  run_id: string;
  handler: string;
  status: string;
  checkpoint: string | null;
  active_question_set_id: string | null;
  lease_owner: string | null;
  lease_expires_at: string | null;
  retry_count: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  title: string | null;
  description: string | null;
  display_type: string | null;
  completion_mode?: string;
  display_title: string | null;
}

export interface HitlRunDetail extends HitlRun {
  questions: HitlQuestion[];
}

export interface HitlRunListResponse {
  items: HitlRun[];
  total: number;
}

export interface HitlBatchAnswer {
  question_key: string;
  answer: unknown;
  comment?: string | null;
}

export interface HitlCompleteAnswer {
  question_key: string;
  answer: string;
  comment?: string;
}

export interface HitlCompleteRunResponse {
  success: boolean;
  status: string;
}

export interface PlannerAppleEvent {
  title: string;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
  all_day: boolean;
  source: string;
  source_ref: string;
  status: "planned" | "recorded";
  entry_id: string | null;
}

export interface PlannerAppleReminder {
  title: string;
  due_date: string | null;
  source: string;
}

export interface PlannerRecurringItem {
  title: string;
  date: string;
  category: number;
  source: string;
  rule_id: string;
  source_ref: string;
  auto_record?: boolean;
  status: "planned" | "recorded" | "skipped";
  start_time: string | null;
  end_time: string | null;
  all_day: boolean;
}

export interface TodoItem {
  id: string;
  text: string;
  checked: boolean;
}

export interface TodoSection {
  ordinal: number;
  heading: string;
  kind: "open" | "completed";
  items: TodoItem[];
}

export interface TodoView {
  vault_id: string;
  path: string;
  file_revision: string;
  sections: TodoSection[];
}

export interface TodoAddPayload {
  section_ordinal: number;
  text: string;
  file_revision: string;
}

export interface TodoEditPayload {
  expected_text: string;
  text: string;
  file_revision: string;
}

export interface TodoTogglePayload {
  expected_text: string;
  checked: boolean;
  file_revision: string;
}

export interface TodoMovePayload {
  expected_text: string;
  target_section_ordinal: number;
  file_revision: string;
}

export interface TodoDeletePayload {
  expected_text: string;
  file_revision: string;
}

export interface PlannerCategory {
  category_id: string;
  name: string;
  color: string;
  description: string | null;
  sort_order: number;
  activity_enabled: boolean;
  is_fallback: boolean;
  archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlannerCategoryCreatePayload {
  name: string;
  color?: string | null;
}

export interface PlannerCategoryUpdatePayload {
  name?: string;
  color?: string | null;
  description?: string | null;
  activity_enabled?: boolean;
  archived?: boolean;
}

export type PlannerTimeEntrySource =
  | "manual"
  | "recurring"
  | "activity"
  | "plan"
  | "apple";
export type PlannerTimeEntryStatus = "recorded" | "skipped" | "deleted";

export interface PlannerActivityCandidateConcurrentActivity {
  object?: string;
  label: string;
  state?: string;
  source?: string;
  observed_at?: string | null;
}

export interface PlannerActivityCandidateEvidence {
  screen?: {
    observed_at?: string | null;
    category?: string | null;
    category_id?: string | null;
    summary?: string | null;
    app_name?: string | null;
    window_title?: string | null;
  }[];
  pc?: {
    state_seconds?: Record<string, number>;
    top_foreground?: { label: string; seconds: number }[];
    short_switch_count?: number;
  };
  camera?: {
    observed_at?: string | null;
    frame_id?: string;
    person_present?: string | null;
    object_use?: Record<string, string>;
    in_use_objects?: string[];
  }[];
  unknown_reasons?: string[];
}

export interface PlannerActivityCandidate {
  candidate_id: string;
  date: string;
  title: string;
  category_id: string | null;
  category: string;
  category_color: string | null;
  start_at: string;
  end_at: string;
  duration_minutes: number;
  sample_count: number;
  summary: string | null;
  keywords: string[];
  status?: "known" | "unknown" | "unknown_conflict";
  confidence?: "high" | "medium" | "low";
  concurrent_activities?: PlannerActivityCandidateConcurrentActivity[];
  background_info?: { label: string; source?: string }[];
  evidence?: PlannerActivityCandidateEvidence;
}

export interface PlannerProvisionalActivity {
  segment_id: string;
  date: string;
  start_at: string;
  end_at: string;
  duration_minutes: number;
  label: string;
  app_name?: string | null;
}

export interface PlannerActivityCandidateConfirmPayload {
  title?: string;
  category_id?: string | null;
  start_at?: string;
  end_at?: string;
  note?: string | null;
}

export interface PlannerAppleEventConfirmPayload {
  source_ref: string;
  title: string;
  start_at: string;
  end_at: string;
  category_id?: string | null;
  note?: string | null;
}

export interface PlannerTimeTemplate {
  template_id: string;
  title: string;
  category_id: string | null;
  category: string | null;
  category_color: string | null;
  default_duration_min: number;
  color: string | null;
  sort_order: number;
  archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlannerTimeTemplateCreatePayload {
  title: string;
  category_id?: string | null;
  default_duration_min?: number;
  color?: string | null;
  sort_order?: number;
}

export interface PlannerTimeTemplateUpdatePayload {
  title?: string;
  category_id?: string | null;
  default_duration_min?: number;
  color?: string | null;
  sort_order?: number;
  archived?: boolean;
}

export type PlannerTimePlanStatus = "planned" | "done" | "skipped" | "expired";

export interface PlannerTimePlan {
  plan_id: string;
  plan_date: string;
  start_at: string;
  end_at: string;
  title: string;
  category_id: string | null;
  category: string | null;
  category_color: string | null;
  note: string | null;
  status: PlannerTimePlanStatus;
  record_entry_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlannerTimePlanCreatePayload {
  title: string;
  start_at: string;
  end_at: string;
  category_id?: string | null;
  note?: string | null;
}

export interface PlannerTimePlanUpdatePayload {
  title?: string;
  start_at?: string;
  end_at?: string;
  category_id?: string | null;
  note?: string | null;
}

export interface PlannerTimePlanConfirmPayload {
  title?: string;
  start_at?: string;
  end_at?: string;
  category_id?: string | null;
  note?: string | null;
}

export interface PlannerTimePlanConfirmResponse {
  plan: PlannerTimePlan;
  entry: PlannerTimeEntry;
  overlaps: PlannerTimeEntryOverlap[];
}

export interface PlannerTimeEntry {
  entry_id: string;
  entry_date: string;
  start_at: string;
  end_at: string;
  title: string;
  category_id: string | null;
  category: string | null;
  category_color: string | null;
  note: string | null;
  source: PlannerTimeEntrySource;
  source_ref: string | null;
  status: PlannerTimeEntryStatus;
  created_at: string;
  updated_at: string;
}

export interface PlannerTimeEntryOverlap {
  entry_id: string;
  title: string;
  start_at: string;
  end_at: string;
  source: string;
  status: string;
}

export interface PlannerTimeEntryMutationResponse {
  entry: PlannerTimeEntry;
  overlaps: PlannerTimeEntryOverlap[];
}

export interface PlannerTimeEntryCreatePayload {
  title: string;
  category_id?: string | null;
  start_at: string;
  end_at: string;
  note?: string | null;
}

export interface PlannerTimeEntryUpdatePayload {
  title?: string;
  category_id?: string | null;
  start_at?: string;
  end_at?: string;
  note?: string | null;
}

export interface PlannerTimeEntrySkipPayload {
  source: "recurring" | "activity";
  source_ref: string;
}

export interface PlannerTimeEntryRestoreResponse {
  entry: PlannerTimeEntry | null;
  deleted: boolean;
}

export interface PlannerDailyTotal {
  date: string;
  recorded_minutes: number;
  overlap_minutes: number;
}

export interface PlannerInboxPending {
  run_id: string;
  handler: string;
  title: string;
  kind: string;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
  due_date: string | null;
}

export type PlannerProposalStatus = "proposed" | "promoted" | "rejected" | "expired";

export interface PlannerProposal {
  proposal_id: string;
  kind: string;
  title: string;
  rationale: string;
  generation_source: string;
  status: PlannerProposalStatus;
  fingerprint: string | null;
  external_result: string | null;
  rejection_reason: string | null;
  rejection_comment: string | null;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
  due_date: string | null;
  created_at: string;
  updated_at: string;
  expired_at: string | null;
  promoted_at: string | null;
  rejected_at: string | null;
}

export interface PlannerTimelineResponse {
  categories: PlannerCategory[];
  apple_events: PlannerAppleEvent[];
  apple_reminders: PlannerAppleReminder[];
  apple_error: string | null;
  recurring_events: PlannerRecurringItem[];
  inbox_pending: PlannerInboxPending[];
  ai_proposals: PlannerProposal[];
  activity_candidates: PlannerActivityCandidate[];
  provisional_activities: PlannerProvisionalActivity[];
  time_entries: PlannerTimeEntry[];
  daily_totals: PlannerDailyTotal[];
  time_templates: PlannerTimeTemplate[];
  time_plans: PlannerTimePlan[];
}

export interface PlannerProposalListResponse {
  items: PlannerProposal[];
  total: number;
}

export interface PlannerProposalUpdatePayload {
  title?: string;
  rationale?: string;
  kind?: string;
  start_time?: string | null;
  end_time?: string | null;
  location?: string | null;
  due_date?: string | null;
}

export interface PlannerRejectPayload {
  reason?: string | null;
  comment?: string | null;
}

export interface PlannerGenerateResponse {
  generated: number;
  proposals: PlannerProposal[];
}

// --- AI Agent types ---

export interface AgentAdvancedParams {
  max_tokens?: number | null;
  reasoning?: {
    effort?: string | null;
  } | null;
}

export interface AgentPromptTemplate {
  template_id: string;
  agent_id: string;
  name: string;
  content: string;
  display_order: number;
  created_at: string;
  updated_at: string;
}

export interface Agent {
  agent_id: string;
  name: string;
  system_prompt: string;
  provider: string | null;
  model: string | null;
  tool_ids: string[];
  delegate_agent_ids?: string[];
  default_vault_ids?: string[];
  advanced_params?: AgentAdvancedParams | null;
  pinned_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentTool {
  tool_id: string;
  name: string;
  description: string;
}

export interface AgentSession {
  session_id: string;
  agent_id: string;
  title: string;
  pinned_at?: string | null;
  is_ephemeral?: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentMessageSearchResult {
  agent_id: string;
  agent_name: string;
  session_id: string;
  session_title: string;
  session_updated_at: string;
  message_id: string;
  role: "user" | "assistant";
  snippet: string;
  created_at: string;
}

export interface AgentMessageAttachment {
  name: string;
  mime_type: string;
  /** Images and outgoing payloads carry base64 bytes; extracted documents omit it. */
  data?: string;
  /** Server-side marker for extracted document attachments. */
  kind?: "image" | "document";
  format?: string;
  size?: number;
}

/** Outgoing attachment payload (always carries base64 bytes). */
export interface AgentAttachmentPayload {
  name: string;
  mime_type: string;
  data: string;
}

export interface VaultFileContextRef {
  kind: "vault_file";
  vault_id?: string;
  path: string;
}

/**
 * Explicit reference to a Notebook source passage. The server resolves the
 * membership strictly inside the session's Notebook; representation and
 * passage IDs are optional when the UI only knows the source.
 */
export interface NotebookSourceContextRef {
  kind: "notebook_source";
  notebook_source_id: string;
  representation_id?: string;
  passage_id?: string;
}

export type AgentContextRef = VaultFileContextRef | NotebookSourceContextRef;

export interface AgentMessage {
  message_id: string;
  session_id: string;
  sequence: number;
  role: "user" | "assistant";
  content: string;
  attachments?: AgentMessageAttachment[];
  context_refs?: AgentContextRef[];
  created_at: string;
}

export interface AgentToolCall {
  id: string;
  tool_name: string;
  args: Record<string, unknown>;
  result: string;
  hitl_run_id?: string | null;
  status: "succeeded" | "failed";
  error?: string | null;
  iteration: number;
  /**
   * Notebook 検索ツールが出典を構造化して返した場合の `sources[]`。
   * raw な result 文字列は UI で再解析しない。
   */
  sources?: NotebookAnswerSource[];
}

/** Reference to a media artifact recorded in ``generated_media``. */
export interface GeneratedMediaRef {
  media_type: string;
  media_id: string;
  mime_type: string;
  width?: number | null;
  height?: number | null;
  filename?: string;
  url?: string;
  download_url?: string;
}

export type AgentRunStatus =
  | "queued"
  | "running"
  | "cancelling"
  | "waiting_user"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface SlashInvocation {
  kind: "skill";
  name: string;
}

export interface SlashCandidate {
  kind: "skill" | "template";
  name: string;
  description: string;
  template_id?: string;
  content?: string;
}

export interface AgentSlashCandidatesResponse {
  candidates: SlashCandidate[];
  has_skills_tool: boolean;
}

export interface AgentRun {
  run_id: string;
  session_id: string;
  user_message_id: string;
  assistant_message_id: string | null;
  status: AgentRunStatus;
  hitl_run_id: string | null;
  slash_invocation?: SlashInvocation | null;
  used_tools: string[];
  created_hitl_run_ids: string[];
  tool_calls?: AgentToolCall[];
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
  idempotency_key?: string | null;
}

export interface AskUserAnswerItem {
  question_id: string;
  question: string;
  selected_value: string;
  selected_label: string;
  text?: string | null;
}

export interface AskUserAnswerRound {
  user_message_id: string;
  hitl_run_id: string;
  tool_call_id: string;
  items: AskUserAnswerItem[];
}

export interface AgentSessionDetailResponse {
  session: AgentSession;
  agent: Agent;
  messages: AgentMessage[];
  runs: AgentRun[];
  active_run?: AgentRun | null;
  ask_user_answer_history?: AskUserAnswerRound[];
}

export type AgentRunEventType =
  | "thinking"
  | "tool_call_detected"
  | "tool_call_start"
  | "tool_call_end"
  | "text_append"
  | "user_question"
  | "done"
  | "error"
  | "cancelled";

export interface AgentRunEvent {
  event_id: number;
  event_type: AgentRunEventType;
  payload: Record<string, unknown>;
}

export interface AgentLiveToolCall {
  /** Stable identity for the live panel; call_key takes precedence when present. */
  id: string;
  call_id?: string;
  call_key?: string;
  tool_name: string;
  args: Record<string, unknown>;
  result: string;
  hitl_run_id?: string | null;
  status: "preparing" | "running" | "succeeded" | "failed";
  error?: string | null;
  iteration: number;
  /**
   * Notebook 検索ツールが出典を構造化して返した場合の `sources[]`。
   * バックエンドが実行時に抽出して載せる。raw な result 文字列は再解析しない。
   */
  sources?: NotebookAnswerSource[];
}

export type AgentStreamEvent =
  | { type: "thinking"; iteration: number }
  | { type: "tool_call_detected"; call_key: string; tool_name: string; iteration: number }
  | { type: "tool_call_start"; call_id: string; call_key?: string; tool_name: string; args: Record<string, unknown>; iteration: number }
  | { type: "tool_call_end"; call_id: string; call_key?: string; tool_name: string; status: "succeeded" | "failed"; result: string; hitl_run_id?: string | null; error?: string | null; iteration: number; sources?: NotebookAnswerSource[] }
  | { type: "text"; delta: string }
  | { type: "user_question"; hitl_run_id: string; question_set_id: string; questions: QuestionItem[] }
  | { type: "done"; message: AgentMessage; run: AgentRun; hitl_run_ids: string[]; tool_calls?: AgentToolCall[]; session_title?: string }
  | { type: "error"; error: string; run_id?: string };

// --- Task Agent types ---

export type TaskAgentApprovalPolicy = "auto" | "plan_required";

export interface TaskAgentTask {
  task_id: string;
  prompt_text: string;
  status: string;
  origin?: string;
  current_plan_id: string | null;
  worker_instance_id: string | null;
  active_child_kind: string | null;
  active_child_run_id: string | null;
  result_summary: string | null;
  error_summary: string | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface TaskAgentPlan {
  plan_id: string;
  task_id: string;
  version: number;
  plan: Record<string, unknown>;
  approval_policy_snapshot: Record<string, unknown>;
  status: string;
  rejection_reason: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface TaskAgentEvent {
  event_id: number;
  task_id: string;
  seq: number;
  event_type: string;
  payload: Record<string, any>;
  created_at: string;
}

export interface TaskAgentTaskDetail {
  task: TaskAgentTask;
  plans: TaskAgentPlan[];
  events: TaskAgentEvent[];
}

export interface TaskAgentListResponse {
  items: TaskAgentTask[];
  total: number;
}

export interface TaskAgentCreateRequest {
  prompt_text: string;
}

export interface TaskAgentCapability {
  capability_key: string;
  adapter_kind: string;
  enabled: boolean;
  approval_policy: TaskAgentApprovalPolicy;
  updated_at: string;
}

export type TaskAgentCapabilityUpdate =
  | { enabled: boolean; approval_policy?: TaskAgentApprovalPolicy }
  | { enabled?: boolean; approval_policy: TaskAgentApprovalPolicy };

export interface TaskAgentTargetOption {
  project_id: number;
  name: string;
  git_root: string;
  keywords: string[];
}

export interface TaskAgentTargetOptionsResponse {
  items: TaskAgentTargetOption[];
}

export type TaskAgentProjectResolutionBody =
  | { kind: "project"; project_id: number }
  | { kind: "general" };

export interface TaskAgentProjectResolution {
  kind: "project" | "general";
  project_id: number | null;
  display_name: string;
  confidence: number | null;
  rationale: string;
  source: "inferred" | "user";
}


// --- Workflow --------------------------------------------------------------

/**
 * UI-facing normalized JSON Schema field.
 *
 * Produced by the backend (`tasks/capability_schemas.ui_input_schema`): the
 * v1 subset plus Pydantic-derived constructs flattened for form rendering.
 * ``x-unsupported`` marks a branch the renderer cannot express, so the caller
 * falls back to a raw JSON editor.
 */
export interface WorkflowSchemaField {
  type?: string;
  nullable?: boolean;
  enum?: unknown[];
  description?: string;
  title?: string;
  default?: unknown;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  minItems?: number;
  maxItems?: number;
  pattern?: string;
  format?: string;
  properties?: Record<string, WorkflowSchemaField>;
  required?: string[];
  items?: WorkflowSchemaField;
  additionalProperties?: boolean | WorkflowSchemaField;
  "x-unsupported"?: boolean;
  /** Backend UI widget hint (e.g. ``vault_path`` / ``project`` / ``date``). */
  "x-ui"?: string;
  /** Source value kinds the backend accepts at this input field. */
  "x-accepted-value-kinds"?: string[];
}

export interface WorkflowCapabilityRecord {
  capability_key: string;
  label: string;
  description: string;
  enabled: boolean;
  approval_policy: string;
  read_only: boolean;
  workflow_only: boolean;
  inputs_schema?: WorkflowSchemaField | null;
  target_schema?: WorkflowSchemaField | null;
  output_schema?: WorkflowSchemaField | null;
  /** Code-owned output contract class. */
  output_contract_class?: "structured" | "receipt" | "mixed" | "opaque";
  /** Declared receipt/narrative field contracts for mixed capabilities. */
  output_field_contracts?: Record<
    string,
    { value_kind: string; allowed_uses: string[] }
  > | null;
  /** ``strict_fields`` for structured, ``forbidden`` otherwise. */
  output_reference_policy?: "strict_fields" | "forbidden";
  /** True when ``fail_on_output_mismatch: true`` may be set. */
  strict_allowed?: boolean;
}

export interface WorkflowCapabilityListResponse {
  items: WorkflowCapabilityRecord[];
}

export type WorkflowNodeType =
  | "capability"
  | "agent"
  | "llm"
  | "loop"
  | "terminal"
  | "loop_result"
  | "text_template";

/** One value-pipeline step attached to a typed reference. */
export interface WorkflowPipeOp {
  op: string;
  args?: Record<string, unknown>;
}

/** ``{"$ref": "<path>"}`` with an optional value pipeline. */
export interface WorkflowReferenceValue {
  $ref: string;
  pipe?: WorkflowPipeOp[];
}

export interface WorkflowUIPosition {
  x: number;
  y: number;
}

export interface WorkflowNode {
  node_id: string;
  node_type: WorkflowNodeType;
  label?: string | null;
  config: Record<string, unknown>;
  parent_loop_node_id?: string | null;
  ui_position?: WorkflowUIPosition | null;
}

export interface WorkflowEdge {
  edge_id: string;
  source_node_id: string;
  target_node_id: string;
  edge_kind: "normal" | "error";
  condition: Record<string, unknown> | null;
  order_index: number;
}

export interface WorkflowRevision {
  revision_id: string;
  workflow_id: string;
  version: number;
  status: "draft" | "published" | "superseded";
  inputs_schema: Record<string, unknown>;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  created_at: string;
  updated_at: string;
}

export type WorkflowRunStatus =
  | "queued"
  | "waiting_approval"
  | "running"
  | "waiting_hitl"
  | "waiting_attention"
  | "cancelling"
  | "interrupted"
  | "completed"
  | "incomplete"
  | "failed"
  | "cancelled";

export type WorkflowNodeStatus =
  | "pending"
  | "running"
  | "waiting_hitl"
  | "succeeded"
  | "skipped"
  | "failed"
  | "needs_attention"
  | "cancelled";

export type WorkflowCancelOutcome = "cancelled" | "completed" | "unknown";

export interface WorkflowRunNode {
  run_id: string;
  node_id: string;
  activation_id: string;
  attempt: number;
  status: WorkflowNodeStatus;
  inputs_json?: string | null;
  output_json?: string | null;
  output_summary?: string | null;
  error_summary?: string | null;
  bridge_task_id?: string | null;
  child_kind?: string | null;
  child_run_id?: string | null;
  hitl_run_id?: string | null;
  effects?: string[] | null;
  cancel_outcome?: WorkflowCancelOutcome | null;
  attention_reason?: string | null;
  /** Present for Agent child nodes in the Run detail response. */
  child_run?: {
    run_id: string;
    status?: string | null;
    tool_calls: { tool_name: string; count: number }[];
    /** LLM calls explicitly attributed to this Agent Run (30-day retention). */
    llm_calls: {
      call_id: string;
      provider?: string | null;
      model?: string | null;
      status: string;
      started_at: string;
      finished_at?: string | null;
    }[];
  } | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface WorkflowEvent {
  event_id: string;
  run_id: string;
  seq: number;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface WorkflowRun {
  run_id: string;
  workflow_id: string;
  revision_id: string;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  graph_snapshot?: {
    inputs_schema?: Record<string, unknown>;
    nodes?: WorkflowNode[];
    edges?: WorkflowEdge[];
  } | null;
  source_run_id?: string | null;
  result_summary?: string | null;
  error_summary?: string | null;
  created_at: string;
  updated_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  nodes?: WorkflowRunNode[];
  events?: WorkflowEvent[];
}

export interface WorkflowSummary {
  workflow_id: string;
  name: string;
  description: string;
  skip_approval: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDetail extends WorkflowSummary {
  revisions?: WorkflowRevision[];
  runs?: WorkflowRun[];
  revision?: WorkflowRevision;
}

export interface WorkflowListResponse {
  items: WorkflowSummary[];
  total: number;
}

export interface WorkflowValidationResponse {
  valid: boolean;
  errors: string[];
  warnings?: string[];
}

export interface TextTemplatePreviewResponse {
  ok: boolean;
  rendered: string | null;
  errors: string[];
}

export interface WorkflowTemplate {
  template_key: string;
  name: string;
  description: string;
}

export interface WorkflowTemplateListResponse {
  items: WorkflowTemplate[];
}

export type WorkflowDefinitionFormat = "json" | "yaml";

export interface WorkflowUserTemplate {
  template_id: string;
  name: string;
  description: string;
  source_workflow_id?: string | null;
  source_revision_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowUserTemplateDetail extends WorkflowUserTemplate {
  definition: Record<string, unknown>;
}

export interface WorkflowUserTemplateListResponse {
  items: WorkflowUserTemplate[];
}

export interface WorkflowImportResponse {
  workflow: WorkflowDetail;
  revision: WorkflowRevision;
  validation_errors: string[];
}

export interface NodeAnalysis {
  node_id: string;
  node_type: string;
  label: string;
  effects: string;
  requires_approval: boolean;
  requires_approval_reason: string;
}

export interface GraphIssue {
  code: string;
  message: string;
}

export interface DesignerComposeResponse {
  package: Record<string, unknown> | null;
  summary: string | null;
  assumptions: string[];
  node_analysis: NodeAnalysis[];
  structural_errors: GraphIssue[];
  validation_issues: GraphIssue[];
}

export type NotificationCategory = "action_required" | "failure" | "reminder";

export interface NotificationSettings {
  web_push_enabled: boolean;
  line_enabled: boolean;
  ntfy_enabled: boolean;
  web_push_action_required: boolean;
  web_push_failure: boolean;
  line_action_required: boolean;
  line_failure: boolean;
  ntfy_action_required: boolean;
  ntfy_failure: boolean;
  web_push_reminder: boolean;
  line_reminder: boolean;
  ntfy_reminder: boolean;
  updated_at: string;
}

export interface NotificationSettingsResponse extends NotificationSettings {
  ntfy_configured: boolean;
}

export interface NotificationSettingsUpdate {
  web_push_enabled?: boolean;
  line_enabled?: boolean;
  ntfy_enabled?: boolean;
  web_push_action_required?: boolean;
  web_push_failure?: boolean;
  line_action_required?: boolean;
  line_failure?: boolean;
  ntfy_action_required?: boolean;
  ntfy_failure?: boolean;
  web_push_reminder?: boolean;
  line_reminder?: boolean;
  ntfy_reminder?: boolean;
}

export interface VapidPublicKeyResponse {
  vapid_public_key: string;
}

export interface WebPushSubscriptionMetadata {
  subscription_id: string;
  endpoint_domain: string;
  user_agent?: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface SttStatus {
  enabled: boolean;
  provider: string;
  max_upload_bytes: number;
  max_duration_seconds: number;
}

export interface NewsSourceOption {
  source_id: number;
  name: string;
}

export type NewsMarkStatus = "candidate" | "selected";
export type NewsSourceSyncStatus = "ok" | "skipped" | "failed";

export interface NewsMark {
  status: NewsMarkStatus;
  note: string | null;
  marked_at: string;
  updated_at: string;
}

export interface NewsMarkSetResult extends NewsMark {
  source_sync: NewsSourceSyncStatus;
}

export interface NewsMarkDeleteResult {
  deleted: boolean;
  source_sync: NewsSourceSyncStatus;
}

export interface NewsArticle {
  id: string;
  source_id: number | null;
  source_name: string | null;
  title: string;
  summary: string | null;
  long_summary: string | null;
  category: string | null;
  tags: string[];
  score: number;
  url: string | null;
  published_at: string | null;
  created_at: string | null;
  mark: NewsMark | null;
}

export interface NewsListResponse {
  items: NewsArticle[];
  total: number;
  limit: number;
  offset: number;
  sources: NewsSourceOption[];
  categories: string[];
  tags: string[];
}

export interface NewsListParams {
  source_id?: number[];
  category?: string[];
  tag?: string[];
  min_score?: number;
  from_date?: string;
  to_date?: string;
  q?: string;
  mark?: "any" | "selected" | "none";
  limit?: number;
  offset?: number;
}

export interface NewsMarkUpdatePayload {
  status: NewsMarkStatus;
  note?: string | null;
}

export interface TrendOssRepo {
  id: string;
  rank: number;
  full_name: string;
  owner: string | null;
  repo: string | null;
  description: string | null;
  stars: number | null;
  summary: string | null;
  long_summary: string | null;
  tags: string[];
  url: string | null;
  first_seen: string | null;
  published_at: string | null;
  is_new: boolean;
}

export interface TrendOssListResponse {
  items: TrendOssRepo[];
  total: number;
  limit: number;
  fetched_at: string | null;
  tags: string[];
}

export interface TrendOssParams {
  q?: string;
  tag?: string[];
  limit?: number;
}

export interface TrendKeywordArticle {
  id: string;
  title: string;
  summary: string | null;
  source_name: string | null;
  score: number;
  url: string | null;
  published_at: string | null;
  created_at: string | null;
}

export interface TrendKeyword {
  tag: string;
  display?: string | null;
  concept_key?: string | null;
  label?: "NEW" | "RISING" | "RESURGENT" | "RECURRING" | null;
  first_seen?: string | null;
  velocity: number;
  recent_count: number;
  baseline_count: number;
  is_new: boolean;
  article_total: number;
  articles: TrendKeywordArticle[];
}

export interface TrendKeywordWindow {
  recent_days: number;
  baseline_days: number;
  min_recent: number;
}

export interface TrendKeywordListResponse {
  items: TrendKeyword[];
  total: number;
  limit: number;
  window: TrendKeywordWindow;
}

export interface TrendKeywordParams {
  q?: string;
  recent_days?: number;
  baseline_days?: number;
  min_recent?: number;
  limit?: number;
}
