"""External agents can only propose memory candidates."""

from __future__ import annotations

import json

import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.memory.agent_tools import search_memories
from obsidian_ai_hub.memory.external import create_external_memory_candidate


def test_candidate_is_not_searchable_before_approval():
    result = create_external_memory_candidate(
        content="外部エージェントが提案した未承認の記憶",
        kind="fact",
        client="opencode",
        session_id="ses_test1",
    )

    assert result["status"] == "created"
    found = search_memories("外部エージェントが提案した未承認の記憶", limit=5)
    assert all(
        item["memory_id"] != result["memory_id"] for item in found["memories"]
    )


def test_candidate_records_external_provenance():
    result = create_external_memory_candidate(
        content="来歴を持つ外部提案",
        kind="decision_policy",
        client="opencode",
        session_id="ses_test2",
        rationale="テスト理由",
    )

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT status, provenance, evidence FROM memories WHERE memory_id = ?",
            (result["memory_id"],),
        ).fetchone()
    finally:
        conn.close()

    assert row["status"] == "candidate"
    provenance = json.loads(row["provenance"])
    assert provenance["extraction_method"] == "external_agent"
    assert provenance["client"] == "opencode"
    assert provenance["session_id"] == "ses_test2"
    assert provenance["rationale"] == "テスト理由"
    assert "run_id" not in provenance
    evidence = json.loads(row["evidence"])
    assert evidence[0]["path"] == "external://opencode/sessions/ses_test2"


def test_duplicate_proposal_is_reported_not_raised():
    first = create_external_memory_candidate(
        content="重複する外部提案", kind="fact", client="opencode"
    )
    second = create_external_memory_candidate(
        content="重複する外部提案", kind="fact", client="opencode"
    )

    assert second["status"] == "duplicate"
    assert second["memory_id"] == first["memory_id"]


def test_unknown_kind_is_rejected():
    with pytest.raises(ValueError):
        create_external_memory_candidate(
            content="不正な種別", kind="unknown", client="opencode"
        )
