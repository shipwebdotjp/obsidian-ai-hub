"""Public service facade for the web layer.

Re-exports all service functions from the feature subpackage to preserve the
``service.*`` import surface used by ``api.py``, tests, and
``summary/project_utils.py``. No logic lives here.
"""

from obsidian_ai_hub.web.services.agents import (
    cancel_run,
    create_agent,
    create_session,
    delete_agent,
    delete_session,
    get_agent,
    get_run,
    get_session_detail,
    list_agent_tools,
    list_agents,
    list_run_events,
    list_sessions,
    start_run,
    update_agent,
)
from obsidian_ai_hub.web.services.dashboard import (
    find_selectable_years,
    get_dashboard_browse,
    get_dashboard_day_details,
    get_dashboard_home,
    get_dashboard_stats,
    get_day_activity_times,
    parse_iso_datetime,
)
from obsidian_ai_hub.web.services.execution_logs import (
    get_command_run_detail,
    get_llm_call_detail,
    list_execution_logs,
)
from obsidian_ai_hub.web.services.hitl import (
    cancel_hitl_run,
    get_hitl_run_detail,
    list_hitl_runs,
    resolve_display_title,
    submit_hitl_answer,
)
from obsidian_ai_hub.web.services.memory import (
    REVIEW_ACTIONS,
    AlreadySupersededError,
    DuplicateMemoryError,
    SourceNotExpiredError,
    batch_delete,
    batch_review,
    create_memory,
    delete_memory,
    get_events,
    get_memory,
    get_memory_options,
    list_memories,
    reassess_candidate_memory,
    renew_memory,
    render_copilot_profile,
    resolve_memory,
    review_memory,
    update_memory,
)
from obsidian_ai_hub.memory.review import ReassessConflictError
from obsidian_ai_hub.web.services.people import (
    AliasConflictError,
    AssignmentConflictError,
    MainNameConflictError,
    PrincipalPersonConflictError,
    VaultLinkedPersonError,
    delete_person,
    delete_person_alias,
    get_person_detail,
    get_principal_person,
    list_people,
    set_principal_person,
    unset_principal_person,
    update_unlinked_person,
)
from obsidian_ai_hub.web.services.people_candidates import (
    CandidateRejectedError,
    assign_candidate_summary,
    get_person_candidate_detail,
    list_person_candidates,
    promote_person_candidate,
    reject_person_candidate,
    reopen_person_candidate,
    resolve_person_candidate,
)
from obsidian_ai_hub.web.services.people_merge import (
    PropertyConflictConflictError,
    SelfRelationConflictError,
    consolidate_summary_links,
    get_duplicate_candidates,
    merge_people,
    preview_people_merge,
    verify_people_merge,
)
from obsidian_ai_hub.web.services.person_properties import (
    InvalidValueError,
    KeyConflictError,
    OptionInUseError,
    PropertyConflictError,
    SingleCardinalityOverlapError,
    VaultSourceReadOnlyError,
    create_person_property_value,
    create_property_definition,
    delete_person_property_value,
    delete_property_definition,
    list_person_properties,
    list_property_definitions,
    replace_person_property_values,
    search_people_by_properties,
    update_person_property_value,
    update_property_definition,
)
from obsidian_ai_hub.web.services.people_sync import (
    get_vault_report_dynamic,
    sync_people,
)
from obsidian_ai_hub.web.services.person_relations import (
    InactiveRelationTypeError,
    InvalidDateError,
    SelfRelationError,
    SlugConflictError,
    add_relation_evidence,
    create_person_relation,
    create_person_relation_type,
    delete_person_relation,
    delete_relation_evidence,
    get_person_relation,
    list_person_relation_types,
    list_person_relations,
    list_person_relations_for_person,
    update_person_relation,
    update_person_relation_type,
    update_relation_evidence,
)
from obsidian_ai_hub.web.services.planner import (
    confirm_planner_activity_candidate,
    confirm_planner_apple_event,
    confirm_planner_time_plan,
    create_planner_time_entry,
    create_planner_time_plan,
    create_planner_time_template,
    delete_planner_proposal,
    delete_planner_time_entry,
    delete_planner_time_plan,
    delete_planner_time_template,
    dismiss_planner_activity_candidate,
    generate_planner_proposals,
    get_planner_proposal,
    get_planner_timeline,
    list_planner_proposals,
    list_planner_time_templates,
    promote_planner_proposal,
    reject_planner_proposal,
    restore_planner_time_entry,
    skip_planner_time_entry,
    skip_planner_time_plan,
    update_planner_proposal,
    update_planner_time_entry,
    update_planner_time_plan,
    update_planner_time_template,
)
from obsidian_ai_hub.web.services.projects import (
    ProjectConflictError,
    create_project,
    deserialize_candidate,
    deserialize_project,
    get_project_candidate_detail,
    get_project_detail,
    list_project_candidates,
    list_projects,
    resolve_project_candidate,
    update_project,
)
from obsidian_ai_hub.web.services.research import (
    get_research_theme,
    list_research_themes,
    rerun_research_theme,
    run_research_theme,
)
from obsidian_ai_hub.web.services.summary import (
    delete_summary_detail,
    get_edit_options,
    update_summary_detail,
)
from obsidian_ai_hub.web.services.task_agent import (
    approve_task_agent_task,
    cancel_task_agent_task,
    create_task_agent_task,
    get_task_agent_task_detail,
    list_task_agent_capabilities,
    list_task_agent_target_options,
    list_task_agent_tasks,
    reject_task_agent_task,
    replan_task_agent_task,
    set_task_agent_project_resolution,
    update_task_agent_capability,
)
from obsidian_ai_hub.web.services.scheduler_jobs import (
    ManualRunConflictError,
    RecurringJobNotFoundError,
    SchedulerJobConfigConflictError,
    cancel_one_shot_job,
    create_one_shot_workflow_job,
    get_one_shot_job_detail,
    get_recurring_jobs,
    list_job_states,
    list_one_shot_jobs,
    preview_command,
    run_recurring_job_now,
    update_recurring_jobs,
)
from obsidian_ai_hub.web.services.vault import (
    get_vault_file,
    list_vault_files,
    list_vaults,
    search_vault,
    validate_vault_file_ref,
)
