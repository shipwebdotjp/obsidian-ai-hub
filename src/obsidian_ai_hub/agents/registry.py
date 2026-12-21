"""Safe, shared LLM-tool catalog and allowlist for configurable agents.

This module is the only tool-resolution entry point for user-configurable or
otherwise general-purpose agents.  Callers persist and select stable tool IDs,
then use :func:`resolve_tools` to obtain only the explicitly approved
``BaseTool`` adapters.

``handler`` modules implement lower-level integrations and can include direct
external side effects used by HITL handlers or Planner promotion.  They are not
an agent-tool catalog: never expose a handler merely because it is decorated
with ``@tool``.  Fixed internal workflows, such as web research, may import a
small, compile-time read-only tool set directly when that narrower contract is
part of the workflow.

Resolution adds the declared read-only companions in ``TOOL_COMPANIONS``
(for example the category catalog a recorder needs) so a primary tool is never
unusable on its own. Companions are constrained to read-only tools at import
time and are also persisted with an agent's saved tool selection.

This module remains the compatibility import surface.  The implementation is
split under :mod:`obsidian_ai_hub.agents.tools`: input schemas in ``schemas``,
per-domain tool factories, catalog definitions in ``catalog``, plugin loading
in ``plugins``, and resolution in ``resolver``.
"""

from __future__ import annotations

import logging

from .tools.calendar import (
    _RECURRING_TZ,
    _normalize_calendar_events,
    _normalize_reminders,
    _recurring_to_calendar_events,
    _recurring_to_reminders,
    calendar_create_proposal,
    calendar_read,
    reminder_create_proposal,
    reminders_read,
)
from .tools.catalog import (
    _BUILTIN_TOOL_DEFINITIONS,
    _BUILTIN_TOOL_IDS,
    _NON_READ_ONLY_COMPANIONS,
    _OPTIONAL_COMPANION_TOOL_IDS,
    EXCLUDED_CATALOG_TOOL_IDS,
    READ_ONLY_COMPANION_TOOL_IDS,
    TOOL_COMPANIONS,
    TOOL_DEFINITIONS,
)
from .tools.common import (
    EXPECTED_TOOL_EXCEPTIONS,
    _sanitize_unexpected_error,
    _trusted_notebook_id,
)
from .tools.delegation import _make_agent_delegate_tool
from .tools.gmail import (
    _make_gmail_create_draft_tool,
    _make_gmail_read_message_tool,
    _make_gmail_search_messages_tool,
)
from .tools.knowledge import (
    _make_line_context_tool,
    _make_line_search_tool,
    _make_memory_propose_tool,
    _make_memory_search_tool,
    _make_notebook_search_tool,
)
from .tools.media import (
    _ctx_str,
    _image_log_summary,
    _locked_quality,
    _make_image_edit_tool,
    _make_image_generate_tool,
)
from .tools.people import (
    _make_people_get_tool,
    _resolve_person_vault_note,
    people_get,
    people_relations_walk,
    people_search,
)
from .tools.plugins import (
    _PLUGIN_TOOL_ID_RE,
    _PLUGIN_TOOL_ID_RE_COMPILED,
    PLUGIN_TOOL_ID_PREFIX,
    _load_plugins_into,
    _normalize_plugin_tool_id,
    _validate_plugin_entry,
    reload_plugins,
)
from .tools.projects import project_get, project_search
from .tools.research import (
    _make_research_theme_propose_tool,
    activity_search,
    agent_conversation_search,
    coding_history_search,
    context_timeline,
    periodic_note_read,
    research_context_snapshot,
    research_theme_history_search,
    summary_search,
)
from .tools.resolver import (
    _expand_tool_ids,
    list_available_tools,
    resolve_tools,
    resolve_tools_with_context,
)
from .tools.scheduling import (
    _make_list_published_workflows_tool,
    _make_planner_add_time_entry_tool,
    _make_planner_list_categories_tool,
    _make_register_one_shot_job_tool,
    _make_register_one_shot_workflow_job_tool,
    _make_register_recurring_job_tool,
    _make_register_recurring_workflow_job_tool,
    _make_set_recurring_job_enabled_tool,
    _recurring_trusted_ids,
)
from .tools.schemas import (
    ALLOWED_MEMORY_KINDS,
    _MEMORY_KEY_PATTERN,
    ActivitySearchInput,
    AgentConversationSearchInput,
    AgentDelegateInput,
    CalendarCreateProposalInput,
    CalendarReadInput,
    CodingHistorySearchInput,
    ContextTimelineInput,
    ImageEditInput,
    ImageGenerateInput,
    LineContextInput,
    LineSearchInput,
    ListPublishedWorkflowsInput,
    MemoryProposeInput,
    MemorySearchInput,
    NotebookSearchSourcesInput,
    PeopleRelationsWalkInput,
    PeopleSearchInput,
    PeriodicNoteReadInput,
    PersonGetInput,
    PlannerAddTimeEntryInput,
    PlannerListCategoriesInput,
    ProjectGetInput,
    ProjectSearchInput,
    RegisterOneShotJobInput,
    RegisterOneShotWorkflowJobInput,
    RegisterRecurringJobInput,
    RegisterRecurringWorkflowJobInput,
    ReminderCreateProposalInput,
    RemindersReadInput,
    ResearchContextSnapshotInput,
    ResearchThemeHistorySearchInput,
    ResearchThemeProposeInput,
    RunShellInput,
    SetRecurringJobEnabledInput,
    SummarySearchInput,
    TodoAddInput,
    TodoEditProposalInput,
    TodoListInput,
    TodoToggleInput,
    VaultReadFileInput,
    VaultSearchInput,
    VaultWriteFileInput,
)
from .tools.shell import run_shell
from .tools.todo import todo_add, todo_edit_proposal, todo_list, todo_toggle
from .tools.vault import (
    _make_vault_read_tool,
    _make_vault_search_tool,
    _make_vault_write_tool,
    _vault_actor,
    _vault_defaults,
    vault_read_file,
    vault_write_file,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ActivitySearchInput",
    "AgentConversationSearchInput",
    "AgentDelegateInput",
    "ALLOWED_MEMORY_KINDS",
    "CalendarCreateProposalInput",
    "CalendarReadInput",
    "CodingHistorySearchInput",
    "ContextTimelineInput",
    "EXCLUDED_CATALOG_TOOL_IDS",
    "EXPECTED_TOOL_EXCEPTIONS",
    "ImageEditInput",
    "ImageGenerateInput",
    "LineContextInput",
    "LineSearchInput",
    "ListPublishedWorkflowsInput",
    "MemoryProposeInput",
    "MemorySearchInput",
    "NotebookSearchSourcesInput",
    "PLUGIN_TOOL_ID_PREFIX",
    "PeopleRelationsWalkInput",
    "PeopleSearchInput",
    "PeriodicNoteReadInput",
    "PersonGetInput",
    "PlannerAddTimeEntryInput",
    "PlannerListCategoriesInput",
    "ProjectGetInput",
    "ProjectSearchInput",
    "READ_ONLY_COMPANION_TOOL_IDS",
    "RegisterOneShotJobInput",
    "RegisterOneShotWorkflowJobInput",
    "RegisterRecurringJobInput",
    "RegisterRecurringWorkflowJobInput",
    "ReminderCreateProposalInput",
    "RemindersReadInput",
    "ResearchContextSnapshotInput",
    "ResearchThemeHistorySearchInput",
    "ResearchThemeProposeInput",
    "RunShellInput",
    "SetRecurringJobEnabledInput",
    "SummarySearchInput",
    "TOOL_COMPANIONS",
    "TOOL_DEFINITIONS",
    "TodoAddInput",
    "TodoEditProposalInput",
    "TodoListInput",
    "TodoToggleInput",
    "VaultReadFileInput",
    "VaultSearchInput",
    "VaultWriteFileInput",
    "_BUILTIN_TOOL_DEFINITIONS",
    "_BUILTIN_TOOL_IDS",
    "_MEMORY_KEY_PATTERN",
    "_NON_READ_ONLY_COMPANIONS",
    "_OPTIONAL_COMPANION_TOOL_IDS",
    "_PLUGIN_TOOL_ID_RE",
    "_PLUGIN_TOOL_ID_RE_COMPILED",
    "_RECURRING_TZ",
    "_ctx_str",
    "_expand_tool_ids",
    "_image_log_summary",
    "_load_plugins_into",
    "_locked_quality",
    "_make_agent_delegate_tool",
    "_make_gmail_create_draft_tool",
    "_make_gmail_read_message_tool",
    "_make_gmail_search_messages_tool",
    "_make_image_edit_tool",
    "_make_image_generate_tool",
    "_make_line_context_tool",
    "_make_line_search_tool",
    "_make_list_published_workflows_tool",
    "_make_memory_propose_tool",
    "_make_memory_search_tool",
    "_make_notebook_search_tool",
    "_make_people_get_tool",
    "_make_planner_add_time_entry_tool",
    "_make_planner_list_categories_tool",
    "_make_register_one_shot_job_tool",
    "_make_register_one_shot_workflow_job_tool",
    "_make_register_recurring_job_tool",
    "_make_register_recurring_workflow_job_tool",
    "_make_research_theme_propose_tool",
    "_make_set_recurring_job_enabled_tool",
    "_make_vault_read_tool",
    "_make_vault_search_tool",
    "_make_vault_write_tool",
    "_normalize_calendar_events",
    "_normalize_plugin_tool_id",
    "_normalize_reminders",
    "_recurring_to_calendar_events",
    "_recurring_to_reminders",
    "_recurring_trusted_ids",
    "_resolve_person_vault_note",
    "_sanitize_unexpected_error",
    "_trusted_notebook_id",
    "_validate_plugin_entry",
    "_vault_actor",
    "_vault_defaults",
    "activity_search",
    "agent_conversation_search",
    "calendar_create_proposal",
    "calendar_read",
    "coding_history_search",
    "context_timeline",
    "list_available_tools",
    "logger",
    "people_get",
    "people_relations_walk",
    "people_search",
    "periodic_note_read",
    "project_get",
    "project_search",
    "reload_plugins",
    "reminder_create_proposal",
    "reminders_read",
    "research_context_snapshot",
    "research_theme_history_search",
    "resolve_tools",
    "resolve_tools_with_context",
    "run_shell",
    "summary_search",
    "todo_add",
    "todo_edit_proposal",
    "todo_list",
    "todo_toggle",
    "vault_read_file",
    "vault_write_file",
]
