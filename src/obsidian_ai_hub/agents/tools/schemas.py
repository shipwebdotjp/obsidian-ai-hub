"""Pydantic input schemas and shared constants for built-in agent tools."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ALLOWED_MEMORY_KINDS = (
    "preference",
    "decision_policy",
    "fact",
    "commitment",
    "pattern",
    "episode",
)


_MEMORY_KEY_PATTERN = r"^[a-z0-9-]{1,64}$"


class VaultReadFileInput(BaseModel):
    relative_path: str = Field(
        description="Path to the markdown file relative to the Vault root (e.g. 'notes/daily.md')."
    )
    vault_id: Optional[str] = Field(
        default=None,
        description="Vault ID to read from (e.g. 'main', 'blog', 'ai'). When omitted, the primary Vault is used.",
    )


class VaultSearchInput(BaseModel):
    query: str = Field(description="Search query text.")
    k: int = Field(default=10, description="Maximum number of hits to return.")
    search_mode: str = Field(
        default="hybrid",
        description="Search mode: 'hybrid', 'similarity', or 'keyword'.",
    )
    additional_vault_ids: Optional[List[str]] = Field(
        default=None,
        description="Extra Vault IDs to search for this call only, in addition to the agent's default Vaults. Never stored.",
    )


class VaultWriteFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relative_path: str = Field(
        description="Path to the file relative to the Vault root (e.g. 'notes/daily.md'). Absolute paths and '..' are rejected; the resolved path must stay inside the Vault."
    )
    content: str = Field(
        description="UTF-8 text content to write to the file."
    )
    overwrite: bool = Field(
        default=False,
        description="Must be explicitly set to true to overwrite an existing file. When false (default), writing to an existing path fails instead of overwriting.",
    )
    vault_id: Optional[str] = Field(
        default=None,
        description="Vault ID to write to (e.g. 'blog', 'ai'). When omitted, the primary Vault is used. Generic writes to 'main' are always refused.",
    )


class ImageGenerateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        description="Text prompt describing the image to generate. Be specific about subject, style, composition, and mood."
    )
    size: Optional[Literal["1024x1024", "1536x1024", "1024x1536", "auto"]] = Field(
        default=None,
        description="Output image size. When omitted, the configured image_generation.default_size is used (smallest allowed is 1024x1024); use 1536x1024 for landscape and 1024x1536 for portrait.",
    )
    quality: Optional[Literal["low", "medium", "high", "auto"]] = Field(
        default=None,
        description="Rendering quality. When omitted, the configured image_generation.default_quality is used. Ignored for LLM-driven calls when image_generation.lock_llm_quality is enabled.",
    )
    output_format: Literal["png", "jpeg", "webp"] = Field(
        default="png", description="Image file format."
    )
    count: int = Field(
        default=1,
        ge=1,
        description="Number of images to generate. Each image is saved separately; the upper bound is the configured image_generation.max_count.",
    )
    background: Optional[Literal["opaque", "transparent", "auto"]] = Field(
        default=None,
        description="Optional background handling. Use 'transparent' only when the model supports it.",
    )


class ImageEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        description="Instruction describing how to edit the source image. Be specific about the desired change."
    )
    use_current_attachment: bool = Field(
        default=False,
        description="Edit the image the user attached in the current conversation turn. Only valid in an Agent chat; exactly one source mode is required.",
    )
    source_media_id: Optional[str] = Field(
        default=None,
        description="Media id of an existing image (generated/uploaded/imported) to edit. Exactly one source mode is required.",
    )
    source_path: Optional[str] = Field(
        default=None,
        description="Path to an input image readable by the server (Vault / media output dir / configured input dir). Relative paths resolve under the input dir. Exactly one source mode is required.",
    )
    mask_media_id: Optional[str] = Field(
        default=None, description="Optional mask image (media id) marking the region to edit."
    )
    mask_path: Optional[str] = Field(
        default=None, description="Optional mask image (path) marking the region to edit."
    )
    size: Optional[Literal["1024x1024", "1536x1024", "1024x1536", "auto"]] = Field(
        default=None,
        description="Output image size. When omitted, the configured image_generation.default_size is used.",
    )
    quality: Optional[Literal["low", "medium", "high", "auto"]] = Field(
        default=None,
        description="Rendering quality. When omitted, the configured image_generation.default_quality is used. Ignored for LLM-driven calls when image_generation.lock_llm_quality is enabled.",
    )
    output_format: Literal["png", "jpeg", "webp"] = Field(
        default="png", description="Output image file format."
    )
    input_fidelity: Optional[Literal["low", "high"]] = Field(
        default=None,
        description="How closely to preserve the source image details, when the model supports it.",
    )
    background: Optional[Literal["opaque", "transparent", "auto"]] = Field(
        default=None, description="Optional background handling for the result."
    )
    count: int = Field(
        default=1,
        ge=1,
        description="Number of edited images to generate. Upper bound is image_generation.max_count.",
    )

    @model_validator(mode="after")
    def _validate_source_and_mask(self) -> "ImageEditInput":
        sources = [
            bool(self.use_current_attachment),
            bool(self.source_media_id),
            bool(self.source_path),
        ]
        if sum(sources) != 1:
            raise ValueError(
                "Exactly one of use_current_attachment / source_media_id / "
                "source_path is required."
            )
        if self.mask_media_id and self.mask_path:
            raise ValueError("Specify at most one of mask_media_id / mask_path.")
        return self


class CalendarReadInput(BaseModel):
    start_date: str = Field(
        description="Start date in YYYY-MM-DD format (e.g. '2026-08-25'). Use the current date from system context to resolve relative dates like 'today'."
    )
    end_date: str = Field(
        description="End date in YYYY-MM-DD format (e.g. '2026-08-26'). Use the current date from system context."
    )
    calendar_name: Optional[str] = Field(
        default=None, description="Optional target calendar name."
    )


class RemindersReadInput(BaseModel):
    start_date: str = Field(
        description="Start date in YYYY-MM-DD format (e.g. '2026-08-25'). Use the current date from system context to resolve relative dates like 'today'."
    )
    end_date: str = Field(
        description="End date in YYYY-MM-DD format (e.g. '2026-08-26'). Use the current date from system context."
    )


class CalendarCreateProposalInput(BaseModel):
    title: str = Field(description="Title of the calendar event.")
    start_time: str = Field(
        description="Start time in ISO format (e.g. '2026-08-25T10:00:00+09:00')."
    )
    end_time: Optional[str] = Field(
        default=None,
        description="End time in ISO format (e.g. '2026-08-25T11:00:00+09:00').",
    )
    location: Optional[str] = Field(default=None, description="Event location.")
    content: Optional[str] = Field(
        default=None,
        description="Detailed background, notes, or rationale for the event.",
    )


class ReminderCreateProposalInput(BaseModel):
    title: str = Field(description="Title of the reminder.")
    due_date: Optional[str] = Field(
        default=None,
        description="Due date in ISO format or YYYY-MM-DD (e.g. '2026-08-25').",
    )
    content: Optional[str] = Field(
        default=None,
        description="Detailed background, notes, or rationale for the reminder.",
    )


class TodoListInput(BaseModel):
    """No arguments: the configured ToDo note is the only target."""

    model_config = ConfigDict(extra="forbid")


class TodoAddInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_ordinal: int = Field(
        description="Target section ordinal from todo_list (open or completed)."
    )
    text: str = Field(
        description=(
            "One-line task text. Newlines are rejected; it is normalized to "
            "'- [ ] text' in open sections and '- [x] text' in completed sections."
        )
    )
    file_revision: str = Field(
        description="file_revision returned by the latest todo_list."
    )


class TodoToggleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(description="item_id from todo_list (section_ordinal:item_ordinal).")
    expected_text: str = Field(
        description="The item's current text; a mismatch stops without writing."
    )
    checked: bool = Field(
        description="True moves the item to the completed section, false back to the first open section."
    )
    file_revision: str = Field(
        description="file_revision returned by the latest todo_list."
    )


class TodoEditProposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(description="item_id from todo_list.")
    expected_text: str = Field(
        description="The item's current text; a mismatch stops the proposal."
    )
    new_text: str = Field(description="Replacement one-line text.")
    file_revision: str = Field(
        description="file_revision returned by the latest todo_list."
    )


class MemorySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        description="検索クエリ。ユーザーの嗜好や事実に関するキーワードを日本語で要約（例: '返信の文体の好み'）。"
    )
    kind: Optional[Literal[
        "preference",
        "decision_policy",
        "fact",
        "commitment",
        "pattern",
        "episode",
    ]] = Field(
        default=None,
        description="絞り込み: preference|decision_policy|fact|commitment|pattern|episode のいずれか。",
    )
    limit: int = Field(
        default=5,
        ge=1,
        le=10,
        description="最大返却件数 (1-10)。省略時は5。",
    )


class NotebookSearchSourcesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=1,
        description="Notebook内の資料から探したい内容（自然文・キーワード）。",
    )
    k: int = Field(
        default=5,
        ge=1,
        le=10,
        description="最大返却件数 (1-10)。省略時は5。検索範囲はNotebook側で固定されます。",
    )

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query must not be blank")
        return stripped


class LineSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Optional[str] = Field(
        default=None,
        description="本文の部分一致キーワード。人物や部屋だけを指定する場合は省略可。",
    )
    person_id: Optional[str] = Field(
        default=None,
        description="この人物が確定対応している部屋に絞り込む（people_search / people_get の person_id）。",
    )
    room: Optional[str] = Field(
        default=None,
        description="部屋のキーまたは表示名の部分一致。",
    )
    since: Optional[str] = Field(
        default=None, description="この日以降（YYYY-MM-DD）。"
    )
    until: Optional[str] = Field(
        default=None, description="この日以前（YYYY-MM-DD）。"
    )
    limit: int = Field(
        default=10, ge=1, le=20, description="最大返却件数 (1-20)。省略時は10。"
    )
    include_deleted: bool = Field(
        default=False,
        description="送信取り消し・削除済みの発言も含める。通常は false。",
    )


class LineContextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_ref: str = Field(
        description="line_search が返した message_ref。"
    )
    before: int = Field(default=10, ge=0, le=15, description="前の件数 (0-15)。")
    after: int = Field(default=10, ge=0, le=15, description="後の件数 (0-15)。")


class MemoryProposeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(
        description="記憶する内容本文。日本語で1文、具体的かつ検証可能に（例: '朝会では結論から先に述べる簡潔な報告を好む'）。推測は不可。"
    )
    kind: Literal[
        "preference",
        "decision_policy",
        "fact",
        "commitment",
        "pattern",
        "episode",
    ] = Field(
        description="種別: preference|decision_policy|fact|commitment|pattern|episode のいずれか。"
    )
    memory_key: Optional[str] = Field(
        default=None,
        pattern=_MEMORY_KEY_PATTERN,
        description="任意の技術的キー（英数字とハイフンのみ、1-64文字）。省略時は空文字で保存。日本語の translit は行わない。",
    )
    topics: Optional[List[str]] = Field(
        default=None,
        description="既存トピック候補からのみ。なければ省略。例: ['ソフトウェア開発']",
    )
    tags: Optional[List[str]] = Field(
        default=None,
        description="任意のタグ配列。省略可。",
    )
    evidence_quote: Optional[str] = Field(
        default=None,
        description="現在のユーザ発話からの引用。省略可。サーバが検証し、不一致なら発話全体を根拠として保存する。",
    )
    rationale: Optional[str] = Field(
        default=None,
        description="なぜ記憶すべきかの簡潔な理由。レビュー画面の provenance に保存される。",
    )


class PlannerAddTimeEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(
        description="記録のタイトル（1-200文字）。例: '開発'。"
    )
    start_at: str = Field(
        description="開始日時（ISO 8601、JSTの+09:00付き）。例: '2026-11-24T09:00:00+09:00'。"
    )
    end_at: str = Field(
        description="終了日時（ISO 8601、JSTの+09:00付き）。開始より後、5分以上24時間以内。終了は現在時刻+5分以内まで。"
    )
    category_id: Optional[str] = Field(
        default=None,
        description=(
            "カテゴリID（例: 'c10'）またはカテゴリ名（例: '食事'）。"
            "planner_list_categories の一覧から最も近いものを選ぶ。"
            "該当がなければ省略する。"
        ),
    )
    note: Optional[str] = Field(
        default=None,
        description="任意のメモ（最大2000文字）。",
    )


class PlannerListCategoriesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PeopleSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        description="検索クエリ。人物名または別名の一部（例: '山田', 'ヤマダ'）。正規化後に部分一致で検索する。",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="最大返却件数 (1-20)。省略時は10。",
    )


class PersonGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person_id: str = Field(
        description="人物ID（例: 'peo_xxx'）。people_search の結果の person_id を指定する。",
    )


class PeopleRelationsWalkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person_id: str = Field(
        description="起点人物ID（例: 'peo_xxx'）。people_search の結果の person_id を指定する。",
    )
    max_hops: int = Field(
        default=2,
        ge=1,
        le=3,
        strict=True,
        description="探索する最大ホップ数 (1-3)。省略時は2。",
    )
    relation_type_slugs: Optional[List[str]] = Field(
        default=None,
        description="辿るリレーション種別スラッグの絞り込み（例: ['parent-child', 'friend']）。省略時は全種別。",
    )
    statuses: Optional[List[Literal["active", "ended", "upcoming", "undated"]]] = Field(
        default=None,
        description="期間ステータスの絞り込み。省略時は全ステータス。",
    )
    direction: Literal["both", "outgoing", "incoming"] = Field(
        default="both",
        description="辺を辿る向き。outgoing=subject→object、incoming=object→subject、both=無向（既定）。",
    )
    max_nodes: int = Field(
        default=50,
        ge=1,
        le=50,
        strict=True,
        description="返却する最大ノード数 (1-50)。省略時は50。",
    )
    max_edges: int = Field(
        default=200,
        ge=1,
        le=200,
        strict=True,
        description="返却する最大辺数 (1-200)。省略時は200。",
    )


class ProjectSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        default="",
        description="検索クエリ。プロジェクト名の一部（例: 'AI Hub'）。空文字で全件取得。部分一致で検索する。",
    )
    domain: Optional[Literal["work", "personal"]] = Field(
        default=None,
        description="絞り込み: work|personal のいずれか。省略時は全ドメイン。",
    )
    status: Optional[Literal[
        "inquiry",
        "active",
        "paused",
        "completed",
        "cancelled",
    ]] = Field(
        default=None,
        description="絞り込み: inquiry|active|paused|completed|cancelled のいずれか。省略時は全ステータス。",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        strict=True,
        description="最大返却件数 (1-20)。省略時は10。",
    )


class ProjectGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int = Field(
        strict=True,
        description="プロジェクトID（例: 1）。project_search の結果の project_id を指定する。",
    )


class RunShellInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(
        description="実行するシェルコマンド文字列。",
    )


class RegisterOneShotJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(
        description="一度だけ実行するコマンド。'cd <path> && ...' 形式と複数セグメントの順次実行に対応し、シェルは使わない。",
    )
    run_at: Optional[str] = Field(
        default=None,
        description="実行予定日時（ISO 8601）。省略時は次回job_runner起動時に実行。タイムゾーンなしはJSTとして解釈し、過去日時は即時扱い。",
    )


class RegisterRecurringJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(
        description="登録する定期ジョブの一意なID。既存ID（手動作成・他Agent所有を含む）とは重複できない。",
    )
    command: str = Field(
        description="定期実行するコマンド。'cd <path> && ...' 形式と複数セグメントの順次実行に対応し、シェルは使わない。",
    )
    schedule: Dict[str, int | str | list[int | str]] = Field(
        description=(
            "実行スケジュール。{'type': 'minutely'|'hourly'|'daily'|'weekly'|'monthly'} を必須とし、"
            "秒/分/時/曜日/日を second/minute/hour/weekday/day で指定する。"
            "値は数値、'*/5'・'8-18/2'・'0,30' のようなcron風文字列、またはその配列。"
            "許可キー・範囲・既定値の意味検証はサーバー側で行う。"
        ),
    )


class SetRecurringJobEnabledInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(
        description="有効／無効を切り替える定期ジョブのID。自身が登録し、その後人間に編集されていないジョブのみ操作できる。",
    )
    enabled: bool = Field(
        description="true で有効化、false で無効化。無効化は以後のrunner cycleのみ止め、実行中のcycleは取り消さない。",
    )


class ListPublishedWorkflowsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterOneShotWorkflowJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(
        description="実行する公開 Workflow のID。最新の公開済み Revision が発火時に使われる。",
    )
    inputs: Dict[str, Any] = Field(
        default_factory=dict,
        description="Workflow の inputs_schema に適合する固定入力。秘密値を含めない。",
    )
    run_at: Optional[str] = Field(
        default=None,
        description="実行予定日時（ISO 8601）。省略時は次回job_runner起動時にRunを作成。タイムゾーンなしはJSTとして解釈し、過去日時は即時扱い。",
    )


class RegisterRecurringWorkflowJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(
        description="登録する定期ジョブの一意なID。既存ID（手動作成・他Agent所有を含む）とは重複できない。",
    )
    workflow_id: str = Field(
        description="発火するたびに最新の公開済み Revision を実行する公開 Workflow のID。",
    )
    inputs: Dict[str, Any] = Field(
        default_factory=dict,
        description="Workflow の inputs_schema に適合する固定入力。秘密値を含めない。",
    )
    schedule: Dict[str, int | str | list[int | str]] = Field(
        description=(
            "実行スケジュール。{'type': 'minutely'|'hourly'|'daily'|'weekly'|'monthly'} を必須とし、"
            "秒/分/時/曜日/日を second/minute/hour/weekday/day で指定する。"
            "値は数値、'*/5'・'8-18/2'・'0,30' のようなcron風文字列、またはその配列。"
            "許可キー・範囲・既定値の意味検証はサーバー側で行う。"
        ),
    )


class AgentDelegateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(
        description="委譲先のエージェントID（例: 'agent_xxx'）。編集画面で許可された委譲先のみ指定可能。"
    )
    task: str = Field(
        description="子エージェントに実行させる具体的なタスク内容。必要な文脈を要約して指定してください。"
    )


class ResearchContextSnapshotInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchThemeHistorySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Optional[str] = Field(
        default=None,
        description="検索キーワード（テーマ・方向性・理由など）。部分一致検索。",
    )
    status: Optional[Literal["candidate", "approved", "rejected", "duplicate"]] = Field(
        default=None,
        description="テーマ状態での絞り込み: candidate, approved, rejected, duplicate。",
    )
    feedback_decision: Optional[Literal["approved", "rejected"]] = Field(
        default=None,
        description="HITLフィードバック決定での絞り込み: approved, rejected。",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        strict=True,
        description="最大返却件数 (1-20)。既定: 10。",
    )


class ActivitySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Optional[str] = Field(
        default=None,
        description="要約やキーワードの部分一致検索。",
    )
    start_date: Optional[str] = Field(
        default=None,
        description="開始日 (YYYY-MM-DD)。",
    )
    end_date: Optional[str] = Field(
        default=None,
        description="終了日 (YYYY-MM-DD)。",
    )
    category: Optional[str] = Field(
        default=None,
        description="カテゴリ名で絞り込み。",
    )
    project_id: Optional[int] = Field(
        default=None,
        strict=True,
        description="プロジェクトIDで絞り込み。",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        strict=True,
        description="最大返却件数 (1-20)。既定: 10。",
    )


class ContextTimelineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Optional[str] = Field(
        default=None,
        description="対象日 (YYYY-MM-DD)。省略時は今日。around と排他。",
    )
    around: Optional[str] = Field(
        default=None,
        description="ISO 8601 日時。指定時はその前後のスナップショット。date と排他。",
    )
    before_minutes: int = Field(
        default=60,
        ge=1,
        le=240,
        strict=True,
        description="around 指定時の遡り幅 (1-240)。既定: 60。",
    )
    max_items: int = Field(
        default=30,
        ge=1,
        le=30,
        strict=True,
        description="最大返却件数 (1-30)。既定: 30。",
    )

    @model_validator(mode="after")
    def _validate_date_around(self) -> "ContextTimelineInput":
        # Tool-call payloads may carry "" for unset optional strings; the
        # tool body branches on ``around is not None``, so normalize here.
        if isinstance(self.date, str):
            self.date = self.date.strip() or None
        if isinstance(self.around, str):
            self.around = self.around.strip() or None
        if self.date and self.around:
            raise ValueError("date と around は同時に指定できません。")
        return self


class PeriodicNoteReadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_type: Literal["day", "week"] = Field(
        description="ノートの期間種別: 'day' (Daily Note) または 'week' (Weekly Note)。",
    )
    reference_date: str = Field(
        description="基準日 (YYYY-MM-DD)。例: '2026-09-15'。",
    )


class AgentConversationSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=1,
        description="検索キーワード（必須）。メッセージ本文から部分一致検索。",
    )
    start_date: Optional[str] = Field(
        default=None,
        description="開始日時/日付での絞り込み。",
    )
    end_date: Optional[str] = Field(
        default=None,
        description="終了日時/日付での絞り込み。",
    )
    agent_id: Optional[str] = Field(
        default=None,
        description="エージェントIDで絞り込み。",
    )
    limit: int = Field(
        default=5,
        ge=1,
        le=10,
        strict=True,
        description="最大返却件数 (1-10)。既定: 5。",
    )


class SummarySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: str = Field(
        description="開始日 (YYYY-MM-DD)。必須。"
    )
    end_date: str = Field(
        description="終了日 (YYYY-MM-DD)。必須。"
    )
    query: Optional[str] = Field(
        default=None,
        description="検索クエリ（本文・キーワード・項目・プロジェクト/人物の表示名やメモをUnicode正規化部分一致で検索）。",
    )
    topics: Optional[List[str]] = Field(
        default=None,
        description="トピック名による絞り込み（配列内OR）。",
    )
    project_ids: Optional[List[int]] = Field(
        default=None,
        description="プロジェクトIDによる絞り込み（配列内OR）。",
    )
    person_ids: Optional[List[str]] = Field(
        default=None,
        description="人物IDによる絞り込み（配列内OR）。",
    )
    granularity: Literal["auto", "day", "week", "month"] = Field(
        default="auto",
        description="粒度: auto|day|week|month（既定: auto）。",
    )


class CodingHistorySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=1,
        description="検索キーワード（必須）。プロンプトやオーケストレーター・ワーカーのメッセージから部分一致検索。",
    )
    start_date: Optional[str] = Field(
        default=None,
        description="開始日時/日付での絞り込み。",
    )
    end_date: Optional[str] = Field(
        default=None,
        description="終了日時/日付での絞り込み。",
    )
    project_id: Optional[int] = Field(
        default=None,
        strict=True,
        description="プロジェクトIDで絞り込み。",
    )
    limit: int = Field(
        default=5,
        ge=1,
        le=10,
        strict=True,
        description="最大返却件数 (1-10)。既定: 5。",
    )


class ResearchThemeProposeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: str = Field(
        max_length=80,
        description="提案するリサーチテーマ（80文字以内）。必須。",
    )
    direction: str = Field(
        default="",
        max_length=140,
        description="調査の方向性・焦点（140文字以内）。省略可。",
    )
    kind: Literal["deep", "adjacent", "explore"] = Field(
        default="explore",
        description="テーマ種別: deep, adjacent, explore のいずれか。",
    )
    why_now: str = Field(
        default="",
        description="今このテーマを提案する理由・背景。省略可。",
    )
    confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="提案の自信度 (0.0 - 1.0)。既定: 0.0。",
    )
    project_id: Optional[int] = Field(
        default=None,
        description=(
            "テーマが特定Projectに密接に関係する場合のProject ID。"
            "指定するとコードベース調査(project)モードで調査する。省略可。"
        ),
    )
