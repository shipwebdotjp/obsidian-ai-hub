from __future__ import annotations

import datetime as dt
import json
from unittest.mock import patch

import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl import dispatcher
from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line.candidates import (
    extract_candidates_for_bundle,
    get_deterministic_run_id,
)
from obsidian_ai_hub.line.identity import add_identity
from obsidian_ai_hub.line.ingest import sync_from_bridge
from obsidian_ai_hub.summary.person_candidates_handler import (
    apply_person_candidates_handler,
)
from obsidian_ai_hub.web.services import person_properties
from tests.line_fixtures import (
    add_export_and_messages,
    seed_person,
    seed_relation_type,
    write_source_db,
)

ROOM = {"id": 1, "stable_key": "room_group_1", "display_name": "地域イベント運営", "kind": "group"}


def _messages() -> list[dict]:
    return [
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "今年の会計は私が引き受けます",
            "ts": "2026-02-10T19:22:00+09:00",
            "order_key": 1,
        },
        {
            "room_id": 1,
            "side": "me",
            "sender": "山下慎平",
            "body": "ありがとうございます。よろしくお願いします",
            "ts": "2026-02-10T19:25:00+09:00",
            "order_key": 2,
        },
        {
            "room_id": 1,
            "side": "them",
            "sender": "佐藤花子",
            "body": "山田さんと一緒に会計を確認します",
            "ts": "2026-09-05T10:00:00+09:00",
            "order_key": 3,
        },
    ]


@pytest.fixture
def db():
    conn = get_db_connection()
    yield conn
    conn.close()


@pytest.fixture
def ingested(db, tmp_path):
    path = write_source_db(
        tmp_path / "line.db",
        rooms=[ROOM],
        messages=_messages(),
        exports={
            1: {
                "sha256": "sha1",
                "message_count": 3,
                "first_ts": _messages()[0]["ts"],
                "last_ts": _messages()[-1]["ts"],
            }
        },
    )
    sync_from_bridge(path=path, conn=db)
    seed_person(db, "peo_yamada", "山田太郎")
    seed_person(db, "peo_sato", "佐藤花子")
    add_identity(
        person_id="peo_yamada",
        room_key=ROOM["stable_key"],
        sender_name="山田太郎",
        status="confirmed",
        conn=db,
    )
    add_identity(
        person_id="peo_sato",
        room_key=ROOM["stable_key"],
        sender_name="佐藤花子",
        status="confirmed",
        conn=db,
    )
    return path


def test_bundle_windowing_and_hash_stability(db, ingested):
    build = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )
    assert build["created"] == 2

    again = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )
    assert again["unchanged"] == 2
    assert again["created"] == 0


def test_period_windows_exclude_unfinished_periods():
    from obsidian_ai_hub.line.bundles import _windows

    monthly = _windows(
        dt.date(2026, 1, 15),
        dt.date(2026, 12, 31),
        1,
        closed_before=dt.date(2026, 12, 4),
    )
    assert len(monthly) == 11
    assert monthly[-1] == (dt.date(2026, 11, 1), dt.date(2026, 11, 30))

    six_month = _windows(
        dt.date(2026, 1, 15),
        dt.date(2026, 12, 31),
        6,
        closed_before=dt.date(2026, 12, 4),
    )
    assert six_month == [(dt.date(2026, 1, 1), dt.date(2026, 6, 30))]


def test_monthly_bundles_only_include_completed_months(db, ingested):
    build = bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 9, 15),
        conn=db,
    )
    assert [b["period_start"] for b in build["bundles"]] == ["2026-02-01"]

    build = bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 10, 1),
        conn=db,
    )
    assert [b["period_start"] for b in build["bundles"]] == [
        "2026-02-01",
        "2026-09-01",
    ]


def test_pending_bundles_can_be_limited_to_completed_periods(db, ingested):
    bundle_store.build_bundles(
        person_id="peo_yamada", period_months=1, conn=db
    )
    assert len(
        bundle_store.pending_bundles(person_id="peo_yamada", conn=db)
    ) == 2

    closed = bundle_store.pending_bundles(
        person_id="peo_yamada",
        closed_before=dt.date(2026, 9, 15),
        conn=db,
    )
    assert [b["period_start"] for b in closed] == ["2026-02-01"]


def test_inventory_defaults_to_monthly_completed_periods():
    from obsidian_ai_hub.line.cli import build_parser

    args = build_parser().parse_args(["inventory", "--person-id", "peo_x"])
    assert args.months == 1
    assert args.include_current is False
    assert args.all_rooms is False

    args = build_parser().parse_args(["bundles", "--person-id", "peo_x"])
    assert args.months == 1
    assert args.include_current is False
    assert args.all_rooms is False

    args = build_parser().parse_args(["inventory", "--all-rooms"])
    assert args.all_rooms is True


def test_confirmed_room_keys_returns_rooms_with_confirmed_people(db, ingested):
    from obsidian_ai_hub.line.identity import confirmed_room_keys

    assert confirmed_room_keys(conn=db) == [ROOM["stable_key"]]


def test_bundles_all_rooms_uses_confirmed_rooms(monkeypatch):
    from obsidian_ai_hub.line import cli

    monkeypatch.setattr(cli, "confirmed_room_keys", lambda: ["room_a", "room_b"])
    captured = {}

    def fake_build(**kwargs):
        captured.update(kwargs)
        return {"room_keys": kwargs["room_keys"], "created": 0}

    monkeypatch.setattr(cli, "build_bundles_for_rooms", fake_build)

    args = cli.build_parser().parse_args(["bundles", "--all-rooms"])
    assert cli._cmd_bundles(args) == 0
    assert captured["room_keys"] == ["room_a", "room_b"]
    assert captured["closed_before"] == dt.date.today()


def test_period_windows_can_be_bounded():
    from obsidian_ai_hub.line.bundles import _windows

    quarterly = _windows(
        dt.date(2026, 1, 15),
        dt.date(2026, 12, 31),
        3,
        closed_before=dt.date(2026, 12, 4),
        since=dt.date(2026, 6, 1),
    )
    assert quarterly == [
        (dt.date(2026, 6, 1), dt.date(2026, 8, 31)),
        (dt.date(2026, 9, 1), dt.date(2026, 11, 30)),
    ]

    monthly = _windows(
        dt.date(2026, 1, 15),
        dt.date(2026, 12, 31),
        1,
        closed_before=dt.date(2026, 3, 1),
        since=dt.date(2026, 2, 1),
        until=dt.date(2026, 2, 28),
    )
    assert monthly == [(dt.date(2026, 2, 1), dt.date(2026, 2, 28))]


def test_bundles_respect_since_and_until(db, ingested):
    build = bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 10, 1),
        since=dt.date(2026, 9, 1),
        until=dt.date(2026, 9, 30),
        conn=db,
    )
    assert [b["period_start"] for b in build["bundles"]] == ["2026-09-01"]

    build = bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 3, 1),
        until=dt.date(2026, 2, 28),
        conn=db,
    )
    assert [b["period_start"] for b in build["bundles"]] == ["2026-02-01"]


def test_pending_bundles_filter_by_width_and_range(db, ingested):
    bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 10, 1),
        conn=db,
    )
    bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=3,
        closed_before=dt.date(2026, 12, 4),
        conn=db,
    )

    monthly = bundle_store.pending_bundles(
        person_id="peo_yamada",
        period_months=1,
        conn=db,
    )
    assert [(b["period_start"], b["period_end"]) for b in monthly] == [
        ("2026-02-01", "2026-02-28"),
        ("2026-09-01", "2026-09-30"),
    ]

    quarterly = bundle_store.pending_bundles(
        person_id="peo_yamada",
        period_months=3,
        conn=db,
    )
    assert [(b["period_start"], b["period_end"]) for b in quarterly] == [
        ("2026-02-01", "2026-04-30"),
        ("2026-08-01", "2026-10-31"),
    ]

    bounded = bundle_store.pending_bundles(
        person_id="peo_yamada",
        period_months=1,
        since=dt.date(2026, 9, 1),
        conn=db,
    )
    assert [b["period_start"] for b in bounded] == ["2026-09-01"]

    bounded = bundle_store.pending_bundles(
        person_id="peo_yamada",
        period_months=1,
        until=dt.date(2026, 2, 28),
        conn=db,
    )
    assert [b["period_start"] for b in bounded] == ["2026-02-01"]


def test_pending_bundles_since_normalizes_to_month_start(db, ingested):
    bundle_store.build_bundles(
        person_id="peo_yamada",
        period_months=1,
        closed_before=dt.date(2026, 10, 1),
        since=dt.date(2026, 9, 15),
        conn=db,
    )
    pending = bundle_store.pending_bundles(
        person_id="peo_yamada",
        period_months=1,
        since=dt.date(2026, 9, 15),
        conn=db,
    )
    assert [b["period_start"] for b in pending] == ["2026-09-01"]


def test_inventory_all_rooms_uses_confirmed_rooms(monkeypatch, capsys):
    from obsidian_ai_hub.line import cli

    monkeypatch.setattr(cli, "confirmed_room_keys", lambda: ["room_a", "room_b"])
    build_calls = {}
    pending_calls = {}
    memory_calls = {}

    def fake_build(**kwargs):
        build_calls.update(kwargs)
        return {"room_keys": kwargs["room_keys"], "created": 0}

    def fake_pending(**kwargs):
        pending_calls.update(kwargs)
        return []

    def fake_memories(room_keys, **kwargs):
        memory_calls["room_keys"] = room_keys
        memory_calls.update(kwargs)
        return {"room_keys": room_keys, "bundles": 0, "created": 0}

    monkeypatch.setattr(cli, "build_bundles_for_rooms", fake_build)
    monkeypatch.setattr(cli.bundle_store, "pending_bundles", fake_pending)
    monkeypatch.setattr(cli, "extract_memories_for_rooms", fake_memories)

    args = cli.build_parser().parse_args(
        [
            "inventory",
            "--all-rooms",
            "--months",
            "3",
            "--since",
            "2026-06-01",
            "--until",
            "2026-11-30",
            "--dry-run",
        ]
    )
    assert cli._cmd_inventory(args) == 0
    assert build_calls["room_keys"] == ["room_a", "room_b"]
    assert build_calls["period_months"] == 3
    assert build_calls["since"] == dt.date(2026, 6, 1)
    assert build_calls["until"] == dt.date(2026, 11, 30)
    assert pending_calls["room_keys"] == ["room_a", "room_b"]
    assert pending_calls["period_months"] == 3
    assert memory_calls["room_keys"] == ["room_a", "room_b"]
    assert memory_calls["period_months"] == 3
    assert memory_calls["dry_run"] is True
    assert json.loads(capsys.readouterr().out)["room_keys"] == [
        "room_a",
        "room_b",
    ]


def test_all_rooms_rejects_explicit_target():
    from obsidian_ai_hub.line import cli

    args = cli.build_parser().parse_args(
        ["inventory", "--all-rooms", "--room", "room_a"]
    )
    with pytest.raises(SystemExit):
        cli._cmd_inventory(args)


def test_bundle_becomes_stale_when_range_changes(db, ingested):
    build = bundle_store.build_bundles(person_id="peo_yamada", period_months=6, conn=db)
    first = build["bundles"][0]
    bundle_store.mark_candidates_processed(first["bundle_id"], conn=db)

    messages = _messages() + [
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "会計の集計をしました",
            "ts": "2026-03-01T12:00:00+09:00",
            "order_key": 4,
        }
    ]
    add_export_and_messages(
        ingested,
        room=ROOM,
        messages=messages,
        export={
            "sha256": "sha2",
            "message_count": len(messages),
            "first_ts": messages[0]["ts"],
            "last_ts": messages[-1]["ts"],
        },
    )
    sync_from_bridge(path=ingested, conn=db)
    bundle_store.build_bundles(person_id="peo_yamada", period_months=6, conn=db)

    row = db.execute(
        "SELECT status FROM line_room_bundles WHERE bundle_id = ?", (first["bundle_id"],)
    ).fetchone()
    assert row["status"] == "stale"

    pending = bundle_store.pending_bundles(person_id="peo_yamada", conn=db)
    assert {b["bundle_id"] for b in pending} >= {first["bundle_id"]}


def test_summary_candidates_cannot_inject_line_source_ref():
    from obsidian_ai_hub.summary.person_candidates import _copy_line_evidence

    target: dict = {}
    _copy_line_evidence(
        {"source_ref": "line://injected/abc", "observed_at": "2026-01-01"}, target
    )
    assert target == {}


def test_identity_upsert_does_not_demote_confirmed(db, ingested):
    from obsidian_ai_hub.line.identity import list_identities

    add_identity(
        person_id="peo_yamada",
        room_key=ROOM["stable_key"],
        sender_name="山田太郎",
        status="unresolved",
        conn=db,
    )
    identity = list_identities(person_id="peo_yamada", conn=db)[0]
    assert identity["status"] == "confirmed"
    assert identity["confirmed_at"] is not None


def test_bundle_stages_are_tracked_independently(db, ingested):
    built = bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"]
    bundle_ids = [b["bundle_id"] for b in built]

    for bundle_id in bundle_ids:
        bundle_store.mark_candidates_processed(bundle_id, conn=db)
    assert bundle_store.pending_bundles(
        person_id="peo_yamada", stage="candidates", conn=db
    ) == []
    assert {
        b["bundle_id"]
        for b in bundle_store.pending_bundles(
            person_id="peo_yamada", stage="memories", conn=db
        )
    } == set(bundle_ids)
    assert bundle_store.get_bundle(bundle_ids[0], conn=db)["status"] == "pending"

    for bundle_id in bundle_ids:
        bundle_store.mark_memories_processed(bundle_id, conn=db)
        assert bundle_store.get_bundle(bundle_id, conn=db)["status"] == "processed"
    assert bundle_store.pending_bundles(
        person_id="peo_yamada", stage="memories", conn=db
    ) == []


def test_shared_room_bundle_is_reused_by_confirmed_people(db, ingested):
    first = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )
    assert first["created"] == 2

    second = bundle_store.build_bundles(
        person_id="peo_sato", period_months=6, conn=db
    )
    assert second["created"] == 0
    assert second["updated"] == 0
    assert second["unchanged"] == 2
    assert {b["bundle_id"] for b in first["bundles"]} == {
        b["bundle_id"] for b in second["bundles"]
    }

    yamada_pending = {
        b["bundle_id"]
        for b in bundle_store.pending_bundles(
            person_id="peo_yamada", stage="candidates", conn=db
        )
    }
    sato_pending = {
        b["bundle_id"]
        for b in bundle_store.pending_bundles(
            person_id="peo_sato", stage="candidates", conn=db
        )
    }
    assert yamada_pending == sato_pending
    assert len(yamada_pending) == 2


def test_new_confirmed_person_restages_room_bundle_once(db, ingested):
    build = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )
    first_stage_keys = {
        b["bundle_id"]: b["stage_key"] for b in build["bundles"]
    }
    for bundle_id in first_stage_keys:
        bundle_store.mark_candidates_processed(bundle_id, conn=db)
        bundle_store.mark_memories_processed(bundle_id, conn=db)

    seed_person(db, "peo_suzuki", "鈴木一郎")
    add_identity(
        person_id="peo_suzuki",
        room_key=ROOM["stable_key"],
        sender_name="佐藤花子",
        status="confirmed",
        conn=db,
    )

    rebuilt = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )
    assert rebuilt["updated"] == 2
    for bundle in rebuilt["bundles"]:
        assert bundle["stage_key"] != first_stage_keys[bundle["bundle_id"]]
        row = db.execute(
            "SELECT status FROM line_room_bundles WHERE bundle_id = ?",
            (bundle["bundle_id"],),
        ).fetchone()
        assert row["status"] == "stale"

    pending = bundle_store.pending_bundles(
        person_id="peo_suzuki", stage="candidates", conn=db
    )
    assert {b["bundle_id"] for b in pending} == set(first_stage_keys)


def test_extraction_refreshes_people_when_confirmed_set_changed(db, ingested):
    person_properties.create_property_definition(
        key="role",
        display_name="役割",
        data_type="text",
        cardinality="single",
        source_type="database",
    )
    bundle = bundle_store.build_bundles(
        person_id="peo_yamada", period_months=6, conn=db
    )["bundles"][0]
    bundle_store.mark_candidates_processed(bundle["bundle_id"], conn=db)
    bundle_store.mark_memories_processed(bundle["bundle_id"], conn=db)

    seed_person(db, "peo_suzuki", "鈴木一郎")
    add_identity(
        person_id="peo_suzuki",
        room_key=ROOM["stable_key"],
        sender_name="佐藤花子",
        status="confirmed",
        conn=db,
    )

    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(
            {"property_candidates": [], "relation_candidates": []},
            ensure_ascii=False,
        ),
    ) as generate:
        result = extract_candidates_for_bundle(bundle["bundle_id"], conn=db)

    assert generate.call_count == 1
    assert result["created"] == 0
    refreshed = bundle_store.get_bundle(bundle["bundle_id"], conn=db)
    assert "peo_suzuki" in refreshed["person_ids"]
    pending_ids = {
        b["bundle_id"]
        for b in bundle_store.pending_bundles(
            stage="candidates", room_keys=[ROOM["stable_key"]], conn=db
        )
    }
    assert bundle["bundle_id"] not in pending_ids


def test_empty_room_filter_returns_no_pending_bundles(db, ingested):
    bundle_store.build_bundles(person_id="peo_yamada", conn=db)
    assert (
        bundle_store.pending_bundles(
            stage="candidates", room_keys=[], conn=db
        )
        == []
    )


def test_build_bundles_for_rooms_needs_no_person(db, ingested):
    build = bundle_store.build_bundles_for_rooms(
        room_keys=[ROOM["stable_key"]], period_months=6, conn=db
    )
    assert build["created"] == 2
    assert all(
        set(b["person_ids"]) == {"peo_sato", "peo_yamada"}
        for b in build["bundles"]
    )


def test_candidate_extraction_registers_hitl_with_line_source(db, ingested):
    prop_def = person_properties.create_property_definition(
        key="role",
        display_name="役割",
        data_type="text",
        cardinality="single",
        source_type="database",
    )
    bundle = bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"][0]
    message = db.execute(
        "SELECT message_key FROM line_messages WHERE body LIKE '%会計は私が%'"
    ).fetchone()

    llm_output = {
        "property_candidates": [
            {
                "operation": "create",
                "person_id": "peo_yamada",
                "property_definition_id": prop_def["property_definition_id"],
                "after": {"value": "会計担当", "valid_from": "2026-02-10"},
                "evidence": [
                    {"message_key": message["message_key"], "quote": "今年の会計は私が引き受けます"}
                ],
                "reason": "本人発言",
            }
        ],
        "relation_candidates": [],
    }

    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(llm_output, ensure_ascii=False),
    ):
        result = extract_candidates_for_bundle(bundle["bundle_id"], conn=db)

    assert result["created"] == 1
    run_id = get_deterministic_run_id(bundle["bundle_id"], bundle["stage_key"])
    run = hitl_store.get_run(run_id, conn=db)
    assert run["handler"] == "line.apply_person_candidates"
    assert run["display_type"] == "line_person_changes"

    questions = hitl_store.get_questions_by_set(run_id, "set_1", conn=db)
    assert len(questions) == 1
    context = questions[0]["context_json"]
    assert context["source_ref"].startswith("line://")
    assert context["line_evidence"][0]["message_key"] == message["message_key"]


def test_candidate_extraction_allows_more_than_five_property_candidates(db, ingested):
    property_definitions = [
        person_properties.create_property_definition(
            key=f"field_{index}",
            display_name=f"項目{index}",
            data_type="text",
            cardinality="single",
            source_type="database",
        )
        for index in range(6)
    ]
    bundle = bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"][0]
    message = db.execute(
        "SELECT message_key FROM line_messages WHERE body LIKE '%会計は私が%'"
    ).fetchone()

    llm_output = {
        "property_candidates": [
            {
                "operation": "create",
                "person_id": "peo_yamada",
                "property_definition_id": definition["property_definition_id"],
                "after": {"value": f"値{index}", "valid_from": "2026-02-10"},
                "evidence": [
                    {
                        "message_key": message["message_key"],
                        "quote": "今年の会計は私が引き受けます",
                    }
                ],
                "reason": "本人発言",
            }
            for index, definition in enumerate(property_definitions)
        ],
        "relation_candidates": [],
    }

    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(llm_output, ensure_ascii=False),
    ):
        result = extract_candidates_for_bundle(bundle["bundle_id"], conn=db)

    assert result["created"] == 6


def test_candidate_with_fabricated_quote_is_dropped(db, ingested):
    prop_def = person_properties.create_property_definition(
        key="role",
        display_name="役割",
        data_type="text",
        cardinality="single",
        source_type="database",
    )
    bundle = bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"][0]
    message = db.execute("SELECT message_key FROM line_messages LIMIT 1").fetchone()

    llm_output = {
        "property_candidates": [
            {
                "operation": "create",
                "person_id": "peo_yamada",
                "property_definition_id": prop_def["property_definition_id"],
                "after": {"value": "会計担当"},
                "evidence": [
                    {"message_key": message["message_key"], "quote": "会話に存在しない引用"}
                ],
            }
        ],
        "relation_candidates": [],
    }

    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(llm_output, ensure_ascii=False),
    ):
        result = extract_candidates_for_bundle(bundle["bundle_id"], conn=db)

    assert result["created"] == 0
    assert hitl_store.get_run(get_deterministic_run_id(bundle["bundle_id"], bundle["stage_key"]), conn=db) is None


def test_apply_relation_candidate_writes_line_evidence_ref(db, ingested):
    rel_type_id = "rlt_line_test"
    seed_relation_type(db, rel_type_id, "line_test")
    bundle = bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"][0]

    cand = {
        "candidate_type": "relation",
        "candidate_key": "cand_rel_0",
        "operation": "create",
        "summary_id": "",
        "subject_person_id": "peo_yamada",
        "object_person_id": "peo_sato",
        "relation_type_id": rel_type_id,
        "after": {"started_on": "2026-09-05", "note": None},
        "quote": "山田さんと一緒に会計を確認します",
        "reason": "共同作業",
        "source_ref": "line://room_group_1/abc123",
        "observed_at": "2026-09-05T10:00:00+09:00",
    }

    from obsidian_ai_hub.hitl.service import register_run_and_questions

    run_id = "hitl_run_line_test_apply"
    register_run_and_questions(
        run_id=run_id,
        handler="line.apply_person_candidates",
        checkpoint=json.dumps({"bundle_id": bundle["bundle_id"]}),
        question_set_id="set_1",
        questions_data=[
            {
                "question_key": "cand_rel_0",
                "question_type": "select",
                "display_text": "関係作成",
                "choices": [
                    {"value": "apply", "label": "適用"},
                    {"value": "skip", "label": "見送り"},
                ],
                "context_json": cand,
            }
        ],
        conn=db,
        display_type="line_person_changes",
    )

    ctx = dispatcher.HitlContext(
        run_id=run_id,
        checkpoint=json.dumps({"bundle_id": bundle["bundle_id"]}),
        answers_by_question_key={"cand_rel_0": "apply"},
        conn=db,
    )
    result = apply_person_candidates_handler(ctx)
    assert result.status == "completed"

    evidence = db.execute(
        "SELECT source_ref, observed_at FROM person_relation_evidence"
    ).fetchone()
    assert evidence["source_ref"] == "line://room_group_1/abc123"
    assert evidence["observed_at"] == "2026-09-05"
