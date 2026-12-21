from __future__ import annotations

import calendar
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.dates import get_partial_date_bounds
from obsidian_ai_hub.tasks.capabilities import get_capability_definitions


def _assert_test_db_is_not_production(db_path: Path) -> None:
    """Reject the configured production DB while pytest isolation is active."""
    if os.getenv("OBSIDIAN_AI_HUB_TESTING") != "1":
        return

    production_path = os.getenv("OBSIDIAN_AI_HUB_TEST_PRODUCTION_DB_PATH")
    if not production_path:
        raise RuntimeError(
            "OBSIDIAN_AI_HUB_TEST_PRODUCTION_DB_PATH is required in test mode"
        )
    if db_path.expanduser().resolve() == Path(production_path).expanduser().resolve():
        raise RuntimeError(
            "Refusing to open the production memory database while tests are running"
        )


def run_migration_v7(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 7 (person_aliases table)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS person_aliases (
            normalized_name TEXT PRIMARY KEY,
            person_id TEXT NOT NULL,
            display_name TEXT NOT NULL,
            FOREIGN KEY(person_id) REFERENCES people(person_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_aliases_person_id ON person_aliases(person_id);"
    )
    conn.execute("PRAGMA user_version = 7;")
    conn.commit()


def run_migration_v36(db: sqlite3.Connection) -> None:
    try:
        db.execute("ALTER TABLE coding_runs ADD COLUMN slash_invocation_json TEXT")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    db.execute("PRAGMA user_version = 36")
    db.commit()


def run_migration_v37(db: sqlite3.Connection) -> None:
    try:
        db.execute("ALTER TABLE agent_runs ADD COLUMN slash_invocation_json TEXT")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    db.execute("PRAGMA user_version = 37")
    db.commit()


BUILTIN_RELATION_TYPES = [
    ("parent-child", "directed", "親である", "子である"),
    ("spouse", "symmetric", "夫婦である", "夫婦である"),
    ("partner", "symmetric", "パートナーである", "パートナーである"),
    ("sibling", "symmetric", "きょうだいである", "きょうだいである"),
    ("guardian-of", "directed", "保護者である", "被保護者である"),
    ("cohabitant", "symmetric", "同居している", "同居している"),
    ("neighbor", "symmetric", "隣人である", "隣人である"),
    ("roommate", "symmetric", "ルームメイトである", "ルームメイトである"),
    ("supervises", "directed", "監督している", "監督されている"),
    ("reports-to", "directed", "報告している", "報告を受けている"),
    ("colleague", "symmetric", "同僚である", "同僚である"),
    ("mentor-of", "directed", "メンターである", "メンティーである"),
    ("client-of", "directed", "クライアントである", "サービスを提供している"),
    ("friend", "symmetric", "友人である", "友人である"),
    ("best-friend", "symmetric", "親友である", "親友である"),
    ("acquaintance", "symmetric", "知人である", "知人である"),
    ("adversary", "symmetric", "対立している", "対立している"),
    ("estranged", "symmetric", "疎遠である", "疎遠である"),
    ("supports", "directed", "支援している", "支援を受けている"),
    ("cares-for", "directed", "世話をしている", "世話を受けている"),
    ("assists", "directed", "援助している", "援助を受けている"),
    ("respects", "directed", "尊敬している", "尊敬されている"),
    ("trusts", "directed", "信頼している", "信頼されている"),
    ("likes", "directed", "好意を抱いている", "好意を抱かれている"),
    ("dislikes", "directed", "嫌っている", "嫌われている"),
]


def run_migration_v38(db: sqlite3.Connection) -> None:
    """Run migration for version 38 (person_relation_types, person_relations, person_relation_evidence tables)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_relation_types (
            relation_type_id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            forward_label TEXT NOT NULL,
            reverse_label TEXT NOT NULL,
            directionality TEXT NOT NULL CHECK (directionality IN ('directed', 'symmetric')),
            description TEXT,
            is_builtin INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_relations (
            relation_id TEXT PRIMARY KEY,
            subject_person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            object_person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            relation_type_id TEXT NOT NULL REFERENCES person_relation_types(relation_type_id) ON DELETE RESTRICT,
            started_on TEXT,
            ended_on TEXT,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (subject_person_id != object_person_id),
            CHECK (started_on IS NULL OR ended_on IS NULL OR started_on <= ended_on)
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_relation_evidence (
            evidence_id TEXT PRIMARY KEY,
            relation_id TEXT NOT NULL REFERENCES person_relations(relation_id) ON DELETE CASCADE,
            source_type TEXT NOT NULL CHECK (source_type = 'manual'),
            source_ref TEXT,
            quote TEXT,
            note TEXT,
            observed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_person_relations_unique_period "
        "ON person_relations (relation_type_id, subject_person_id, object_person_id, COALESCE(started_on, ''), COALESCE(ended_on, ''));"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_subject ON person_relations(subject_person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_object ON person_relations(object_person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_type ON person_relations(relation_type_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relation_evidence_relation ON person_relation_evidence(relation_id);"
    )

    now = datetime.now(timezone.utc).isoformat()
    for slug, directionality, forward_label, reverse_label in BUILTIN_RELATION_TYPES:
        relation_type_id = f"rlt_builtin_{slug}"
        db.execute(
            """
            INSERT INTO person_relation_types (
                relation_type_id, slug, forward_label, reverse_label,
                directionality, is_builtin, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?)
            ON CONFLICT(relation_type_id) DO UPDATE SET
                slug=excluded.slug,
                forward_label=excluded.forward_label,
                reverse_label=excluded.reverse_label,
                directionality=excluded.directionality,
                is_builtin=1,
                is_active=1,
                updated_at=excluded.updated_at
            """,
            (relation_type_id, slug, forward_label, reverse_label, directionality, now, now),
        )

    db.execute("PRAGMA user_version = 38")
    db.commit()


def run_migration_v8(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 8 (summary_person_assignments table)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS summary_person_assignments (
            summary_id TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            person_id TEXT NOT NULL,
            PRIMARY KEY (summary_id, normalized_name),
            FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
            FOREIGN KEY(person_id) REFERENCES people(person_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_spa_normalized_name ON summary_person_assignments(normalized_name);"
    )
    conn.execute("PRAGMA user_version = 8;")
    conn.commit()


def run_migration_v9(conn: sqlite3.Connection) -> None:
    """Run migration for version 9 (projects & candidates refactoring with numerical integer IDs)."""
    # 1. Drop old tables if they exist
    conn.execute("DROP TABLE IF EXISTS summary_projects;")
    conn.execute("DROP TABLE IF EXISTS projects;")

    # 2. Create rebuilt projects table with integer primary key
    conn.execute("""
        CREATE TABLE projects (
            project_id INTEGER PRIMARY KEY,
            normalized_name TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL,
            domain TEXT NOT NULL,                -- work / personal
            status TEXT NOT NULL,                -- inquiry / active / paused / completed / cancelled
            goal TEXT,
            description TEXT,
            keywords TEXT NOT NULL DEFAULT '[]', -- JSON array
            start_date TEXT,
            target_date TEXT,
            completed_date TEXT,
            project_path TEXT,
            reference_url TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    # 3. Create rebuilt summary_projects table
    conn.execute("""
        CREATE TABLE summary_projects (
            summary_id TEXT NOT NULL,
            project_id INTEGER NOT NULL,
            display_order INTEGER,
            PRIMARY KEY(summary_id, project_id),
            FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
            FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
        );
    """)

    # 4. Create project_candidates table
    conn.execute("""
        CREATE TABLE project_candidates (
            candidate_id INTEGER PRIMARY KEY,
            display_name TEXT NOT NULL,
            normalized_name TEXT UNIQUE NOT NULL,
            domain TEXT NOT NULL,                -- work / personal
            status TEXT NOT NULL DEFAULT 'unresolved', -- unresolved, resolved, rejected
            goal TEXT,
            description TEXT,
            keywords TEXT NOT NULL DEFAULT '[]', -- JSON array
            start_date TEXT,
            target_date TEXT,
            completed_date TEXT,
            evidence TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    # 5. Create summary_project_candidates table
    conn.execute("""
        CREATE TABLE summary_project_candidates (
            summary_id TEXT NOT NULL,
            candidate_id INTEGER NOT NULL,
            display_order INTEGER,
            PRIMARY KEY(summary_id, candidate_id),
            FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
            FOREIGN KEY(candidate_id) REFERENCES project_candidates(candidate_id) ON DELETE CASCADE
        );
    """)

    # 6. Create indexes
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sp_project_id ON summary_projects(project_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_spc_candidate_id ON summary_project_candidates(candidate_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_pc_normalized_name ON project_candidates(normalized_name);"
    )

    conn.execute("PRAGMA user_version = 9;")
    conn.commit()


def get_db_connection() -> sqlite3.Connection:
    db_path = Path(config.MEMORY_SQLITE_PATH)
    _assert_test_db_is_not_production(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 30000;")

    # Run migrations/initialization
    cursor = conn.cursor()
    cursor.execute("PRAGMA user_version;")
    current_version = cursor.fetchone()[0]

    if current_version == 0:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                schema_version INTEGER DEFAULT 1,
                memory_id TEXT PRIMARY KEY,
                status TEXT,
                kind TEXT,
                memory_key TEXT,
                content TEXT,
                topics TEXT,
                tags TEXT,
                evidence TEXT,
                valid_from TEXT,
                valid_until TEXT,
                review_due_at TEXT,
                review_policy TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK (review_policy IN ('scheduled', 'permanent')),
                stability TEXT,
                sensitivity TEXT,
                extraction_confidence REAL,
                supersedes TEXT,
                contradicts TEXT,
                provenance TEXT,
                created_at TEXT,
                updated_at TEXT,
                reviewed_by TEXT,
                reviewed_at TEXT,
                dedup_suggestions TEXT,
                dedup_assessment TEXT
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memory_events (
                schema_version INTEGER DEFAULT 1,
                event_id TEXT PRIMARY KEY,
                occurred_at TEXT,
                actor TEXT,
                event_type TEXT,
                memory_id TEXT,
                previous_status TEXT,
                new_status TEXT,
                changes TEXT,
                reason TEXT,
                FOREIGN KEY(memory_id) REFERENCES memories(memory_id)
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_memory_key ON memories(memory_key);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_events_memory_id_occurred_at ON memory_events(memory_id, occurred_at);"
        )

        conn.execute("PRAGMA user_version = 2;")
        conn.commit()
    elif current_version == 1:
        conn.execute("ALTER TABLE memories ADD COLUMN dedup_assessment TEXT;")
        conn.execute("PRAGMA user_version = 2;")
        conn.commit()

    if current_version <= 2:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS research_themes (
                schema_version INTEGER DEFAULT 3,
                theme_id TEXT PRIMARY KEY,
                theme TEXT NOT NULL,
                direction TEXT,
                kind TEXT,
                why_now TEXT,
                confidence REAL,
                normalized_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'candidate',
                duplicate_of_theme_id TEXT,
                duplicate_reason TEXT,
                related_theme_ids TEXT,
                created_at TEXT,
                updated_at TEXT,
                reviewed_at TEXT,
                reviewed_by TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS research_jobs (
                schema_version INTEGER DEFAULT 1,
                job_id TEXT PRIMARY KEY,
                theme_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                generated_title TEXT,
                mode TEXT,
                markdown TEXT,
                error TEXT,
                started_at TEXT,
                finished_at TEXT,
                FOREIGN KEY(theme_id) REFERENCES research_themes(theme_id) ON DELETE CASCADE
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rt_status ON research_themes(status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rt_normalized_key ON research_themes(normalized_key)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rj_theme_id ON research_jobs(theme_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rj_status ON research_jobs(status)"
        )
        conn.execute("PRAGMA user_version = 3;")
        conn.commit()

    if current_version <= 3:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS activity_logs (
                schema_version INTEGER DEFAULT 1,
                activity_id TEXT PRIMARY KEY,
                activity_date TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                app_name TEXT,
                window_title TEXT,
                summary TEXT,
                category TEXT,
                keywords TEXT,
                screenshots TEXT,
                source_path TEXT,
                source_line INTEGER,
                UNIQUE(source_path, source_line)
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activity_logs_date_occurred ON activity_logs(activity_date, occurred_at);"
        )
        conn.execute("PRAGMA user_version = 4;")
        conn.commit()

    if current_version <= 4:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summaries (
                schema_version INTEGER DEFAULT 1,
                summary_id TEXT PRIMARY KEY,
                period_type TEXT NOT NULL,
                period_key TEXT NOT NULL,
                period_start TEXT,
                period_end TEXT,
                generated_at TEXT,
                summary TEXT,
                keywords TEXT,
                mood TEXT,
                sleep_raw TEXT,
                sleep_hours REAL,
                UNIQUE(period_type, period_key)
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summary_items (
                summary_item_id TEXT PRIMARY KEY,
                summary_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                body TEXT,
                display_order INTEGER,
                FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS topics (
                topic_id TEXT PRIMARY KEY,
                normalized_name TEXT UNIQUE NOT NULL,
                display_name TEXT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                project_id TEXT PRIMARY KEY,
                normalized_name TEXT UNIQUE NOT NULL,
                display_name TEXT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS people (
                person_id TEXT PRIMARY KEY,
                normalized_name TEXT UNIQUE NOT NULL,
                display_name TEXT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summary_topics (
                summary_id TEXT NOT NULL,
                topic_id TEXT NOT NULL,
                display_order INTEGER,
                PRIMARY KEY(summary_id, topic_id),
                FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
                FOREIGN KEY(topic_id) REFERENCES topics(topic_id) ON DELETE CASCADE
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summary_projects (
                summary_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                display_order INTEGER,
                PRIMARY KEY(summary_id, project_id),
                FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
                FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summary_people (
                summary_id TEXT NOT NULL,
                person_id TEXT NOT NULL,
                note TEXT,
                display_order INTEGER,
                PRIMARY KEY(summary_id, person_id),
                FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
                FOREIGN KEY(person_id) REFERENCES people(person_id) ON DELETE CASCADE
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summaries_period ON summaries(period_type, period_key);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summaries_period_start ON summaries(period_start);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_items_summary_id ON summary_items(summary_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_items_kind ON summary_items(summary_id, kind);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_topics_summary_id ON summary_topics(summary_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_projects_summary_id ON summary_projects(summary_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_people_summary_id ON summary_people(summary_id);"
        )
        conn.execute("PRAGMA user_version = 5;")
        conn.commit()

    if current_version <= 5:
        # Add vault_id to people table
        conn.execute("ALTER TABLE people ADD COLUMN vault_id TEXT;")

        # Create person_candidates table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS person_candidates (
                candidate_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                normalized_name TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL DEFAULT 'unresolved'
            );
        """)

        # Create summary_person_candidates table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS summary_person_candidates (
                summary_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                note TEXT,
                display_order INTEGER,
                PRIMARY KEY(summary_id, candidate_id),
                FOREIGN KEY(summary_id) REFERENCES summaries(summary_id) ON DELETE CASCADE,
                FOREIGN KEY(candidate_id) REFERENCES person_candidates(candidate_id) ON DELETE CASCADE
            );
        """)

        # Create indexes
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_spc_summary_id ON summary_person_candidates(summary_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pc_normalized_name ON person_candidates(normalized_name);"
        )

        conn.execute("PRAGMA user_version = 6;")
        conn.commit()

    if current_version <= 6:
        run_migration_v7(conn)

    if current_version <= 7:
        run_migration_v8(conn)

    if current_version <= 8:
        run_migration_v9(conn)

    if current_version <= 9:
        run_migration_v10(conn)

    if current_version <= 10:
        run_migration_v11(conn)

    if current_version <= 11:
        run_migration_v12(conn)

    if current_version <= 12:
        run_migration_v13(conn)

    if current_version <= 13:
        run_migration_v14(conn)

    if current_version <= 14:
        run_migration_v15(conn)

    if current_version <= 15:
        run_migration_v16(conn)

    if current_version <= 16:
        run_migration_v17(conn)

    if current_version <= 17:
        run_migration_v18(conn)

    if current_version <= 18:
        run_migration_v19(conn)

    if current_version <= 19:
        run_migration_v20(conn)

    if current_version <= 20:
        run_migration_v21(conn)

    if current_version <= 21:
        run_migration_v22(conn)

    if current_version <= 22:
        run_migration_v23(conn)

    if current_version <= 23:
        run_migration_v24(conn)

    if current_version <= 24:
        run_migration_v25(conn)

    if current_version <= 25:
        run_migration_v26(conn)

    if current_version <= 26:
        run_migration_v27(conn)

    if current_version <= 27:
        run_migration_v28(conn)

    if current_version <= 28:
        run_migration_v29(conn)

    if current_version <= 29:
        run_migration_v30(conn)

    if current_version <= 30:
        run_migration_v31(conn)

    if current_version <= 31:
        run_migration_v32(conn)

    if current_version <= 32:
        run_migration_v33(conn)

    if current_version <= 33:
        run_migration_v34(conn)

    if current_version <= 34:
        run_migration_v35(conn)

    if current_version <= 35:
        run_migration_v36(conn)

    if current_version <= 36:
        run_migration_v37(conn)

    if current_version <= 37:
        run_migration_v38(conn)

    if current_version <= 38:
        run_migration_v39(conn)

    if current_version <= 39:
        run_migration_v40(conn)

    if current_version <= 40:
        run_migration_v41(conn)

    if current_version <= 41:
        run_migration_v42(conn)

    if current_version <= 42:
        run_migration_v43(conn)

    if current_version <= 43:
        run_migration_v44(conn)

    if current_version <= 44:
        run_migration_v45(conn)

    if current_version <= 45:
        run_migration_v46(conn)

    if current_version <= 46:
        run_migration_v47(conn)

    if current_version <= 47:
        run_migration_v48(conn)

    if current_version <= 48:
        run_migration_v49(conn)

    if current_version <= 49:
        run_migration_v50(conn)

    if current_version <= 50:
        run_migration_v51(conn)

    if current_version <= 51:
        run_migration_v52(conn)

    if current_version <= 52:
        run_migration_v53(conn)

    if current_version <= 53:
        run_migration_v54(conn)

    if current_version <= 54:
        run_migration_v55(conn)

    if current_version <= 55:
        run_migration_v56(conn)

    if current_version <= 56:
        run_migration_v57(conn)

    if current_version <= 57:
        run_migration_v58(conn)

    if current_version <= 58:
        run_migration_v59(conn)

    if current_version <= 59:
        run_migration_v60(conn)

    if current_version <= 60:
        run_migration_v61(conn)

    if current_version <= 61:
        run_migration_v62(conn)

    if current_version <= 62:
        run_migration_v63(conn)

    if current_version <= 63:
        run_migration_v64(conn)

    if current_version <= 64:
        run_migration_v65(conn)

    if current_version <= 65:
        run_migration_v66(conn)

    if current_version <= 66:
        run_migration_v67(conn)

    if current_version <= 67:
        run_migration_v68(conn)

    if current_version <= 68:
        run_migration_v69(conn)

    if current_version <= 69:
        run_migration_v70(conn)

    if current_version <= 70:
        run_migration_v71(conn)

    if current_version <= 71:
        run_migration_v72(conn)

    if current_version <= 72:
        run_migration_v73(conn)

    if current_version <= 73:
        run_migration_v74(conn)

    if current_version <= 74:
        run_migration_v75(conn)

    if current_version <= 75:
        run_migration_v76(conn)

    if current_version <= 76:
        run_migration_v77(conn)

    if current_version <= 77:
        run_migration_v78(conn)

    if current_version <= 78:
        run_migration_v79(conn)

    if current_version <= 79:
        run_migration_v80(conn)

    if current_version <= 80:
        run_migration_v81(conn)

    if current_version <= 81:
        run_migration_v82(conn)

    if current_version <= 82:
        run_migration_v83(conn)

    if current_version <= 83:
        run_migration_v84(conn)

    if current_version <= 84:
        run_migration_v85(conn)

    if current_version <= 85:
        run_migration_v86(conn)

    if current_version <= 86:
        run_migration_v87(conn)

    if current_version <= 87:
        run_migration_v88(conn)

    if current_version <= 88:
        run_migration_v89(conn)

    if current_version <= 89:
        run_migration_v90(conn)

    if current_version <= 90:
        run_migration_v91(conn)

    if current_version <= 91:
        run_migration_v92(conn)

    if current_version <= 92:
        run_migration_v93(conn)

    if current_version <= 93:
        run_migration_v94(conn)

    if current_version <= 94:
        run_migration_v95(conn)

    if current_version <= 95:
        run_migration_v96(conn)

    if current_version <= 96:
        run_migration_v97(conn)

    if current_version <= 97:
        # Notebook SQL lives in its own package; keep this the single runner.
        from obsidian_ai_hub.notebooks import migrations as notebook_migrations

        notebook_migrations.run_migration_v98(conn)

    if current_version <= 98:
        from obsidian_ai_hub.notebooks import migrations as notebook_migrations

        notebook_migrations.run_migration_v99(conn)

    if current_version <= 99:
        from obsidian_ai_hub.notebooks import migrations as notebook_migrations

        notebook_migrations.run_migration_v100(conn)

    if current_version <= 100:
        run_migration_v101(conn)

    if current_version <= 101:
        run_migration_v102(conn)

    if current_version <= 102:
        run_migration_v103(conn)

    if current_version <= 103:
        run_migration_v104(conn)

    if current_version <= 104:
        run_migration_v105(conn)

    if current_version <= 105:
        run_migration_v106(conn)

    if current_version <= 106:
        run_migration_v107(conn)

    if current_version <= 107:
        run_migration_v108(conn)

    if current_version <= 108:
        run_migration_v109(conn)

    return conn


def run_migration_v52(conn: sqlite3.Connection) -> None:
    """Run migration for version 52 (allow the ``incomplete`` Task status).

    Budget exhaustion with unmet required effects is recorded as
    ``incomplete`` rather than ``failed`` (see
    ``docs/task-agent/adr/effect-contract-completion.md``). The status CHECK
    constraint is inline, so SQLite requires a table rebuild while foreign
    keys from ``task_agent_plans``/``task_agent_events`` are disabled.
    """
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS task_agent_tasks_v52 (
            task_id TEXT PRIMARY KEY,
            prompt_text TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN (
                'queued', 'planning', 'waiting_user', 'waiting_approval',
                'ready', 'running', 'waiting_reapproval', 'cancelling',
                'interrupted', 'completed', 'incomplete', 'failed', 'cancelled'
            )),
            current_plan_id TEXT,
            worker_instance_id TEXT,
            active_child_kind TEXT,
            active_child_run_id TEXT,
            result_summary TEXT,
            error_summary TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
    """)
    existing = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='task_agent_tasks';"
    ).fetchone()
    if existing is not None:
        conn.execute("""
            INSERT OR REPLACE INTO task_agent_tasks_v52 (
                task_id, prompt_text, status, current_plan_id, worker_instance_id,
                active_child_kind, active_child_run_id, result_summary,
                error_summary, created_at, updated_at, started_at, finished_at
            )
            SELECT task_id, prompt_text, status, current_plan_id,
                worker_instance_id, active_child_kind, active_child_run_id,
                result_summary, error_summary, created_at, updated_at,
                started_at, finished_at
            FROM task_agent_tasks;
        """)
        conn.execute("DROP TABLE task_agent_tasks;")
    conn.execute("ALTER TABLE task_agent_tasks_v52 RENAME TO task_agent_tasks;")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_status "
        "ON task_agent_tasks(status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_worker "
        "ON task_agent_tasks(worker_instance_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_finished "
        "ON task_agent_tasks(finished_at);"
    )
    conn.execute("PRAGMA user_version = 52;")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON;")


def run_migration_v53(conn: sqlite3.Connection) -> None:
    """Run migration for version 53 (Workflow graph tables).

    Adds the Workflow Bounded Context tables (``docs/workflow/specification.md``
    §16.2). Nodes/edges belong to a revision; runs snapshot the graph; node
    invocations are keyed by persistent activation id so retries reuse the same
    activation while loop iterations get a new one.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflows (
            workflow_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_revisions (
            revision_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('draft','published','superseded')),
            inputs_schema TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_nodes (
            node_id TEXT PRIMARY KEY,
            revision_id TEXT NOT NULL,
            node_type TEXT NOT NULL,
            label TEXT,
            config_json TEXT NOT NULL,
            parent_loop_node_id TEXT,
            ui_position_json TEXT
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_edges (
            edge_id TEXT PRIMARY KEY,
            revision_id TEXT NOT NULL,
            source_node_id TEXT NOT NULL,
            target_node_id TEXT NOT NULL,
            edge_kind TEXT NOT NULL DEFAULT 'normal',
            condition_json TEXT,
            order_index INTEGER NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_runs (
            run_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            revision_id TEXT NOT NULL,
            status TEXT NOT NULL,
            inputs_json TEXT,
            graph_snapshot_json TEXT,
            worker_instance_id TEXT,
            result_summary TEXT,
            error_summary TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_run_nodes (
            run_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            activation_id TEXT NOT NULL,
            attempt INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL,
            inputs_json TEXT,
            output_json TEXT,
            output_summary TEXT,
            error_summary TEXT,
            started_at TEXT,
            finished_at TEXT,
            PRIMARY KEY (activation_id, attempt)
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_activations (
            activation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            iteration_context TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_events (
            event_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_revisions_workflow "
        "ON workflow_revisions(workflow_id, status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_nodes_revision "
        "ON workflow_nodes(revision_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_edges_revision "
        "ON workflow_edges(revision_id, source_node_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_status "
        "ON workflow_runs(status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_worker "
        "ON workflow_runs(worker_instance_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_finished "
        "ON workflow_runs(finished_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_run_nodes_run "
        "ON workflow_run_nodes(run_id, node_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_events_run "
        "ON workflow_events(run_id, seq);"
    )
    conn.execute("PRAGMA user_version = 53;")
    conn.commit()


def run_migration_v54(conn: sqlite3.Connection) -> None:
    """Run migration for version 54 (Workflow run rerun lineage).

    Records which run a rerun was created from so the audit trail can link the
    copies. Adds ``workflow_runs.source_run_id``.
    """
    conn.execute(
        "ALTER TABLE workflow_runs ADD COLUMN source_run_id TEXT;"
    )
    conn.execute("PRAGMA user_version = 54;")
    conn.commit()


def run_migration_v55(conn: sqlite3.Connection) -> None:
    """Run migration for version 55 (agent Vault context references).

    Stores user-selected Vault file references (``[{"kind": "vault_file",
    "path": "<vault-relative POSIX path>"}]``) on ``agent_messages`` so the
    runtime can re-read the current note content into the LLM context on every
    turn. Only paths are persisted; note bodies always come from the Vault.
    """
    try:
        conn.execute(
            "ALTER TABLE agent_messages ADD COLUMN context_refs_json "
            "TEXT NOT NULL DEFAULT '[]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 55;")
    conn.commit()


def run_migration_v56(conn: sqlite3.Connection) -> None:
    """Run migration for version 56 (Task origin separation).

    Workflow capability nodes reuse the Task capability adapters, which
    require a Task row for child linkage, cancellation and events. That
    short-lived "bridge" Task must not surface as a user-facing Task in the
    Task Agent list (see ``docs/workflow/adr/workflow-graph-and-agent-node.md``).
    ``origin`` records who created the row; the list API excludes
    ``'workflow'``. Existing bridge rows are backfilled from the prompt
    marker used before this column existed.
    """
    try:
        conn.execute(
            "ALTER TABLE task_agent_tasks ADD COLUMN origin "
            "TEXT NOT NULL DEFAULT 'user';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "UPDATE task_agent_tasks SET origin = 'workflow' "
        "WHERE prompt_text LIKE 'Workflow run % node % (%';"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_origin "
        "ON task_agent_tasks(origin);"
    )
    conn.execute("PRAGMA user_version = 56;")
    conn.commit()


def run_migration_v57(conn: sqlite3.Connection) -> None:
    """Run migration for version 57 (workflow cancellation evidence).

    Cancellation is a request, not a rollback. While a node waits on an
    external process the engine must remember what was started so a
    concurrent cancel can stop it, and must persist whatever evidence
    exists when the process ended unexpectedly. Adds the in-flight
    references (``bridge_task_id``, ``child_kind``, ``child_run_id``,
    ``hitl_run_id``) and the outcome/evidence fields (``effects_json``,
    ``cancel_outcome``, ``attention_reason``) to ``workflow_run_nodes``.
    Existing rows stay NULL, so old runs remain readable.
    """
    for statement in (
        "ALTER TABLE workflow_run_nodes ADD COLUMN bridge_task_id TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN child_kind TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN child_run_id TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN hitl_run_id TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN effects_json TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN cancel_outcome TEXT;",
        "ALTER TABLE workflow_run_nodes ADD COLUMN attention_reason TEXT;",
    ):
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_run_nodes_bridge "
        "ON workflow_run_nodes(bridge_task_id);"
    )
    conn.execute("PRAGMA user_version = 57;")
    conn.commit()


def run_migration_v58(conn: sqlite3.Connection) -> None:
    """Run migration for version 58 (Scheduler Job -> published Workflow).

    Adds ``workflow_schedule_dispatches`` so a recurring Workflow job's fire
    slot is dispatched at most once even if the runner restarts before
    ``last_run`` is saved. Extends ``one_shot_jobs`` with a typed target:
    ``target_kind`` (``command``/``workflow``), nullable ``command``,
    ``workflow_id``, ``inputs_json`` and ``workflow_run_id``. SQLite cannot
    drop the old ``command NOT NULL`` constraint, so the queue is rebuilt and
    every existing row (state, history, output) is copied verbatim.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS workflow_schedule_dispatches (
            dispatch_id TEXT PRIMARY KEY,
            source_kind TEXT NOT NULL,
            scheduler_job_id TEXT NOT NULL,
            scheduled_for TEXT NOT NULL,
            workflow_id TEXT,
            revision_id TEXT,
            run_id TEXT,
            status TEXT NOT NULL,
            failure_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (source_kind, scheduler_job_id, scheduled_for)
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_workflow_schedule_dispatches_run "
        "ON workflow_schedule_dispatches(run_id);"
    )

    columns = {
        row[1]
        for row in conn.execute("PRAGMA table_info(one_shot_jobs);").fetchall()
    }
    if "target_kind" not in columns:
        conn.execute("""
            CREATE TABLE one_shot_jobs_v58 (
                job_id TEXT PRIMARY KEY,
                target_kind TEXT NOT NULL DEFAULT 'command',
                command TEXT,
                workflow_id TEXT,
                inputs_json TEXT NOT NULL DEFAULT '{}',
                workflow_run_id TEXT,
                run_at_utc TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                agent_id TEXT,
                session_id TEXT,
                run_id TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                exit_code INTEGER,
                segments_json TEXT NOT NULL DEFAULT '[]',
                output_truncated INTEGER NOT NULL DEFAULT 0,
                error_summary TEXT
            );
        """)
        conn.execute("""
            INSERT INTO one_shot_jobs_v58 (
                job_id, target_kind, command, workflow_id, inputs_json,
                workflow_run_id, run_at_utc, status, agent_id, session_id,
                run_id, created_at, started_at, finished_at, exit_code,
                segments_json, output_truncated, error_summary
            )
            SELECT job_id, 'command', command, NULL, '{}', NULL, run_at_utc,
                status, agent_id, session_id, run_id, created_at, started_at,
                finished_at, exit_code, segments_json, output_truncated,
                error_summary
            FROM one_shot_jobs;
        """)
        conn.execute("DROP TABLE one_shot_jobs;")
        conn.execute("ALTER TABLE one_shot_jobs_v58 RENAME TO one_shot_jobs;")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_one_shot_jobs_status_run_at"
        " ON one_shot_jobs(status, run_at_utc);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_one_shot_jobs_finished_at"
        " ON one_shot_jobs(finished_at);"
    )
    conn.execute("PRAGMA user_version = 58;")
    conn.commit()


def run_migration_v59(conn: sqlite3.Connection) -> None:
    """Run migration for version 59 (user workflow templates).

    Adds ``workflow_user_templates``: an independent snapshot of a published
    revision's definition (``docs/workflow/specification.md`` §16.2). There is
    no foreign key to the source workflow/revision so a template stays usable
    after the origin is deleted; ``definition_json`` holds a definition package
    v1 (graph-local ids, renumbered on instantiation).
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS workflow_user_templates (
            template_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            source_workflow_id TEXT,
            source_revision_id TEXT,
            definition_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("PRAGMA user_version = 59;")
    conn.commit()


def run_migration_v60(conn: sqlite3.Connection) -> None:
    """Run migration for version 60 (per-workflow approval skip).

    Adds ``workflows.skip_approval``. When set, runs created for the workflow
    start as ``queued`` even when they contain Agent Nodes or ``plan_required``
    capabilities, bypassing the human approval gate
    (``docs/workflow/specification.md`` §6.2). Defaults to ``0`` (approval
    required) for existing workflows.
    """
    conn.execute(
        "ALTER TABLE workflows ADD COLUMN skip_approval INTEGER NOT NULL DEFAULT 0;"
    )
    conn.execute("PRAGMA user_version = 60;")
    conn.commit()


def run_migration_v61(conn: sqlite3.Connection) -> None:
    """Run migration for version 61 (frozen run reference time).

    Adds ``workflow_runs.reference_time``: the instant ``now`` is frozen to for
    typed date expressions (``docs/workflow/specification.md`` §3.5). It is a
    UTC ISO 8601 string fixed once at Run creation: manual runs use the creation
    time, scheduler runs the fire slot. Existing runs backfill from
    ``created_at``.
    """
    try:
        conn.execute("ALTER TABLE workflow_runs ADD COLUMN reference_time TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "UPDATE workflow_runs SET reference_time = created_at "
        "WHERE reference_time IS NULL;"
    )
    conn.execute("PRAGMA user_version = 61;")
    conn.commit()


def run_migration_v62(conn: sqlite3.Connection) -> None:
    """Run migration for version 62 (system maintenance findings).

    Stores the failure fingerprints observed from ``command_runs`` and
    ``llm_call_logs``, together with their diagnosis lifecycle
    (``open`` → ``proposed`` → ``coding_created`` / ``dismissed`` /
    ``resolved``). It is intentionally independent of the 30-day execution
    log pruning so recurrence state survives.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS system_maintenance_findings (
            fingerprint TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('command', 'llm')),
            label TEXT NOT NULL,
            exception_type TEXT,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            occurrence_count INTEGER NOT NULL DEFAULT 1,
            missing_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'proposed', 'coding_created', 'dismissed', 'resolved')),
            hitl_run_id TEXT,
            coding_run_id TEXT,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_system_maintenance_findings_status "
        "ON system_maintenance_findings(status, last_seen_at);"
    )
    conn.execute("PRAGMA user_version = 62;")
    conn.commit()


def run_migration_v63(conn: sqlite3.Connection) -> None:
    """Run migration for version 63 (per-session orchestrator provider/model).

    Both columns are NULL for sessions that inherit the global
    ``coding.orchestrator`` config, so existing rows keep the previous
    behaviour.
    """
    for statement in (
        "ALTER TABLE coding_sessions ADD COLUMN orchestrator_provider TEXT;",
        "ALTER TABLE coding_sessions ADD COLUMN orchestrator_model TEXT;",
    ):
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 63;")
    conn.commit()


def run_migration_v64(conn: sqlite3.Connection) -> None:
    """Run migration for version 64 (manual run of a recurring job).

    Adds ``source`` (``agent``/``manual``) and ``source_job_id`` to
    ``one_shot_jobs``. The Web UI's "run now" creates a ``manual`` row that
    copies an existing recurring job's target; the partial unique index keeps
    at most one queued/running manual run per recurring job so duplicate
    clicks and web-vs-runner races cannot enqueue twice. Existing agent rows
    default to ``source='agent'``.
    """
    columns = {
        row[1]
        for row in conn.execute("PRAGMA table_info(one_shot_jobs);").fetchall()
    }
    if "source" not in columns:
        try:
            conn.execute(
                "ALTER TABLE one_shot_jobs ADD COLUMN source TEXT NOT NULL DEFAULT 'agent';"
            )
        except sqlite3.OperationalError as e:
            # Concurrent web/runner connections may both pass the PRAGMA check;
            # tolerate the loser's duplicate-column error like v50/v61/v63.
            _ignore_duplicate_schema_object(e)
    if "source_job_id" not in columns:
        try:
            conn.execute("ALTER TABLE one_shot_jobs ADD COLUMN source_job_id TEXT;")
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_one_shot_manual_pending"
        " ON one_shot_jobs(source_job_id)"
        " WHERE source = 'manual' AND status IN ('queued', 'running');"
    )
    conn.execute("PRAGMA user_version = 64;")
    conn.commit()


def run_migration_v65(conn: sqlite3.Connection) -> None:
    """Run migration for version 65 (agent conversation memory extraction).

    Adds ``agent_sessions.source`` (``chat`` / ``task`` / ``workflow``) so the
    weekly memory extraction can target human Web-chat sessions only and skip
    machine-generated Task Agent / Workflow Agent Node prompts. The column has
    no default: rows that predate this migration keep NULL and are never
    extracted (forward-only rollout).

    ``agent_message_extraction_logs`` records the messages already sent to the
    extractor so reruns of the same week do not create duplicate candidates.
    """
    try:
        conn.execute(
            "ALTER TABLE agent_sessions ADD COLUMN source TEXT"
            " CHECK (source IS NULL OR source IN ('chat', 'task', 'workflow'));"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_message_extraction_logs (
            message_id TEXT PRIMARY KEY
                REFERENCES agent_messages(message_id) ON DELETE CASCADE,
            processed_at TEXT NOT NULL
        );
    """)
    conn.execute("PRAGMA user_version = 65;")
    conn.commit()


def run_migration_v66(conn: sqlite3.Connection) -> None:
    """Run migration for version 66 (generated media artifacts).

    ``generated_media`` is the identity/authority for media produced by
    capabilities such as ``image_generate``. The on-disk file lives under the
    configured ``image_generation.output_dir``; the row stores only a path
    relative to that root plus a server-generated ``media_id``. The serving
    route resolves ``media_id`` -> row -> contained path, so clients never
    supply a filesystem path. ``media_type`` keeps the schema usable for
    future audio/video; ``relative_path``/``metadata_json``/association
    columns are additive.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS generated_media (
            media_id TEXT PRIMARY KEY,
            media_type TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            width INTEGER,
            height INTEGER,
            byte_size INTEGER NOT NULL,
            provider TEXT,
            model TEXT,
            prompt TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            session_id TEXT,
            run_id TEXT,
            task_id TEXT,
            created_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_generated_media_created_at"
        " ON generated_media(created_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_generated_media_session"
        " ON generated_media(session_id);"
    )
    conn.execute("PRAGMA user_version = 66;")
    conn.commit()


def run_migration_v67(conn: sqlite3.Connection) -> None:
    """Run migration for version 67 (media source + content hash).

    ``generated_media.source`` records how a row entered the library
    (``generated`` / ``upload`` / ``import``) so the gallery and parent-linked
    deletion can distinguish provider output from user-supplied inputs.
    ``content_sha256`` deduplicates re-ingested attachments/paths and is
    nullable (rows written before this migration have no hash). Existing rows
    are ``generated``.
    """
    columns = {
        row[1]
        for row in conn.execute("PRAGMA table_info(generated_media);").fetchall()
    }
    if "source" not in columns:
        try:
            conn.execute(
                "ALTER TABLE generated_media ADD COLUMN source TEXT NOT NULL"
                " DEFAULT 'generated';"
            )
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    if "content_sha256" not in columns:
        try:
            conn.execute(
                "ALTER TABLE generated_media ADD COLUMN content_sha256 TEXT;"
            )
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_generated_media_content_sha256"
        " ON generated_media(content_sha256);"
    )
    conn.execute("PRAGMA user_version = 67;")
    conn.commit()


def run_migration_v68(conn: sqlite3.Connection) -> None:
    """Run migration for version 68 (workflow run linkage + parent indexes).

    Adds ``generated_media.workflow_run_id`` so media produced inside a
    Workflow capability node can be traced to and deleted with its run (the
    bridge task id was the only link before). Adds indexes used by
    parent-linked deletion.
    """
    columns = {
        row[1]
        for row in conn.execute("PRAGMA table_info(generated_media);").fetchall()
    }
    if "workflow_run_id" not in columns:
        try:
            conn.execute(
                "ALTER TABLE generated_media ADD COLUMN workflow_run_id TEXT;"
            )
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_generated_media_task_id"
        " ON generated_media(task_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_generated_media_workflow_run_id"
        " ON generated_media(workflow_run_id);"
    )
    conn.execute("PRAGMA user_version = 68;")
    conn.commit()


def run_migration_v69(conn: sqlite3.Connection) -> None:
    """Run migration for version 69 (llm_call_logs.tool_calls_json column)."""
    try:
        conn.execute(
            "ALTER TABLE llm_call_logs ADD COLUMN tool_calls_json TEXT NOT NULL DEFAULT '[]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 69;")
    conn.commit()


def run_migration_v70(conn: sqlite3.Connection) -> None:
    """Run migration for version 70 (Long-term Coach: coach_goals, coach_focuses, coach_weekly_reflections, coach_thread_events)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coach_goals (
            goal_id TEXT PRIMARY KEY,
            statement TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'ended')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coach_focuses (
            focus_id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL REFERENCES coach_goals(goal_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('candidate', 'active', 'paused')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coach_weekly_reflections (
            reflection_id TEXT PRIMARY KEY,
            focus_id TEXT NOT NULL REFERENCES coach_focuses(focus_id) ON DELETE CASCADE,
            iso_week_monday TEXT NOT NULL,
            worked_well TEXT,
            difficult_reason TEXT,
            learnings TEXT,
            next_week_scope TEXT,
            decision_type TEXT NOT NULL CHECK (decision_type IN ('continue', 'narrow', 'change', 'pause')),
            target_focus_id TEXT REFERENCES coach_focuses(focus_id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coach_thread_events (
            event_id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL REFERENCES coach_goals(goal_id) ON DELETE CASCADE,
            focus_id TEXT REFERENCES coach_focuses(focus_id) ON DELETE SET NULL,
            reflection_id TEXT REFERENCES coach_weekly_reflections(reflection_id) ON DELETE SET NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
    """)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coach_goals_status ON coach_goals(status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coach_focuses_goal ON coach_focuses(goal_id);"
    )
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_coach_focuses_goal_active "
            "ON coach_focuses(goal_id) WHERE status = 'active';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coach_weekly_reflections_focus "
        "ON coach_weekly_reflections(focus_id);"
    )
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_coach_weekly_reflections_focus_week "
            "ON coach_weekly_reflections(focus_id, iso_week_monday);"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coach_thread_events_goal_created "
        "ON coach_thread_events(goal_id, created_at DESC);"
    )

    conn.execute("PRAGMA user_version = 70;")
    conn.commit()


def run_migration_v71(conn: sqlite3.Connection) -> None:
    """Run migration for version 71 (gmail_draft_requests table for Gmail draft request idempotency)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gmail_draft_requests (
            request_key TEXT PRIMARY KEY,
            input_sha256 TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('creating', 'created', 'unknown')),
            gmail_draft_id TEXT,
            gmail_message_id TEXT,
            gmail_thread_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_gmail_draft_requests_status "
        "ON gmail_draft_requests(status);"
    )
    conn.execute("PRAGMA user_version = 71;")
    conn.commit()


def run_migration_v73(conn: sqlite3.Connection) -> None:
    """Run migration for version 73 (recurring events domain tables)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_types (
            type_id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_type_properties (
            property_id TEXT PRIMARY KEY,
            type_id TEXT NOT NULL REFERENCES recurring_event_types(type_id) ON DELETE CASCADE,
            key TEXT NOT NULL,
            display_name TEXT NOT NULL,
            data_type TEXT NOT NULL CHECK (data_type IN ('text', 'number', 'select')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (type_id, key)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_type_options (
            option_id TEXT PRIMARY KEY,
            property_id TEXT NOT NULL REFERENCES recurring_event_type_properties(property_id) ON DELETE CASCADE,
            option_key TEXT NOT NULL,
            display_name TEXT NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (property_id, option_key)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_series (
            series_id TEXT PRIMARY KEY,
            type_id TEXT NOT NULL REFERENCES recurring_event_types(type_id) ON DELETE RESTRICT,
            interval_value INTEGER NOT NULL CHECK (interval_value > 0),
            interval_unit TEXT NOT NULL CHECK (interval_unit IN ('day', 'week', 'month')),
            props_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (type_id, props_hash)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_series_property_values (
            series_id TEXT NOT NULL REFERENCES recurring_event_series(series_id) ON DELETE CASCADE,
            property_id TEXT NOT NULL REFERENCES recurring_event_type_properties(property_id) ON DELETE RESTRICT,
            value_text TEXT,
            value_number REAL,
            option_id TEXT REFERENCES recurring_event_type_options(option_id) ON DELETE RESTRICT,
            PRIMARY KEY (series_id, property_id)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_records (
            record_id TEXT PRIMARY KEY,
            series_id TEXT NOT NULL REFERENCES recurring_event_series(series_id) ON DELETE CASCADE,
            executed_on TEXT NOT NULL,
            note TEXT,
            media_id TEXT REFERENCES generated_media(media_id) ON DELETE SET NULL,
            count_contribution INTEGER NOT NULL DEFAULT 1 CHECK (count_contribution >= 0),
            is_start_record INTEGER NOT NULL DEFAULT 0 CHECK (is_start_record IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_event_notification_attempts (
            attempt_id TEXT PRIMARY KEY,
            series_id TEXT NOT NULL REFERENCES recurring_event_series(series_id) ON DELETE CASCADE,
            due_date TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('suppressed', 'sent', 'failed')),
            error_message TEXT,
            attempted_at TEXT NOT NULL,
            UNIQUE (series_id, due_date)
        );
    """)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ret_prop_type "
        "ON recurring_event_type_properties(type_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ret_opt_prop "
        "ON recurring_event_type_options(property_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_res_type "
        "ON recurring_event_series(type_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rer_series_executed "
        "ON recurring_event_records(series_id, executed_on DESC);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rena_series_due "
        "ON recurring_event_notification_attempts(series_id, due_date);"
    )

    conn.execute("PRAGMA user_version = 73;")
    conn.commit()


def run_migration_v74(conn: sqlite3.Connection) -> None:
    """Run migration for version 74 (notification inbox table)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_inbox (
            notification_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            category TEXT NOT NULL CHECK (category IN ('action_required', 'failure')),
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            relative_link TEXT NOT NULL,
            created_at TEXT NOT NULL,
            read_at TEXT,
            web_push_status TEXT NOT NULL CHECK (web_push_status IN ('sent', 'partial_success', 'failed', 'disabled', 'no_subscriptions', 'skipped')),
            web_push_target_count INTEGER NOT NULL DEFAULT 0,
            web_push_success_count INTEGER NOT NULL DEFAULT 0,
            web_push_failure_count INTEGER NOT NULL DEFAULT 0,
            line_status TEXT NOT NULL CHECK (line_status IN ('sent', 'failed', 'disabled', 'not_configured', 'skipped'))
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notification_inbox_created_at "
        "ON notification_inbox(created_at DESC);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notification_inbox_read_at "
        "ON notification_inbox(read_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notification_inbox_category "
        "ON notification_inbox(category);"
    )

    conn.execute("PRAGMA user_version = 74;")
    conn.commit()


def run_migration_v75(conn: sqlite3.Connection) -> None:
    """Record durable per-channel delivery states rather than inferred skips."""
    conn.execute("ALTER TABLE notification_inbox RENAME TO notification_inbox_v74;")
    conn.execute("""
        CREATE TABLE notification_inbox (
            notification_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            category TEXT NOT NULL CHECK (category IN ('action_required', 'failure')),
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            relative_link TEXT NOT NULL,
            created_at TEXT NOT NULL,
            read_at TEXT,
            web_push_status TEXT NOT NULL CHECK (web_push_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'partial_accepted', 'failed', 'unknown')),
            web_push_status_at TEXT,
            web_push_failure_reason TEXT,
            web_push_target_count INTEGER NOT NULL DEFAULT 0,
            web_push_success_count INTEGER NOT NULL DEFAULT 0,
            web_push_failure_count INTEGER NOT NULL DEFAULT 0,
            line_status TEXT NOT NULL CHECK (line_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'failed', 'unknown')),
            line_status_at TEXT,
            line_failure_reason TEXT
        );
    """)
    conn.execute("""
        INSERT INTO notification_inbox (
            notification_id, event_type, target_id, category, title, body,
            relative_link, created_at, read_at, web_push_status, web_push_status_at,
            web_push_failure_reason, web_push_target_count, web_push_success_count,
            web_push_failure_count, line_status, line_status_at, line_failure_reason
        )
        SELECT notification_id, event_type, target_id, category, title, body,
               relative_link, created_at, read_at,
               CASE web_push_status
                   WHEN 'sent' THEN 'accepted'
                   WHEN 'partial_success' THEN 'partial_accepted'
                   WHEN 'failed' THEN 'failed'
                   ELSE 'skipped'
               END,
               created_at,
               CASE web_push_status
                   WHEN 'disabled' THEN 'channel_disabled'
                   WHEN 'no_subscriptions' THEN 'no_active_subscriptions'
                   WHEN 'skipped' THEN 'category_disabled'
                   WHEN 'failed' THEN 'legacy_failure'
                   ELSE NULL
               END,
               web_push_target_count, web_push_success_count, web_push_failure_count,
               CASE line_status
                   WHEN 'sent' THEN 'accepted'
                   WHEN 'failed' THEN 'failed'
                   ELSE 'skipped'
               END,
               created_at,
               CASE line_status
                   WHEN 'disabled' THEN 'channel_disabled'
                   WHEN 'not_configured' THEN 'configuration_missing'
                   WHEN 'skipped' THEN 'category_disabled'
                   WHEN 'failed' THEN 'legacy_failure'
                   ELSE NULL
               END
        FROM notification_inbox_v74;
    """)
    conn.execute("DROP TABLE notification_inbox_v74;")
    conn.execute(
        "CREATE INDEX idx_notification_inbox_created_at "
        "ON notification_inbox(created_at DESC);"
    )
    conn.execute(
        "CREATE INDEX idx_notification_inbox_read_at ON notification_inbox(read_at);"
    )
    conn.execute(
        "CREATE INDEX idx_notification_inbox_category ON notification_inbox(category);"
    )
    conn.execute("PRAGMA user_version = 75;")
    conn.commit()


def run_migration_v76(conn: sqlite3.Connection) -> None:
    """Run migration for version 76 (llm_call_logs.system_prompt column).

    The system prompt sent to the provider was previously neither stored nor
    shown. Storing it alongside the existing prompt/response makes the
    execution log a faithful record of what was actually sent.
    """
    try:
        conn.execute("ALTER TABLE llm_call_logs ADD COLUMN system_prompt TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 76;")
    conn.commit()


def run_migration_v77(conn: sqlite3.Connection) -> None:
    """Run migration for version 77 (memory injection_mode + retrieval catalog).

    - ``memories.injection_mode`` (``relevant`` | ``always``, default
      ``relevant``) controls agent-context injection: ``always`` memories are
      packed into the 400-token budget first, ``relevant`` only on query match.
    - ``retrieval_documents`` is the authoritative search catalog for the
      generic retrieval index. Chroma is a derived vector index; candidates
      are only returned when the catalog entry matches the source of truth
      (content hash, model fingerprint, approval/validity).
    """
    try:
        conn.execute(
            "ALTER TABLE memories ADD COLUMN injection_mode TEXT "
            "DEFAULT 'relevant' "
            "CHECK (injection_mode IN ('relevant', 'always'));"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "UPDATE memories SET injection_mode = 'relevant' "
        "WHERE injection_mode IS NULL;"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS retrieval_documents (
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            model TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            PRIMARY KEY (source_type, source_id)
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_retrieval_documents_model "
        "ON retrieval_documents(model);"
    )
    conn.execute("PRAGMA user_version = 77;")
    conn.commit()


def run_migration_v78(conn: sqlite3.Connection) -> None:
    """Run migration for version 78 (agents.default_vault_ids_json).

    Adds ``agents.default_vault_ids_json`` (JSON list of Vault IDs searched
    by default, e.g. ``["main"]``). Existing rows keep the primary-Vault
    default via the column default; no conversation history is touched.
    """
    try:
        conn.execute(
            "ALTER TABLE agents ADD COLUMN default_vault_ids_json TEXT "
            "NOT NULL DEFAULT '[\"main\"]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 78;")
    conn.commit()


def run_migration_v79(conn: sqlite3.Connection) -> None:
    """Run migration for version 79 (one-shot Task Agent target).

    Adds ``one_shot_jobs.task_id``: the created Task for a dispatched
    ``target_kind='task_agent'`` row, mirroring ``workflow_run_id`` for
    workflow rows. Existing rows backfill to NULL.
    """
    try:
        conn.execute("ALTER TABLE one_shot_jobs ADD COLUMN task_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 79;")
    conn.commit()


def run_migration_v80(conn: sqlite3.Connection) -> None:
    """Run migration for version 80 (agent_sessions.is_ephemeral).

    Adds ``agent_sessions.is_ephemeral`` (0/1 flag for temporary
    conversations). Ephemeral sessions are hidden from the session list,
    excluded from memory extraction, and purged by TTL instead of the
    empty-session rules. Existing rows backfill to 0.
    """
    try:
        conn.execute(
            "ALTER TABLE agent_sessions ADD COLUMN is_ephemeral INTEGER NOT NULL DEFAULT 0;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 80;")
    conn.commit()


def run_migration_v81(conn: sqlite3.Connection) -> None:
    """Run migration for version 81 (llm_call_logs.agent_run_id).

    Adds a nullable, indexed attribution column linking an LLM call to the
    Agent Run that made it. It is separate from ``run_id`` (the CLI
    ``command_runs`` foreign key) and has no foreign key: Agent runs are
    purged independently, and existing log rows stay unattributed rather
    than being guessed from timestamps.
    """
    try:
        conn.execute("ALTER TABLE llm_call_logs ADD COLUMN agent_run_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_llm_call_logs_agent_run_id_started "
        "ON llm_call_logs(agent_run_id, started_at);"
    )
    conn.execute("PRAGMA user_version = 81;")
    conn.commit()


def run_migration_v82(conn: sqlite3.Connection) -> None:
    """Run migration for version 82 (memory review policy).

    ``review_policy`` distinguishes a scheduled review cadence from an
    intentionally permanent memory. Existing rows become ``scheduled`` so
    their date/evidence expiry behavior is unchanged.
    """
    try:
        conn.execute(
            "ALTER TABLE memories ADD COLUMN review_policy TEXT "
            "NOT NULL DEFAULT 'scheduled' "
            "CHECK (review_policy IN ('scheduled', 'permanent'));"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "UPDATE memories SET review_policy = 'scheduled' "
        "WHERE review_policy IS NULL OR review_policy NOT IN ('scheduled', 'permanent');"
    )
    conn.execute("PRAGMA user_version = 82;")
    conn.commit()


def run_migration_v83(conn: sqlite3.Connection) -> None:
    """Run migration for version 83 (backup_run_targets).

    Stores per-target outcomes for a ``--backup`` command run so the execution
    log can show which configured source -> destination pairs completed. Rows
    belong to the parent run and are removed with it.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS backup_run_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL
                REFERENCES command_runs(run_id) ON DELETE CASCADE,
            target_order INTEGER NOT NULL,
            source TEXT NOT NULL,
            destination TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed')),
            error_message TEXT,
            UNIQUE (run_id, target_order)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_backup_run_targets_run_order "
        "ON backup_run_targets(run_id, target_order);"
    )
    conn.execute("PRAGMA user_version = 83;")
    conn.commit()


def run_migration_v84(conn: sqlite3.Connection) -> None:
    """Run migration for version 84 (planner time entries).

    Stores confirmed time records and hidden skip tombstones for the Planner
    weekly time grid. ``source='plan'`` is reserved for the future local-plan
    confirmation flow so adding it later does not require a table rebuild.
    ``planner_record_state`` is the materializer cursor for recurring
    occurrences.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planner_time_entries (
            entry_id TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            note TEXT,
            source TEXT NOT NULL CHECK (source IN (
                'manual', 'recurring', 'activity', 'plan'
            )),
            source_ref TEXT,
            status TEXT NOT NULL CHECK (status IN ('recorded', 'skipped', 'deleted')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (start_at < end_at)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_date_start "
        "ON planner_time_entries(entry_date, start_at);"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_planner_time_entries_source_ref "
        "ON planner_time_entries(source, source_ref) "
        "WHERE source_ref IS NOT NULL;"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planner_record_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            last_processed_date TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("PRAGMA user_version = 84;")
    conn.commit()


def run_migration_v85(conn: sqlite3.Connection) -> None:
    """Run migration for version 85 (allow soft-deleted planner entries).

    Early v84 deployments created ``planner_time_entries`` with only
    ``recorded/skipped``. Rebuild the table with the ``deleted`` tombstone
    state while preserving rows. Fresh v84 databases already have the wider
    CHECK and skip the rebuild.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type = 'table' AND name = 'planner_time_entries'"
    ).fetchone()
    if row is None:
        conn.execute("PRAGMA user_version = 85;")
        conn.commit()
        return
    table_sql = row[0] or ""
    if "'deleted'" in table_sql:
        conn.execute("PRAGMA user_version = 85;")
        conn.commit()
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute(
        "ALTER TABLE planner_time_entries RENAME TO planner_time_entries_v84;"
    )
    conn.execute(
        """
        CREATE TABLE planner_time_entries (
            entry_id TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            note TEXT,
            source TEXT NOT NULL CHECK (source IN (
                'manual', 'recurring', 'activity', 'plan'
            )),
            source_ref TEXT,
            status TEXT NOT NULL CHECK (status IN (
                'recorded', 'skipped', 'deleted'
            )),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (start_at < end_at)
        );
        """
    )
    conn.execute(
        """
        INSERT INTO planner_time_entries (
            entry_id, entry_date, start_at, end_at, title, category, note,
            source, source_ref, status, created_at, updated_at
        )
        SELECT
            entry_id, entry_date, start_at, end_at, title, category, note,
            source, source_ref, status, created_at, updated_at
        FROM planner_time_entries_v84;
        """
    )
    conn.execute("DROP TABLE planner_time_entries_v84;")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_date_start "
        "ON planner_time_entries(entry_date, start_at);"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_planner_time_entries_source_ref "
        "ON planner_time_entries(source, source_ref) "
        "WHERE source_ref IS NOT NULL;"
    )
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA user_version = 85;")
    conn.commit()


def run_migration_v86(conn: sqlite3.Connection) -> None:
    """Run migration for version 86 (planner templates and future plans)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planner_time_templates (
            template_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            category TEXT,
            default_duration_min INTEGER NOT NULL
                CHECK (default_duration_min >= 5 AND default_duration_min % 5 = 0),
            color TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_templates_order "
        "ON planner_time_templates(archived, sort_order, created_at);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planner_time_plans (
            plan_id TEXT PRIMARY KEY,
            plan_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            note TEXT,
            status TEXT NOT NULL
                CHECK (status IN ('planned', 'done', 'skipped', 'expired')),
            record_entry_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (start_at < end_at)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_plans_date_status "
        "ON planner_time_plans(plan_date, status, start_at);"
    )
    conn.execute("PRAGMA user_version = 86;")
    conn.commit()


def run_migration_v87(conn: sqlite3.Connection) -> None:
    """Run migration for version 87 (allow Apple-confirmed planner records)."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type = 'table' AND name = 'planner_time_entries'"
    ).fetchone()
    if row is None:
        conn.execute("PRAGMA user_version = 87;")
        conn.commit()
        return
    table_sql = row[0] or ""
    if "'apple'" in table_sql:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_start_end "
            "ON planner_time_entries(start_at, end_at);"
        )
        conn.execute("PRAGMA user_version = 87;")
        conn.commit()
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute(
        "ALTER TABLE planner_time_entries RENAME TO planner_time_entries_v86;"
    )
    conn.execute(
        """
        CREATE TABLE planner_time_entries (
            entry_id TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            note TEXT,
            source TEXT NOT NULL CHECK (source IN (
                'manual', 'recurring', 'activity', 'plan', 'apple'
            )),
            source_ref TEXT,
            status TEXT NOT NULL CHECK (status IN (
                'recorded', 'skipped', 'deleted'
            )),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (start_at < end_at)
        );
        """
    )
    conn.execute(
        """
        INSERT INTO planner_time_entries (
            entry_id, entry_date, start_at, end_at, title, category, note,
            source, source_ref, status, created_at, updated_at
        )
        SELECT
            entry_id, entry_date, start_at, end_at, title, category, note,
            source, source_ref, status, created_at, updated_at
        FROM planner_time_entries_v86;
        """
    )
    conn.execute("DROP TABLE planner_time_entries_v86;")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_date_start "
        "ON planner_time_entries(entry_date, start_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_start_end "
        "ON planner_time_entries(start_at, end_at);"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_planner_time_entries_source_ref "
        "ON planner_time_entries(source, source_ref) "
        "WHERE source_ref IS NOT NULL;"
    )
    conn.execute("PRAGMA user_version = 87;")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON;")


def run_migration_v88(conn: sqlite3.Connection) -> None:
    """Run migration for version 88 (shared planner/activity categories).

    Creates the user-managed ``categories`` table, seeds the initial 13
    categories with short immutable IDs, and links the planner tables to a
    category by ID. The existing ``category`` name column remains as a display
    cache and is updated on rename.
    """
    from obsidian_ai_hub.planner.categories import (
        backfill_planner_category_ids,
        seed_defaults,
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS categories (
            category_id TEXT PRIMARY KEY,
            stable_key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            color TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            activity_enabled INTEGER NOT NULL DEFAULT 0,
            is_fallback INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_categories_order "
        "ON categories(archived, sort_order);"
    )

    for table in (
        "planner_time_entries",
        "planner_time_plans",
        "planner_time_templates",
    ):
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN category_id TEXT;")
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)

    seed_defaults(conn)
    backfill_planner_category_ids(conn)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_entries_category "
        "ON planner_time_entries(category_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_plans_category "
        "ON planner_time_plans(category_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_planner_time_templates_category "
        "ON planner_time_templates(category_id);"
    )
    conn.execute("PRAGMA user_version = 88;")
    conn.commit()


def run_migration_v89(conn: sqlite3.Connection) -> None:
    """Run migration for version 89 (activity-log category IDs).

    Adds ``activity_logs.category_id`` and the optional category description
    used by the activity classifier prompt. Existing logs are mapped through
    ``stable_key`` first so a category renamed in v88 still resolves.
    """
    from obsidian_ai_hub.planner.categories import (
        backfill_activity_category_ids,
    )

    try:
        conn.execute("ALTER TABLE activity_logs ADD COLUMN category_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE categories ADD COLUMN description TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    backfill_activity_category_ids(conn)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_category_id "
        "ON activity_logs(category_id);"
    )
    conn.execute("PRAGMA user_version = 89;")
    conn.commit()


def run_migration_v90(conn: sqlite3.Connection) -> None:
    """Run migration for version 90 (LINE conversation store).

    LINE exports are ingested as a durable copy in the AI Hub database so that
    person candidates and long-term memory can cite a stable message key even
    after the source export is replaced. ``deleted_at`` is only set when a
    message disappears from inside the coverage range of a newer export.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_rooms (
            room_key TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            kind TEXT,
            coverage_start TEXT,
            coverage_end TEXT,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_exports (
            export_id TEXT PRIMARY KEY,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            sha256 TEXT NOT NULL,
            exported_at TEXT NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            coverage_start TEXT,
            coverage_end TEXT,
            header TEXT,
            imported_at TEXT NOT NULL,
            UNIQUE(room_key, sha256)
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_messages (
            message_key TEXT PRIMARY KEY,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            side TEXT NOT NULL CHECK (side IN ('me', 'them', 'unknown')),
            sender_name TEXT,
            body TEXT NOT NULL DEFAULT '',
            message_kind TEXT NOT NULL DEFAULT 'text'
                CHECK (message_kind IN (
                    'text', 'image', 'video', 'audio', 'sticker',
                    'album', 'call', 'file', 'link', 'other'
                )),
            source_kind TEXT NOT NULL DEFAULT 'export'
                CHECK (source_kind IN ('export', 'ocr')),
            sent_at TEXT,
            sent_at_precision TEXT,
            order_key REAL,
            first_seen_export_id TEXT,
            last_seen_export_id TEXT,
            absent_since_export_id TEXT,
            absence_count INTEGER NOT NULL DEFAULT 0,
            deleted_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_messages_room_time "
        "ON line_messages(room_key, sent_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_messages_sender "
        "ON line_messages(room_key, sender_name);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_messages_deleted "
        "ON line_messages(deleted_at);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_import_runs (
            run_id TEXT PRIMARY KEY,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            source_db TEXT,
            rooms_imported INTEGER NOT NULL DEFAULT 0,
            messages_added INTEGER NOT NULL DEFAULT 0,
            messages_restored INTEGER NOT NULL DEFAULT 0,
            messages_tombstoned INTEGER NOT NULL DEFAULT 0,
            notes TEXT
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_person_identities (
            identity_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            sender_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unresolved'
                CHECK (status IN ('unresolved', 'confirmed')),
            note TEXT,
            created_at TEXT NOT NULL,
            confirmed_at TEXT,
            UNIQUE(person_id, room_key, sender_name)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_identities_lookup "
        "ON line_person_identities(room_key, sender_name);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_bundles (
            bundle_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            covered_start TEXT,
            covered_end TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'processed', 'stale', 'incomplete')),
            processed_hash TEXT,
            processed_at TEXT,
            last_run_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(person_id, room_key, period_start, period_end)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_bundles_person "
        "ON line_bundles(person_id, status);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_bundle_messages (
            bundle_id TEXT NOT NULL REFERENCES line_bundles(bundle_id) ON DELETE CASCADE,
            message_key TEXT NOT NULL REFERENCES line_messages(message_key) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            PRIMARY KEY(bundle_id, message_key)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_bundle_messages_message "
        "ON line_bundle_messages(message_key);"
    )
    conn.execute("PRAGMA user_version = 90;")
    conn.commit()


def run_migration_v91(conn: sqlite3.Connection) -> None:
    """Run migration for version 91 (per-stage LINE bundle processing).

    Candidate extraction and memory extraction have separate lifetimes: the
    first may produce a HITL run while the second produces memory candidates.
    Each stage now records the content hash it consumed, so running one stage
    does not hide the bundle from the other.
    """
    for column in ("candidates_hash", "memories_hash"):
        try:
            conn.execute(f"ALTER TABLE line_bundles ADD COLUMN {column} TEXT;")
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "UPDATE line_bundles SET candidates_hash = processed_hash "
        "WHERE status = 'processed' AND candidates_hash IS NULL;"
    )
    conn.execute(
        "UPDATE line_bundles SET memories_hash = processed_hash "
        "WHERE status = 'processed' AND memories_hash IS NULL;"
    )
    conn.execute("PRAGMA user_version = 91;")
    conn.commit()


def run_migration_v92(conn: sqlite3.Connection) -> None:
    """Run migration for version 92 (reversible ``ignored`` LINE identities).

    ``ignored`` records "this sender is not that person" without deleting the
    row. Keeping the row means suggestions are not recreated on every run, and
    the decision can be reversed later. SQLite cannot alter an inline CHECK, so
    the identity table is rebuilt while foreign keys are disabled.
    """
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_person_identities_v92 (
            identity_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            sender_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unresolved'
                CHECK (status IN ('unresolved', 'confirmed', 'ignored')),
            note TEXT,
            created_at TEXT NOT NULL,
            confirmed_at TEXT,
            UNIQUE(person_id, room_key, sender_name)
        );
        """
    )
    existing = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name='line_person_identities';"
    ).fetchone()
    if existing is not None:
        conn.execute(
            """
            INSERT OR REPLACE INTO line_person_identities_v92 (
                identity_id, person_id, room_key, sender_name, status, note,
                created_at, confirmed_at
            )
            SELECT identity_id, person_id, room_key, sender_name, status, note,
                   created_at, confirmed_at
            FROM line_person_identities;
            """
        )
        conn.execute("DROP TABLE line_person_identities;")
    conn.execute(
        "ALTER TABLE line_person_identities_v92 RENAME TO line_person_identities;"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_identities_lookup "
        "ON line_person_identities(room_key, sender_name);"
    )
    conn.execute("PRAGMA user_version = 92;")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON;")


def run_migration_v93(conn: sqlite3.Connection) -> None:
    """Run migration for version 93 (room-period LINE extraction bundles).

    Candidate and memory extraction already target every confirmed person in
    the room. Keying bundles by ``(room, period)`` instead of
    ``(person, room, period)`` makes that one extraction shared by everyone in
    the room. Existing person bundles are backfilled into the new tables and
    left in place as legacy history for HITL runs and memory provenance.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_room_bundles (
            bundle_id TEXT PRIMARY KEY,
            room_key TEXT NOT NULL REFERENCES line_rooms(room_key) ON DELETE CASCADE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            person_set_hash TEXT NOT NULL,
            stage_key TEXT NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            covered_start TEXT,
            covered_end TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'processed', 'stale', 'incomplete')),
            candidates_hash TEXT,
            memories_hash TEXT,
            processed_at TEXT,
            last_run_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(room_key, period_start, period_end)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_room_bundles_room "
        "ON line_room_bundles(room_key, status);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_room_bundle_messages (
            bundle_id TEXT NOT NULL
                REFERENCES line_room_bundles(bundle_id) ON DELETE CASCADE,
            message_key TEXT NOT NULL
                REFERENCES line_messages(message_key) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            PRIMARY KEY(bundle_id, message_key)
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_room_bundle_messages_message "
        "ON line_room_bundle_messages(message_key);"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_room_bundle_people (
            bundle_id TEXT NOT NULL
                REFERENCES line_room_bundles(bundle_id) ON DELETE CASCADE,
            person_id TEXT NOT NULL
                REFERENCES people(person_id) ON DELETE CASCADE,
            display_name TEXT NOT NULL,
            PRIMARY KEY(bundle_id, person_id)
        );
        """
    )

    rows = conn.execute(
        """
        SELECT bundle_id, person_id, room_key, period_start, period_end,
               content_hash, covered_start, covered_end,
               candidates_hash, memories_hash, status
        FROM line_bundles
        ORDER BY room_key, period_start, period_end, person_id
        """
    ).fetchall()
    groups: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
    for row in rows:
        key = (row["room_key"], row["period_start"], row["period_end"])
        groups.setdefault(key, []).append(row)

    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    from obsidian_ai_hub.line.bundles import (
        make_content_hash,
        make_person_set_hash,
        make_room_bundle_id,
        make_stage_key,
    )

    bundle_inserts: list[tuple] = []
    message_inserts: list[tuple] = []
    people_inserts: list[tuple] = []
    for (room_key, period_start, period_end), group in groups.items():
        confirmed_map = {
            row["person_id"]: row["display_name"]
            for row in conn.execute(
                """
                SELECT i.person_id, p.display_name
                FROM line_person_identities i
                JOIN people p ON p.person_id = i.person_id
                WHERE i.room_key = ? AND i.status = 'confirmed'
                """,
                (room_key,),
            )
        }
        person_ids = sorted(confirmed_map)
        if not person_ids:
            continue
        legacy_ids = [row["bundle_id"] for row in group]
        placeholders = ", ".join("?" for _ in legacy_ids)
        key_rows = conn.execute(
            f"""
            SELECT m.message_key
            FROM line_bundle_messages bm
            JOIN line_messages m ON m.message_key = bm.message_key
            WHERE bm.bundle_id IN ({placeholders})
              AND m.deleted_at IS NULL
              AND m.source_kind = 'export'
              AND m.sent_at IS NOT NULL
            GROUP BY m.message_key
            ORDER BY m.sent_at, m.order_key
            """,
            legacy_ids,
        ).fetchall()
        message_keys = [row["message_key"] for row in key_rows]
        if not message_keys:
            continue
        content_hash = make_content_hash(message_keys)
        person_set_hash = make_person_set_hash(person_ids)
        stage_key = make_stage_key(content_hash, person_set_hash)

        legacy_person_ids = {row["person_id"] for row in group}
        people_unchanged = legacy_person_ids == set(person_ids)
        candidates_done = people_unchanged and all(
            row["candidates_hash"] == row["content_hash"] for row in group
        )
        memories_done = people_unchanged and all(
            row["memories_hash"] == row["content_hash"] for row in group
        )
        status = "processed" if candidates_done and memories_done else "pending"
        covered_start = max(
            (row["covered_start"] for row in group if row["covered_start"]),
            default=None,
        )
        covered_end = min(
            (row["covered_end"] for row in group if row["covered_end"]),
            default=None,
        )
        bundle_id = make_room_bundle_id(room_key, period_start, period_end)

        bundle_inserts.append(
            (
                bundle_id,
                room_key,
                period_start,
                period_end,
                content_hash,
                person_set_hash,
                stage_key,
                len(message_keys),
                covered_start,
                covered_end,
                status,
                stage_key if candidates_done else None,
                stage_key if memories_done else None,
                timestamp if status == "processed" else None,
                timestamp,
                timestamp,
            )
        )
        message_inserts.extend(
            (bundle_id, message_key, position)
            for position, message_key in enumerate(message_keys)
        )
        people_inserts.extend(
            (bundle_id, person_id, confirmed_map[person_id])
            for person_id in person_ids
        )

    conn.executemany(
        """
        INSERT OR IGNORE INTO line_room_bundles (
            bundle_id, room_key, period_start, period_end, content_hash,
            person_set_hash, stage_key, message_count, covered_start,
            covered_end, status, candidates_hash, memories_hash,
            processed_at, last_run_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        bundle_inserts,
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO line_room_bundle_messages (
            bundle_id, message_key, position
        ) VALUES (?, ?, ?)
        """,
        message_inserts,
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO line_room_bundle_people (
            bundle_id, person_id, display_name
        ) VALUES (?, ?, ?)
        """,
        people_inserts,
    )

    conn.execute("PRAGMA user_version = 93;")
    conn.commit()


def run_migration_v94(conn: sqlite3.Connection) -> None:
    """Run migration for version 94 (ntfy notification channel).

    ntfy is added as an additional external channel; Web Push and LINE data
    remain unchanged. Existing notifications did not have an ntfy attempt, so
    they are recorded as intentionally skipped rather than failed.
    """
    statements = (
        "ALTER TABLE notification_settings ADD COLUMN ntfy_enabled INTEGER NOT NULL DEFAULT 0;",
        "ALTER TABLE notification_settings ADD COLUMN ntfy_action_required INTEGER NOT NULL DEFAULT 0;",
        "ALTER TABLE notification_settings ADD COLUMN ntfy_failure INTEGER NOT NULL DEFAULT 0;",
        "ALTER TABLE notification_inbox ADD COLUMN ntfy_status TEXT NOT NULL DEFAULT 'pending' "
        "CHECK (ntfy_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'failed', 'unknown'));",
        "ALTER TABLE notification_inbox ADD COLUMN ntfy_status_at TEXT;",
        "ALTER TABLE notification_inbox ADD COLUMN ntfy_failure_reason TEXT;",
    )
    for statement in statements:
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)

    conn.execute(
        """
        UPDATE notification_inbox
        SET ntfy_status = 'skipped',
            ntfy_status_at = created_at,
            ntfy_failure_reason = 'channel_not_available_at_creation'
        WHERE ntfy_status = 'pending' AND ntfy_status_at IS NULL;
        """
    )
    conn.execute("PRAGMA user_version = 94;")
    conn.commit()


def run_migration_v95(conn: sqlite3.Connection) -> None:
    """Run migration for version 95 (NEWS selection marks and notes).

    NEWS articles live in the external read-only PostgreSQL database, so the
    user's candidate/selected mark and free-form note are stored locally,
    keyed by the external article id. No article content is copied.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS news_marks (
            article_id TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK (status IN ('candidate', 'selected')),
            note TEXT,
            marked_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_news_marks_status ON news_marks(status);"
    )
    conn.execute("PRAGMA user_version = 95;")
    conn.commit()


def run_migration_v72(conn: sqlite3.Connection) -> None:
    """Run migration for version 72 (notification_settings and web_push_subscriptions tables)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            web_push_enabled INTEGER NOT NULL DEFAULT 0,
            line_enabled INTEGER NOT NULL DEFAULT 0,
            web_push_action_required INTEGER NOT NULL DEFAULT 0,
            web_push_failure INTEGER NOT NULL DEFAULT 0,
            line_action_required INTEGER NOT NULL DEFAULT 0,
            line_failure INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
    """)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO notification_settings (
            id, web_push_enabled, line_enabled,
            web_push_action_required, web_push_failure,
            line_action_required, line_failure, updated_at
        ) VALUES (1, 0, 0, 0, 0, 0, 0, ?)
        ON CONFLICT(id) DO NOTHING;
        """,
        (now,),
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS web_push_subscriptions (
            subscription_id TEXT PRIMARY KEY,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            user_agent TEXT,
            status TEXT NOT NULL CHECK (status IN ('active', 'inactive')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_web_push_subscriptions_status "
        "ON web_push_subscriptions(status);"
    )
    conn.execute("PRAGMA user_version = 72;")
    conn.commit()


def run_migration_v51(conn: sqlite3.Connection) -> None:
    """Run migration for version 51 (planner proposal rejection feedback).

    Adds dedicated columns so a rejection reason key and an optional free-text
    comment are stored separately from ``external_result`` (which stays the
    Apple write result on promotion).
    """
    for statement in (
        "ALTER TABLE planner_proposals ADD COLUMN rejection_reason TEXT;",
        "ALTER TABLE planner_proposals ADD COLUMN rejection_comment TEXT;",
    ):
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 51;")
    conn.commit()


def run_migration_v49(conn: sqlite3.Connection) -> None:
    """Run migration for version 49 (per-session OpenCode model)."""
    try:
        conn.execute("ALTER TABLE coding_sessions ADD COLUMN opencode_model TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 49;")
    conn.commit()


def run_migration_v50(conn: sqlite3.Connection) -> None:
    """Run migration for version 50 (project-grounded research mode)."""
    for statement in (
        "ALTER TABLE research_themes ADD COLUMN project_id INTEGER;",
        "ALTER TABLE research_jobs ADD COLUMN project_id INTEGER;",
    ):
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rt_project_id ON research_themes(project_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rj_project_id ON research_jobs(project_id)"
    )
    conn.execute("PRAGMA user_version = 50;")
    conn.commit()


def run_migration_v48(conn: sqlite3.Connection) -> None:
    """Run migration for version 48 (Scheduler Job rename + one-shot queue).

    - Recreate ``task_state`` as ``job_state`` (``task_id`` -> ``job_id``),
      copy existing rows, then drop the old table. Scheduler execution state
      is preserved; old table/SQL must not remain.
    - Create ``one_shot_jobs`` queue for run-once jobs with
      queued/running/succeeded/failed/cancelled/interrupted states,
      registration source, timing, exit code, per-segment output, and indexes
      on due-date and completion time.
    """
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    if "job_state" not in tables:
        conn.execute("""
            CREATE TABLE job_state (
                job_id TEXT PRIMARY KEY,
                last_check_at TEXT NOT NULL,
                consecutive_empty_count INTEGER NOT NULL DEFAULT 0,
                last_processed_at TEXT,
                last_error_at TEXT,
                last_error_message TEXT,
                last_error_type TEXT,
                processed_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
        """)
    if "task_state" in tables:
        conn.execute("""
            INSERT OR REPLACE INTO job_state (
                job_id, last_check_at, consecutive_empty_count,
                last_processed_at, last_error_at, last_error_message, last_error_type,
                processed_count, skipped_count, failed_count, updated_at
            ) SELECT task_id, last_check_at, consecutive_empty_count,
                last_processed_at, last_error_at, last_error_message, last_error_type,
                processed_count, skipped_count, failed_count, updated_at
            FROM task_state;
        """)
        conn.execute("DROP TABLE task_state;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS one_shot_jobs (
            job_id TEXT PRIMARY KEY,
            command TEXT NOT NULL,
            run_at_utc TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            agent_id TEXT,
            session_id TEXT,
            run_id TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            exit_code INTEGER,
            segments_json TEXT NOT NULL DEFAULT '[]',
            output_truncated INTEGER NOT NULL DEFAULT 0,
            error_summary TEXT
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_one_shot_jobs_status_run_at"
        " ON one_shot_jobs(status, run_at_utc);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_one_shot_jobs_finished_at"
        " ON one_shot_jobs(finished_at);"
    )
    conn.execute("PRAGMA user_version = 48;")
    conn.commit()


def run_migration_v47(db: sqlite3.Connection) -> None:
    """Run migration for version 47 (research_suggestion_requests table for research proposal idempotency)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS research_suggestion_requests (
            request_key TEXT PRIMARY KEY,
            theme_id TEXT NOT NULL REFERENCES research_themes(theme_id) ON DELETE CASCADE,
            hitl_run_id TEXT NOT NULL REFERENCES hitl_runs(run_id) ON DELETE CASCADE,
            created_at TEXT NOT NULL
        );
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_suggestion_requests_created "
        "ON research_suggestion_requests(created_at);"
    )
    db.execute("PRAGMA user_version = 47")
    db.commit()


def run_migration_v45(db: sqlite3.Connection) -> None:
    """Run migration for version 45 (ACP transport support in coding_sessions and coding_runs)."""
    # 1. Add transport & ACP columns to coding_sessions
    try:
        db.execute("ALTER TABLE coding_sessions ADD COLUMN transport TEXT NOT NULL DEFAULT 'direct_cli';")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        db.execute("ALTER TABLE coding_sessions ADD COLUMN acp_session_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        db.execute("ALTER TABLE coding_sessions ADD COLUMN acp_profile_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    # Backfill existing session transport
    db.execute("UPDATE coding_sessions SET transport = 'direct_cli' WHERE transport IS NULL OR transport = '';")

    # 2. Add transport & ACP columns to coding_runs
    for col_def in (
        "transport TEXT NOT NULL DEFAULT 'direct_cli'",
        "acp_session_id TEXT",
        "acp_profile_id TEXT",
        "acp_version TEXT",
        "acp_capabilities_json TEXT",
        "acp_resume_mode TEXT",
        "acp_stop_reason TEXT",
    ):
        try:
            db.execute(f"ALTER TABLE coding_runs ADD COLUMN {col_def};")
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)

    db.execute("UPDATE coding_runs SET transport = 'direct_cli' WHERE transport IS NULL OR transport = '';")

    db.execute("PRAGMA user_version = 45")
    db.commit()


def run_migration_v46(db: sqlite3.Connection) -> None:
    """Run migration for version 46 (ACP elicitation wait table for cross-process HITL handoff)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS acp_elicitation_waits (
            hitl_run_id TEXT PRIMARY KEY,
            coding_run_id TEXT NOT NULL,
            elicitation_request_id TEXT NOT NULL,
            connection_token TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'waiting',
            heartbeat_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_acp_elicitation_waits_coding_run "
        "ON acp_elicitation_waits(coding_run_id);"
    )

    db.execute("PRAGMA user_version = 46")
    db.commit()


def run_migration_v14(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 14 (research_jobs output columns)."""
    try:
        conn.execute("ALTER TABLE research_jobs ADD COLUMN output_path TEXT;")
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute(
            "ALTER TABLE research_jobs ADD COLUMN is_published INTEGER NOT NULL DEFAULT 0;"
        )
    except sqlite3.OperationalError:
        pass
    conn.execute("PRAGMA user_version = 14;")
    conn.commit()


def _ignore_duplicate_schema_object(err: sqlite3.OperationalError) -> None:
    """Raise unless the error is a duplicate-column or duplicate-index error."""
    msg = str(err)
    if "duplicate column name" in msg or "already exists" in msg:
        return
    raise err


def run_migration_v15(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 15 (generic question model + research theme origin/hitl_run_id)."""
    # hitl_runs: add title and description
    try:
        conn.execute("ALTER TABLE hitl_runs ADD COLUMN title TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE hitl_runs ADD COLUMN description TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    # hitl_questions: add sequence, title, prompt, context_json
    try:
        conn.execute(
            "ALTER TABLE hitl_questions ADD COLUMN sequence INTEGER NOT NULL DEFAULT 0;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE hitl_questions ADD COLUMN title TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE hitl_questions ADD COLUMN prompt TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE hitl_questions ADD COLUMN context_json TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hitl_questions_set_seq ON hitl_questions(run_id, question_set_id, sequence);"
    )
    # research_themes: add origin and hitl_run_id
    try:
        conn.execute("ALTER TABLE research_themes ADD COLUMN origin TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE research_themes ADD COLUMN hitl_run_id TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 15;")
    conn.commit()


def run_migration_v16(conn: sqlite3.Connection) -> None:
    """Run migration for version 16 (hitl_runs.display_type TEXT column)."""
    try:
        conn.execute("ALTER TABLE hitl_runs ADD COLUMN display_type TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 16;")
    conn.commit()


def run_migration_v17(conn: sqlite3.Connection) -> None:
    """Run migration for version 17 (research_themes HITL feedback columns).

    Feedback is only populated for auto_suggestion themes that flow through the
    HITL confirmation (research.run_approved_suggestion).
    """
    for column in (
        "feedback_decision",
        "feedback_reason",
        "feedback_comment",
        "feedback_at",
    ):
        try:
            conn.execute(f"ALTER TABLE research_themes ADD COLUMN {column} TEXT;")
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rt_feedback_decision_at "
        "ON research_themes(feedback_decision, feedback_at);"
    )
    conn.execute("PRAGMA user_version = 17;")
    conn.commit()


def run_migration_v39(db: sqlite3.Connection) -> None:
    """Run migration for version 39 (person property definitions, options, aliases, and values)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_definitions (
            property_definition_id TEXT PRIMARY KEY,
            key TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            data_type TEXT NOT NULL CHECK (data_type IN ('text', 'date', 'number', 'boolean', 'select')),
            cardinality TEXT NOT NULL CHECK (cardinality IN ('single', 'multiple')),
            source_type TEXT NOT NULL CHECK (source_type IN ('database', 'vault')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_definition_aliases (
            alias_id TEXT PRIMARY KEY,
            property_definition_id TEXT NOT NULL REFERENCES person_property_definitions(property_definition_id) ON DELETE CASCADE,
            alias_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_options (
            option_id TEXT PRIMARY KEY,
            property_definition_id TEXT NOT NULL REFERENCES person_property_definitions(property_definition_id) ON DELETE CASCADE,
            option_key TEXT NOT NULL,
            display_name TEXT NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (property_definition_id, option_key)
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_option_aliases (
            alias_id TEXT PRIMARY KEY,
            option_id TEXT NOT NULL REFERENCES person_property_options(option_id) ON DELETE CASCADE,
            alias_value TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (option_id, alias_value)
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_values (
            property_value_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            property_definition_id TEXT NOT NULL REFERENCES person_property_definitions(property_definition_id) ON DELETE CASCADE,
            source_type TEXT NOT NULL CHECK (source_type IN ('database', 'vault')),
            value_text TEXT,
            value_date TEXT,
            value_number REAL,
            value_boolean INTEGER CHECK (value_boolean IS NULL OR value_boolean IN (0, 1)),
            option_id TEXT REFERENCES person_property_options(option_id) ON DELETE RESTRICT,
            valid_from TEXT,
            valid_until TEXT,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_from <= valid_until)
        );
    """)

    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_person ON person_property_values(person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_definition ON person_property_values(property_definition_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_text_period ON person_property_values(property_definition_id, value_text, valid_from, valid_until);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_date_period ON person_property_values(property_definition_id, value_date, valid_from, valid_until);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_number_period ON person_property_values(property_definition_id, value_number, valid_from, valid_until);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_bool_period ON person_property_values(property_definition_id, value_boolean, valid_from, valid_until);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_option_period ON person_property_values(property_definition_id, option_id, valid_from, valid_until);"
    )

    db.execute("PRAGMA user_version = 39")
    db.commit()


def run_migration_v40(db: sqlite3.Connection) -> None:
    """Run migration for version 40 (principal_person_settings table for Principal Person context)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS principal_person_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    db.execute("PRAGMA user_version = 40")
    db.commit()


def run_migration_v41(db: sqlite3.Connection) -> None:
    """Run migration for version 41 (memories.scope, memory_people table, and person_summary_extraction_logs table)."""
    try:
        db.execute(
            "ALTER TABLE memories ADD COLUMN scope TEXT DEFAULT 'user' CHECK (scope IS NULL OR scope IN ('user', 'person'));"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    # Fill existing rows with scope='user' if null
    db.execute("UPDATE memories SET scope = 'user' WHERE scope IS NULL;")

    db.execute("""
        CREATE TABLE IF NOT EXISTS memory_people (
            memory_id TEXT NOT NULL REFERENCES memories(memory_id) ON DELETE CASCADE,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            PRIMARY KEY (memory_id, person_id)
        );
    """)

    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_memory_people_person ON memory_people(person_id);"
    )

    db.execute("""
        CREATE TABLE IF NOT EXISTS person_summary_extraction_logs (
            summary_id TEXT NOT NULL REFERENCES summaries(summary_id) ON DELETE CASCADE,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            content_hash TEXT NOT NULL,
            processed_at TEXT NOT NULL,
            PRIMARY KEY (summary_id, person_id)
        );
    """)

    db.execute("PRAGMA user_version = 41")
    db.commit()


def get_date_bounds(d_str: str | None) -> tuple[str | None, str | None]:
    if not d_str or not str(d_str).strip():
        return None, None
    s = str(d_str).strip().replace("/", "-")
    parts = s.split("-")
    if len(parts) == 1 and re.match(r"^\d{4}$", parts[0]):
        y = int(parts[0])
        return f"{y:04d}-01-01", f"{y:04d}-12-31"
    elif len(parts) == 2 and re.match(r"^\d{4}$", parts[0]) and re.match(r"^\d{1,2}$", parts[1]):
        y, m = int(parts[0]), int(parts[1])
        if 1 <= m <= 12:
            last_day = calendar.monthrange(y, m)[1]
            return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last_day:02d}"
    elif len(parts) == 3 and re.match(r"^\d{4}$", parts[0]) and re.match(r"^\d{1,2}$", parts[1]) and re.match(r"^\d{1,2}$", parts[2]):
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        if 1 <= m <= 12:
            last_day = calendar.monthrange(y, m)[1]
            if 1 <= d <= last_day:
                formatted = f"{y:04d}-{m:02d}-{d:02d}"
                return formatted, formatted
    return None, None


def run_migration_v42(db: sqlite3.Connection) -> None:
    """Run migration for version 42 (person_property_values rebuild with partial date boundary columns & new CHECK constraint)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_property_values_v42 (
            property_value_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            property_definition_id TEXT NOT NULL REFERENCES person_property_definitions(property_definition_id) ON DELETE CASCADE,
            source_type TEXT NOT NULL CHECK (source_type IN ('database', 'vault')),
            value_text TEXT,
            value_date TEXT,
            value_date_min TEXT,
            value_date_max TEXT,
            value_number REAL,
            value_boolean INTEGER CHECK (value_boolean IS NULL OR value_boolean IN (0, 1)),
            option_id TEXT REFERENCES person_property_options(option_id) ON DELETE RESTRICT,
            valid_from TEXT,
            valid_from_min TEXT,
            valid_until TEXT,
            valid_until_max TEXT,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (valid_from_min IS NULL OR valid_until_max IS NULL OR valid_from_min <= valid_until_max)
        );
    """)

    cursor = db.cursor()
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='person_property_values';"
    )
    if cursor.fetchone() is not None:
        cursor.execute("""
            SELECT property_value_id, person_id, property_definition_id, source_type,
                   value_text, value_date, value_number, value_boolean, option_id,
                   valid_from, valid_until, note, created_at, updated_at
            FROM person_property_values
        """)
        rows = cursor.fetchall()
        for r in rows:
            v_date_min, v_date_max = get_date_bounds(r["value_date"])
            v_from_min, _ = get_date_bounds(r["valid_from"])
            _, v_until_max = get_date_bounds(r["valid_until"])

            db.execute(
                """
                INSERT INTO person_property_values_v42 (
                    property_value_id, person_id, property_definition_id, source_type,
                    value_text, value_date, value_date_min, value_date_max,
                    value_number, value_boolean, option_id,
                    valid_from, valid_from_min, valid_until, valid_until_max,
                    note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["property_value_id"],
                    r["person_id"],
                    r["property_definition_id"],
                    r["source_type"],
                    r["value_text"],
                    r["value_date"],
                    v_date_min,
                    v_date_max,
                    r["value_number"],
                    r["value_boolean"],
                    r["option_id"],
                    r["valid_from"],
                    v_from_min,
                    r["valid_until"],
                    v_until_max,
                    r["note"],
                    r["created_at"],
                    r["updated_at"],
                ),
            )

        db.execute("DROP TABLE person_property_values;")

    db.execute("ALTER TABLE person_property_values_v42 RENAME TO person_property_values;")

    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_person ON person_property_values(person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_definition ON person_property_values(property_definition_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_text_period ON person_property_values(property_definition_id, value_text, valid_from_min, valid_until_max);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_date_period ON person_property_values(property_definition_id, value_date_min, value_date_max, valid_from_min, valid_until_max);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_number_period ON person_property_values(property_definition_id, value_number, valid_from_min, valid_until_max);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_bool_period ON person_property_values(property_definition_id, value_boolean, valid_from_min, valid_until_max);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_option_period ON person_property_values(property_definition_id, option_id, valid_from_min, valid_until_max);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ppv_def_bounds ON person_property_values(property_definition_id, valid_from_min, valid_until_max);"
    )

    db.execute("PRAGMA user_version = 42")
    db.commit()


def run_migration_v43(db: sqlite3.Connection) -> None:
    """Run migration for version 43 (person_relations rebuild with partial date boundary columns & new CHECK constraint)."""
    # Rebuilding drops person_relations while person_relation_evidence holds a
    # foreign key to it; disable FK enforcement for the rebuild (restored below).
    db.execute("PRAGMA foreign_keys = OFF;")
    db.execute("""
        CREATE TABLE IF NOT EXISTS person_relations_v43 (
            relation_id TEXT PRIMARY KEY,
            subject_person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            object_person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
            relation_type_id TEXT NOT NULL REFERENCES person_relation_types(relation_type_id) ON DELETE RESTRICT,
            started_on TEXT,
            started_on_min TEXT,
            ended_on TEXT,
            ended_on_max TEXT,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (subject_person_id != object_person_id),
            CHECK (started_on_min IS NULL OR ended_on_max IS NULL OR started_on_min <= ended_on_max)
        );
    """)

    cursor = db.cursor()
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='person_relations';"
    )
    if cursor.fetchone() is not None:
        cursor.execute("""
            SELECT relation_id, subject_person_id, object_person_id, relation_type_id,
                   started_on, ended_on, note, created_at, updated_at
            FROM person_relations
        """)
        rows = cursor.fetchall()
        for r in rows:
            s_min, _ = get_partial_date_bounds(r["started_on"])
            _, e_max = get_partial_date_bounds(r["ended_on"])

            db.execute(
                """
                INSERT INTO person_relations_v43 (
                    relation_id, subject_person_id, object_person_id, relation_type_id,
                    started_on, started_on_min, ended_on, ended_on_max,
                    note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["relation_id"],
                    r["subject_person_id"],
                    r["object_person_id"],
                    r["relation_type_id"],
                    r["started_on"],
                    s_min,
                    r["ended_on"],
                    e_max,
                    r["note"],
                    r["created_at"],
                    r["updated_at"],
                ),
            )

        db.execute("DROP TABLE person_relations;")

    db.execute("ALTER TABLE person_relations_v43 RENAME TO person_relations;")

    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_person_relations_unique_period "
        "ON person_relations (relation_type_id, subject_person_id, object_person_id, COALESCE(started_on, ''), COALESCE(ended_on, ''));"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_subject ON person_relations(subject_person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_object ON person_relations(object_person_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_person_relations_type ON person_relations(relation_type_id);"
    )

    db.execute("PRAGMA user_version = 43")
    db.commit()
    db.execute("PRAGMA foreign_keys = ON;")


def run_migration_v44(db: sqlite3.Connection) -> None:
    """Run migration for version 44 (Task Agent MVP tables + capability seed)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS task_agent_tasks (
            task_id TEXT PRIMARY KEY,
            prompt_text TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN (
                'queued', 'planning', 'waiting_user', 'waiting_approval',
                'ready', 'running', 'waiting_reapproval', 'cancelling',
                'interrupted', 'completed', 'failed', 'cancelled'
            )),
            current_plan_id TEXT,
            worker_instance_id TEXT,
            active_child_kind TEXT,
            active_child_run_id TEXT,
            result_summary TEXT,
            error_summary TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS task_agent_plans (
            plan_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES task_agent_tasks(task_id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            plan_json TEXT NOT NULL,
            approval_policy_snapshot TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN (
                'pending', 'approved', 'rejected', 'superseded'
            )),
            rejection_reason TEXT,
            created_at TEXT NOT NULL,
            decided_at TEXT,
            UNIQUE (task_id, version)
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS task_agent_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL REFERENCES task_agent_tasks(task_id) ON DELETE CASCADE,
            seq INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (task_id, seq)
        );
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS task_agent_capabilities (
            capability_key TEXT PRIMARY KEY,
            adapter_kind TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            approval_policy TEXT NOT NULL CHECK (approval_policy IN ('auto', 'plan_required')),
            updated_at TEXT NOT NULL
        );
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_status "
        "ON task_agent_tasks(status);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_worker "
        "ON task_agent_tasks(worker_instance_id);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_tasks_finished "
        "ON task_agent_tasks(finished_at);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_plans_task "
        "ON task_agent_plans(task_id, version);"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_task_agent_events_task "
        "ON task_agent_events(task_id, seq);"
    )

    # Idempotent seed of the code-defined catalog. The DB owns only `enabled`
    # and `approval_policy`, so the seed never overwrites those two columns.
    now = datetime.now(timezone.utc).isoformat()
    for definition in get_capability_definitions():
        db.execute(
            """
            INSERT INTO task_agent_capabilities (
                capability_key, adapter_kind, enabled, approval_policy, updated_at
            ) VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(capability_key) DO UPDATE SET
                adapter_kind=excluded.adapter_kind,
                updated_at=excluded.updated_at
            """,
            (
                definition.key,
                definition.adapter_kind,
                definition.default_approval_policy,
                now,
            ),
        )

    db.execute("PRAGMA user_version = 44")
    db.commit()


def run_migration_v18(conn: sqlite3.Connection) -> None:
    """Run migration for version 18 (line_webhook_events table for LINE Webhook foundation)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS line_webhook_events (
            event_id TEXT PRIMARY KEY,
            dedup_key TEXT UNIQUE NOT NULL,
            webhook_event_id TEXT,
            event_type TEXT,
            status TEXT NOT NULL,
            payload_json TEXT,
            delivery_count INTEGER NOT NULL DEFAULT 1,
            received_at TEXT NOT NULL,
            last_received_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_webhook_received_at ON line_webhook_events(received_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_line_webhook_dedup_key ON line_webhook_events(dedup_key);"
    )
    conn.execute("PRAGMA user_version = 18;")
    conn.commit()


def run_migration_v19(conn: sqlite3.Connection) -> None:
    """Run migration for version 19 (task_state table for aggregated task status).

    Task state aggregates per-task status for high-frequency scheduled commands
    (e.g. minutely merge_inbox). Empty runs do not create command_runs rows;
    instead their outcome is folded into a single task_state row so the
    individual execution history is not flooded with no-op runs.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS task_state (
            task_id TEXT PRIMARY KEY,
            last_check_at TEXT NOT NULL,
            consecutive_empty_count INTEGER NOT NULL DEFAULT 0,
            last_processed_at TEXT,
            last_error_at TEXT,
            last_error_message TEXT,
            last_error_type TEXT,
            processed_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("PRAGMA user_version = 19;")
    conn.commit()


def run_migration_v21(conn: sqlite3.Connection) -> None:
    """Run migration for version 21 (AI agent tables: agents, agent_sessions, agent_messages, agent_runs)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agents (
            agent_id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            system_prompt TEXT NOT NULL,
            provider TEXT,
            model TEXT,
            tool_ids_json TEXT NOT NULL DEFAULT '[]',
            advanced_params_json TEXT NOT NULL DEFAULT '{}',
            delegate_agent_ids_json TEXT NOT NULL DEFAULT '[]',
            default_vault_ids_json TEXT NOT NULL DEFAULT '["main"]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_sessions (
            session_id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(agent_id) REFERENCES agents(agent_id) ON DELETE CASCADE
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_messages (
            message_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES agent_sessions(session_id) ON DELETE CASCADE,
            UNIQUE(session_id, sequence)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_runs (
            run_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            user_message_id TEXT NOT NULL,
            assistant_message_id TEXT,
            status TEXT NOT NULL,
            used_tools_json TEXT NOT NULL DEFAULT '[]',
            created_hitl_run_ids_json TEXT NOT NULL DEFAULT '[]',
            error_message TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY(session_id) REFERENCES agent_sessions(session_id) ON DELETE CASCADE,
            FOREIGN KEY(user_message_id) REFERENCES agent_messages(message_id) ON DELETE CASCADE,
            FOREIGN KEY(assistant_message_id) REFERENCES agent_messages(message_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_sessions_agent_id ON agent_sessions(agent_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_messages_session_seq ON agent_messages(session_id, sequence);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_runs_session_id ON agent_runs(session_id);"
    )

    conn.execute("PRAGMA user_version = 21;")
    conn.commit()


def run_migration_v22(conn: sqlite3.Connection) -> None:
    """Run migration for version 22 (agent_runs.tool_calls_json for detailed tool call history)."""
    try:
        conn.execute(
            "ALTER TABLE agent_runs ADD COLUMN tool_calls_json TEXT NOT NULL DEFAULT '[]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 22;")
    conn.commit()


def run_migration_v23(conn: sqlite3.Connection) -> None:
    """Run migration for version 23 (agent advanced params + prompt templates).

    - agents.advanced_params_json: JSON for max_tokens and reasoning.effort.
      Stored as {"max_tokens": int, "reasoning": {"effort": str}}.
      Single `max_tokens` value is mapped by LangChain to max_completion_tokens
      or max_output_tokens (Responses API) and to num_predict (Ollama).
    - agent_prompt_templates: per-agent named prompt snippets, inserted by
      replacing the chat input when selected. Phase 1 is plain text only;
      variable expansion is deferred to phase 2.
    """
    try:
        conn.execute(
            "ALTER TABLE agents ADD COLUMN advanced_params_json TEXT NOT NULL DEFAULT '{}';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_prompt_templates (
            template_id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            name TEXT NOT NULL,
            content TEXT NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(agent_id) REFERENCES agents(agent_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_apt_agent_order ON agent_prompt_templates(agent_id, display_order);"
    )
    conn.execute("PRAGMA user_version = 23;")
    conn.commit()


def run_migration_v24(conn: sqlite3.Connection) -> None:
    """Run migration for version 24 (agent_messages.attachments_json for multimodal chat).

    Stores user-uploaded image attachments as a JSON array of
    ``{"name": str, "mime_type": str, "data": str (base64 data URL body)}``
    records so they can be replayed to the LLM in subsequent turns and shown
    back to the user in the chat history. Empty list ``'[]'`` means no images.
    Mirrors the additive patterns used for ``agent_runs.tool_calls_json``
    (v22) and ``agents.advanced_params_json`` (v23).
    """
    try:
        conn.execute(
            "ALTER TABLE agent_messages ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 24;")
    conn.commit()


def run_migration_v25(conn: sqlite3.Connection) -> None:
    """Run migration for version 25 (agents/agents_sessions pinned_at).

    Adds ``pinned_at TEXT`` (ISO-8601, nullable) to both tables. Null means
    unpinned; a timestamp means pinned. Used to sort pinned items first
    (pinned_at DESC) in list queries.
    """
    try:
        conn.execute("ALTER TABLE agents ADD COLUMN pinned_at TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute("ALTER TABLE agent_sessions ADD COLUMN pinned_at TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 25;")
    conn.commit()


def run_migration_v26(conn: sqlite3.Connection) -> None:
    """Run migration for version 26 (agent_sessions title_is_edited flag).

    Adds ``title_is_edited INTEGER NOT NULL DEFAULT 0`` to ``agent_sessions``.
    Flag is set to 1 when a user explicitly edits the title, preventing subsequent
    auto-title generations from overwriting the user-chosen title.
    """
    try:
        conn.execute(
            "ALTER TABLE agent_sessions ADD COLUMN title_is_edited INTEGER NOT NULL DEFAULT 0;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 26;")
    conn.commit()


def run_migration_v27(conn: sqlite3.Connection) -> None:
    """Run migration for version 27 (Dedicated coding workspace: coding_sessions, coding_messages, coding_runs)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coding_sessions (
            session_id TEXT PRIMARY KEY,
            project_id INTEGER NOT NULL,
            backend TEXT NOT NULL,
            repo_path TEXT NOT NULL,
            external_session_id TEXT,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coding_messages (
            message_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES coding_sessions(session_id) ON DELETE CASCADE,
            UNIQUE(session_id, sequence)
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coding_runs (
            run_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            user_message_id TEXT NOT NULL,
            orchestrator_message_id TEXT,
            worker_message_id TEXT,
            status TEXT NOT NULL,
            dirty_tree_at_start TEXT,
            error_message TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY(session_id) REFERENCES coding_sessions(session_id) ON DELETE CASCADE,
            FOREIGN KEY(user_message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE,
            FOREIGN KEY(orchestrator_message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE,
            FOREIGN KEY(worker_message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coding_sessions_project_id ON coding_sessions(project_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coding_messages_session_seq ON coding_messages(session_id, sequence);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coding_runs_session_id ON coding_runs(session_id);"
    )

    conn.execute("PRAGMA user_version = 27;")
    conn.commit()


def run_migration_v28(conn: sqlite3.Connection) -> None:
    """Run migration for version 28 (coding_sessions.tool_ids_json and coding_settings table)."""
    try:
        conn.execute("ALTER TABLE coding_sessions ADD COLUMN tool_ids_json TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS coding_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    conn.execute("PRAGMA user_version = 28;")
    conn.commit()


def run_migration_v29(conn: sqlite3.Connection) -> None:
    """Run migration for version 29 (coding_runs.diagnostics_json TEXT column)."""
    try:
        conn.execute("ALTER TABLE coding_runs ADD COLUMN diagnostics_json TEXT;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute("PRAGMA user_version = 29;")
    conn.commit()


def run_migration_v31(conn: sqlite3.Connection) -> None:
    """Run migration for version 31 (agents.delegate_agent_ids_json for subagent delegation)."""
    try:
        conn.execute(
            "ALTER TABLE agents ADD COLUMN delegate_agent_ids_json TEXT NOT NULL DEFAULT '[]';"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 31;")
    conn.commit()


def run_migration_v32(conn: sqlite3.Connection) -> None:
    """Run migration for version 32 (coding_orchestrator_tool_calls table for Coding Orchestrator tool history)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coding_orchestrator_tool_calls (
            call_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            phase TEXT NOT NULL,
            phase_turn INTEGER NOT NULL,
            iteration INTEGER NOT NULL,
            call_index INTEGER NOT NULL,
            call_key TEXT NOT NULL,
            orchestrator_message_id TEXT,
            tool_name TEXT NOT NULL,
            args_json TEXT NOT NULL,
            result TEXT,
            status TEXT NOT NULL,
            error TEXT,
            provider_call_id TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE,
            FOREIGN KEY(orchestrator_message_id) REFERENCES coding_messages(message_id) ON DELETE SET NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cotc_run_id ON coding_orchestrator_tool_calls(run_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cotc_message_id ON coding_orchestrator_tool_calls(orchestrator_message_id);"
    )
    conn.execute("PRAGMA user_version = 32;")
    conn.commit()


def run_migration_v33(conn: sqlite3.Connection) -> None:
    """Run migration for version 33 (hitl_run_id column in agent_runs and coding_runs)."""
    try:
        conn.execute("ALTER TABLE agent_runs ADD COLUMN hitl_run_id TEXT REFERENCES hitl_runs(run_id) ON DELETE SET NULL;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    try:
        conn.execute("ALTER TABLE coding_runs ADD COLUMN hitl_run_id TEXT REFERENCES hitl_runs(run_id) ON DELETE SET NULL;")
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)

    conn.execute("PRAGMA user_version = 33;")
    conn.commit()


def run_migration_v34(conn: sqlite3.Connection) -> None:
    """Run migration for version 34 (reconnectable run execution + SSE event log).

    - Adds ownership/idempotency columns to agent_runs and coding_runs:
      idempotency_key, idempotency_hash, created_instance_id, worker_instance_id.
    - Adds agent_run_events / coding_run_events tables with AUTOINCREMENT
      event_id cursor, run_id FK, event_type, payload_json, created_at.
    - Adds run-scoped cursor index and session-scoped idempotency partial
      unique index.
    """
    for table in ("agent_runs", "coding_runs"):
        for column in (
            "idempotency_key TEXT",
            "idempotency_hash TEXT",
            "created_instance_id TEXT",
            "worker_instance_id TEXT",
        ):
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column};")
            except sqlite3.OperationalError as e:
                _ignore_duplicate_schema_object(e)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_run_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES agent_runs(run_id) ON DELETE CASCADE
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coding_run_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_run_events_run "
        "ON agent_run_events(run_id, event_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_coding_run_events_run "
        "ON coding_run_events(run_id, event_id);"
    )
    # Session-scoped idempotency: same key resend returns first run.
    # Partial unique index keeps legacy NULL rows unrestricted.
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_runs_session_idem "
            "ON agent_runs(session_id, idempotency_key) "
            "WHERE idempotency_key IS NOT NULL;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_coding_runs_session_idem "
            "ON coding_runs(session_id, idempotency_key) "
            "WHERE idempotency_key IS NOT NULL;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 34;")
    conn.commit()


def _quote_list(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


def run_migration_v35(conn: sqlite3.Connection) -> None:
    """Run migration for version 35 (single active run per session).

    Enforces the plan's session active-run invariant atomically with partial
    unique indexes, closing the SELECT-then-INSERT race for concurrent
    POST /runs with different idempotency keys. Pre-existing duplicates are
    interrupted (newest non-terminal kept) before the index is created.
    Partial-index predicates inline literals (SQLite forbids bound params).
    """
    for table, terminal in (
        ("agent_runs", ("succeeded", "failed", "cancelled", "interrupted")),
        ("coding_runs", ("completed", "failed", "cancelled", "interrupted")),
    ):
        quoted = _quote_list(terminal)
        try:
            # Keep newest non-terminal per session; interrupt the rest.
            conn.execute(
                f"""
                UPDATE {table} SET status = 'interrupted',
                    error_message = COALESCE(error_message, 'Interrupted (duplicate active run)'),
                    finished_at = COALESCE(finished_at, datetime('now'))
                WHERE rowid IN (
                    SELECT rowid FROM (
                        SELECT rowid,
                            ROW_NUMBER() OVER (
                                PARTITION BY session_id ORDER BY started_at DESC, rowid DESC
                            ) AS rn
                        FROM {table}
                        WHERE status NOT IN ({quoted})
                    ) WHERE rn > 1
                );
                """
            )
        except sqlite3.OperationalError as e:
            # Older SQLite without window functions: fall back to index attempt;
            # app-level guard still applies for personal single-process use.
            if "no such function" not in str(e).lower() and "near" not in str(e):
                raise
        try:
            conn.execute(
                f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_single_active "
                f"ON {table}(session_id) "
                f"WHERE status NOT IN ({quoted});"
            )
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)
    conn.execute("PRAGMA user_version = 35;")
    conn.commit()


def run_migration_v30(conn: sqlite3.Connection) -> None:
    """Run migration for version 30 (P1-2 worker message orphan fix).

    - Adds coding_messages.run_id (nullable FK) to link each message to its run.
    - Creates junction table coding_run_worker_messages for ordered history
      when multiple worker messages belong to one run (previously only last was kept
      via coding_runs.worker_message_id). Dual-write ensures backward compatibility:
      existing code reading worker_message_id still sees last message, while
      new code can list all via run_id.
    """
    try:
        conn.execute(
            "ALTER TABLE coding_messages ADD COLUMN run_id TEXT REFERENCES coding_runs(run_id) ON DELETE SET NULL;"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_coding_messages_run_id ON coding_messages(run_id);"
        )
    except sqlite3.OperationalError as e:
        _ignore_duplicate_schema_object(e)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coding_run_worker_messages (
            run_id TEXT NOT NULL,
            message_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            PRIMARY KEY (run_id, message_id),
            FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE,
            FOREIGN KEY(message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_crw_run_seq ON coding_run_worker_messages(run_id, seq);"
    )
    conn.execute("PRAGMA user_version = 30;")
    conn.commit()


def run_migration_v20(conn: sqlite3.Connection) -> None:
    """Run migration for version 20 (planner_proposals table for AI planner proposals).

    AI proposals are low-to-medium confidence candidates ("you might want to
    schedule/remind this") generated from the app's full context. They are the
    source of truth for the Planner screen's AI proposal layer and never touch
    the existing Inbox -> HITL -> Apple registration flow.

    State machine: proposed -> promoted | rejected | expired.
    The fingerprint partial unique index prevents duplicate active candidates
    (proposed/promoted) while allowing a fresh proposal once a previous one is
    rejected or expired.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS planner_proposals (
            proposal_id       TEXT PRIMARY KEY,
            kind              TEXT NOT NULL,   -- 'calendar' | 'reminder'
            title             TEXT NOT NULL,
            start_time        TEXT,            -- ISO datetime (calendar)
            end_time          TEXT,            -- ISO datetime (calendar)
            location          TEXT,            -- (calendar)
            due_date          TEXT,            -- ISO datetime or YYYY-MM-DD (reminder)
            rationale         TEXT NOT NULL,   -- required generation rationale
            generation_source TEXT NOT NULL,   -- e.g. 'daily_06:00'
            status            TEXT NOT NULL,   -- proposed | promoted | rejected | expired
            fingerprint       TEXT NOT NULL,
            external_result   TEXT,            -- Apple write result on promotion
            created_at        TEXT NOT NULL,
            updated_at        TEXT NOT NULL,
            expired_at        TEXT,
            promoted_at       TEXT,
            rejected_at       TEXT
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_pp_status ON planner_proposals(status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_pp_created_at ON planner_proposals(created_at);"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_pp_active_fingerprint "
        "ON planner_proposals(fingerprint) WHERE status IN ('proposed', 'promoted');"
    )
    conn.execute("PRAGMA user_version = 20;")
    conn.commit()


def run_migration_v13(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 13 (HITL runs and questions)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS hitl_runs (
            run_id TEXT PRIMARY KEY,
            handler TEXT NOT NULL,
            status TEXT NOT NULL,
            checkpoint TEXT,
            active_question_set_id TEXT,
            lease_owner TEXT,
            lease_expires_at TEXT,
            retry_count INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS hitl_questions (
            question_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            question_set_id TEXT NOT NULL,
            question_key TEXT NOT NULL,
            status TEXT NOT NULL,
            question_type TEXT NOT NULL,
            display_text TEXT NOT NULL,
            choices TEXT, -- JSON string
            answer TEXT, -- JSON string
            is_required INTEGER NOT NULL DEFAULT 1,
            expires_at TEXT,
            answered_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES hitl_runs(run_id) ON DELETE CASCADE,
            UNIQUE(run_id, question_set_id, question_key)
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hitl_runs_status ON hitl_runs(status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hitl_questions_run_set ON hitl_questions(run_id, question_set_id);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_hitl_questions_status ON hitl_questions(status);"
    )
    conn.execute("PRAGMA user_version = 13;")
    conn.commit()


def run_migration_v10(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 10 (command_runs and llm_call_logs tables)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS command_runs (
            run_id TEXT PRIMARY KEY,
            command TEXT NOT NULL,
            args_json TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL CHECK(status IN ('running', 'succeeded', 'failed')),
            summary TEXT,
            exception_type TEXT,
            exception_message TEXT,
            traceback TEXT
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS llm_call_logs (
            call_id TEXT PRIMARY KEY,
            run_id TEXT,
            provider TEXT,
            model TEXT,
            temperature REAL,
            max_tokens INTEGER,
            prompt TEXT,
            response TEXT,
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            total_tokens INTEGER,
            finish_reason TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL CHECK(status IN ('running', 'succeeded', 'failed')),
            exception_type TEXT,
            exception_message TEXT,
            traceback TEXT,
            FOREIGN KEY(run_id) REFERENCES command_runs(run_id) ON DELETE CASCADE
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_command_runs_status_started ON command_runs(status, started_at DESC);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_llm_call_logs_status_started ON llm_call_logs(status, started_at DESC);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_llm_call_logs_run_id_started ON llm_call_logs(run_id, started_at);"
    )
    conn.execute("PRAGMA user_version = 10;")
    conn.commit()


def run_migration_v11(conn: sqlite3.Connection) -> None:
    """Run the migration schema upgrade for version 11 (activity_logs.project_id column and index)."""
    conn.execute(
        "ALTER TABLE activity_logs ADD COLUMN project_id INTEGER REFERENCES projects(project_id) ON DELETE SET NULL;"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_project_id ON activity_logs(project_id);"
    )
    conn.execute("PRAGMA user_version = 11;")
    conn.commit()


def run_migration_v12(conn: sqlite3.Connection) -> None:
    """Add note column to summary_projects for per-project activity notes."""
    conn.execute("ALTER TABLE summary_projects ADD COLUMN note TEXT;")
    conn.execute("PRAGMA user_version = 12;")
    conn.commit()


def run_migration_v96(conn: sqlite3.Connection) -> None:
    """Run migration for version 96 (reminder notification category).

    A staleness notice ("no import for N days") is informational rather than a
    failure and must not be mixed with real failures, so it gets its own
    category. The category CHECK constraint is inline, so SQLite requires a
    table rebuild; existing rows keep their original category unchanged.
    """
    conn.execute("ALTER TABLE notification_inbox RENAME TO notification_inbox_v95;")
    conn.execute("""
        CREATE TABLE notification_inbox (
            notification_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            category TEXT NOT NULL CHECK (category IN ('action_required', 'failure', 'reminder')),
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            relative_link TEXT NOT NULL,
            created_at TEXT NOT NULL,
            read_at TEXT,
            web_push_status TEXT NOT NULL CHECK (web_push_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'partial_accepted', 'failed', 'unknown')),
            web_push_status_at TEXT,
            web_push_failure_reason TEXT,
            web_push_target_count INTEGER NOT NULL DEFAULT 0,
            web_push_success_count INTEGER NOT NULL DEFAULT 0,
            web_push_failure_count INTEGER NOT NULL DEFAULT 0,
            line_status TEXT NOT NULL CHECK (line_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'failed', 'unknown')),
            line_status_at TEXT,
            line_failure_reason TEXT,
            ntfy_status TEXT NOT NULL DEFAULT 'pending' CHECK (ntfy_status IN ('pending', 'in_progress', 'skipped', 'accepted', 'failed', 'unknown')),
            ntfy_status_at TEXT,
            ntfy_failure_reason TEXT
        );
    """)
    conn.execute("""
        INSERT INTO notification_inbox (
            notification_id, event_type, target_id, category, title, body,
            relative_link, created_at, read_at,
            web_push_status, web_push_status_at, web_push_failure_reason,
            web_push_target_count, web_push_success_count, web_push_failure_count,
            line_status, line_status_at, line_failure_reason,
            ntfy_status, ntfy_status_at, ntfy_failure_reason
        )
        SELECT
            notification_id, event_type, target_id, category, title, body,
            relative_link, created_at, read_at,
            web_push_status, web_push_status_at, web_push_failure_reason,
            web_push_target_count, web_push_success_count, web_push_failure_count,
            line_status, line_status_at, line_failure_reason,
            ntfy_status, ntfy_status_at, ntfy_failure_reason
        FROM notification_inbox_v95;
    """)
    conn.execute("DROP TABLE notification_inbox_v95;")
    conn.execute(
        "CREATE INDEX idx_notification_inbox_created_at "
        "ON notification_inbox(created_at DESC);"
    )
    conn.execute(
        "CREATE INDEX idx_notification_inbox_read_at ON notification_inbox(read_at);"
    )
    conn.execute(
        "CREATE INDEX idx_notification_inbox_category ON notification_inbox(category);"
    )

    for statement in (
        "ALTER TABLE notification_settings ADD COLUMN web_push_reminder INTEGER NOT NULL DEFAULT 0;",
        "ALTER TABLE notification_settings ADD COLUMN line_reminder INTEGER NOT NULL DEFAULT 0;",
        "ALTER TABLE notification_settings ADD COLUMN ntfy_reminder INTEGER NOT NULL DEFAULT 0;",
    ):
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as e:
            _ignore_duplicate_schema_object(e)

    conn.execute("PRAGMA user_version = 96;")
    conn.commit()


def run_migration_v97(conn: sqlite3.Connection) -> None:
    """Run migration for version 97 (Notebook Chat sessions).

    ``agent_sessions.source`` gains ``notebook`` for sessions started from a
    Notebook, and the nullable ``agent_sessions.notebook_id`` records which
    Notebook a session belongs to. Existing rows keep their source (or NULL)
    and stay ``notebook_id = NULL``, so regular chats, Task, and Workflow
    sessions are unchanged.

    The ``source`` CHECK constraint is inline, so SQLite requires a table
    rebuild; rows are copied by column name and ``idx_agent_sessions_agent_id``
    is recreated. ``notebook_id`` deliberately has no foreign key: the
    ``notebooks`` table arrives with the Notebook domain migrations, and this
    column must be usable before that table exists.
    """
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.execute("DROP TABLE IF EXISTS agent_sessions_v97;")
        conn.execute("""
            CREATE TABLE agent_sessions_v97 (
                session_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                pinned_at TEXT,
                title_is_edited INTEGER NOT NULL DEFAULT 0,
                source TEXT CHECK (
                    source IS NULL OR source IN ('chat', 'task', 'workflow', 'notebook')
                ),
                is_ephemeral INTEGER NOT NULL DEFAULT 0,
                notebook_id TEXT,
                FOREIGN KEY(agent_id) REFERENCES agents(agent_id) ON DELETE CASCADE
            );
        """)
        conn.execute("""
            INSERT INTO agent_sessions_v97 (
                session_id, agent_id, title, created_at, updated_at, pinned_at,
                title_is_edited, source, is_ephemeral
            )
            SELECT
                session_id, agent_id, title, created_at, updated_at, pinned_at,
                title_is_edited, source, is_ephemeral
            FROM agent_sessions;
        """)
        conn.execute("DROP TABLE agent_sessions;")
        conn.execute("ALTER TABLE agent_sessions_v97 RENAME TO agent_sessions;")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_sessions_agent_id "
            "ON agent_sessions(agent_id);"
        )
        conn.execute("PRAGMA user_version = 97;")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")


def run_migration_v101(conn: sqlite3.Connection) -> None:
    """Add ``hitl_runs.completion_mode`` (v101).

    Existing rows default to ``required`` so all existing HITL flows keep the
    automatic-resume behavior. ``explicit`` runs stay ``pending_user`` until
    they are explicitly completed, cancelled, or expired.
    """
    columns = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(hitl_runs);").fetchall()
    }
    # Minimal test fixtures can start at a pre-notebook version without the
    # HITL tables; there is nothing to alter in that case.
    if columns and "completion_mode" not in columns:
        try:
            conn.execute(
                "ALTER TABLE hitl_runs ADD COLUMN completion_mode TEXT NOT NULL "
                "DEFAULT 'required' CHECK (completion_mode IN ('required', 'explicit'));"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
            conn.rollback()
    conn.execute("PRAGMA user_version = 101;")
    conn.commit()


def run_migration_v102(conn: sqlite3.Connection) -> None:
    """Add realtime voice conversation tables (v102).

    Creates ``realtime_live_sessions`` / ``realtime_transcript_fragments`` /
    ``realtime_delegations`` and adds ``'realtime'`` to the
    ``agent_sessions.source`` CHECK constraint via a table rebuild (the
    constraint is inline, as in v97). Existing rows are copied by column name
    so columns added after v97 (e.g. ``notebook_id``) survive.
    """
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        cols = [
            row[1] if not isinstance(row, sqlite3.Row) else row["name"]
            for row in conn.execute("PRAGMA table_info(agent_sessions);").fetchall()
        ]
        if cols:
            has_notebook = "notebook_id" in cols
            conn.execute("DROP TABLE IF EXISTS agent_sessions_v102;")
            conn.execute("""
                CREATE TABLE agent_sessions_v102 (
                    session_id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    pinned_at TEXT,
                    title_is_edited INTEGER NOT NULL DEFAULT 0,
                    source TEXT CHECK (
                        source IS NULL OR source IN ('chat', 'task', 'workflow', 'notebook', 'realtime')
                    ),
                    is_ephemeral INTEGER NOT NULL DEFAULT 0,
                    notebook_id TEXT,
                    FOREIGN KEY(agent_id) REFERENCES agents(agent_id) ON DELETE CASCADE
                );
            """)
            base_cols = "session_id, agent_id, title, created_at, updated_at, pinned_at, title_is_edited, source, is_ephemeral"
            copy_cols = base_cols + ", notebook_id"
            select_cols = base_cols + (", notebook_id" if has_notebook else ", NULL")
            conn.execute(
                f"INSERT INTO agent_sessions_v102 ({copy_cols}) "
                f"SELECT {select_cols} FROM agent_sessions;"
            )
            conn.execute("DROP TABLE agent_sessions;")
            conn.execute("ALTER TABLE agent_sessions_v102 RENAME TO agent_sessions;")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_agent_sessions_agent_id "
                "ON agent_sessions(agent_id);"
            )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS realtime_live_sessions (
                live_session_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                owner_instance_id TEXT NOT NULL,
                openai_session_id TEXT UNIQUE,
                sdp_answer TEXT,
                agent_id TEXT NOT NULL,
                agent_session_id TEXT NOT NULL,
                model TEXT,
                voice TEXT,
                speech_eagerness TEXT,
                idle_timeout_s INTEGER,
                status TEXT NOT NULL,
                inference_state TEXT NOT NULL DEFAULT 'active',
                finalization_state TEXT NOT NULL DEFAULT 'pending',
                close_reason TEXT,
                conversation_revision INTEGER NOT NULL DEFAULT 0,
                usage_seconds REAL NOT NULL DEFAULT 0,
                last_error TEXT,
                last_event_at TEXT,
                last_client_seen_at TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                ended_at TEXT,
                updated_at TEXT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS realtime_transcript_fragments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                live_session_id TEXT NOT NULL REFERENCES realtime_live_sessions(live_session_id) ON DELETE CASCADE,
                speaker TEXT NOT NULL,
                delta TEXT NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                event_id TEXT,
                created_at TEXT NOT NULL
            );
        """)
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_realtime_fragments_event "
            "ON realtime_transcript_fragments(live_session_id, event_id) WHERE event_id IS NOT NULL;"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_fragments_live_start "
            "ON realtime_transcript_fragments(live_session_id, start_ms);"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS realtime_delegations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                live_session_id TEXT NOT NULL REFERENCES realtime_live_sessions(live_session_id) ON DELETE CASCADE,
                delegation_id TEXT NOT NULL,
                offset_ms INTEGER NOT NULL,
                status TEXT NOT NULL,
                task_text TEXT,
                source_fragments_json TEXT,
                conversation_revision INTEGER,
                agent_session_id TEXT,
                run_id TEXT,
                hitl_run_id TEXT,
                cancel_reason TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(live_session_id, delegation_id)
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_sessions_status "
            "ON realtime_live_sessions(status, created_at);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_sessions_owner "
            "ON realtime_live_sessions(owner_instance_id, status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_delegations_live "
            "ON realtime_delegations(live_session_id, created_at);"
        )
        conn.execute("PRAGMA user_version = 102;")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")


def run_migration_v103(conn: sqlite3.Connection) -> None:
    """Add the canonical ``activity_segments`` table (v103).

    Activity segments are interval records derived deterministically from
    observations; LLM interpretation is stored alongside the evidence hash
    that produced it. The legacy ``activity_logs`` table is left untouched:
    it is no longer read or written by application paths.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS activity_segments (
            segment_id TEXT PRIMARY KEY,
            activity_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            duration_seconds REAL NOT NULL DEFAULT 0,
            primary_app_name TEXT,
            primary_window_title TEXT,
            primary_label TEXT,
            time_stats_json TEXT NOT NULL DEFAULT '{}',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            evidence_hash TEXT NOT NULL DEFAULT '',
            segmenter_version INTEGER NOT NULL DEFAULT 1,
            summary TEXT,
            category_id TEXT,
            category TEXT,
            keywords_json TEXT NOT NULL DEFAULT '[]',
            project_id INTEGER REFERENCES projects(project_id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'unknown'
                CHECK (status IN ('known', 'unknown', 'unknown_conflict')),
            confidence TEXT NOT NULL DEFAULT 'low'
                CHECK (confidence IN ('high', 'medium', 'low')),
            unknown_reasons_json TEXT NOT NULL DEFAULT '[]',
            parallel_activities_json TEXT NOT NULL DEFAULT '[]',
            interpretation_status TEXT NOT NULL DEFAULT 'pending'
                CHECK (interpretation_status IN ('pending', 'done', 'failed')),
            interpretation_attempts INTEGER NOT NULL DEFAULT 0,
            interpretation_error TEXT,
            prompt_version TEXT,
            provider TEXT,
            model TEXT,
            interpreted_at TEXT,
            schema_version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_segments_date_start "
        "ON activity_segments(activity_date, start_at);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_segments_interp "
        "ON activity_segments(interpretation_status, activity_date);"
    )
    # The v89 backfill call site runs before this table exists; invoke it
    # again now that activity_segments is present (no-op when empty), scoped
    # to the new table only so legacy activity_logs stays untouched.
    from obsidian_ai_hub.planner import categories as category_store

    category_store.backfill_activity_category_ids(conn, tables=("activity_segments",))
    conn.execute("PRAGMA user_version = 103;")
    conn.commit()


def run_migration_v104(conn: sqlite3.Connection) -> None:
    """Store effective instructions and structured overrides per live session (v104)."""
    cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_live_sessions);").fetchall()
    }
    if cols:
        for column in ("instructions", "instructions_overrides_json"):
            if column not in cols:
                try:
                    conn.execute(f"ALTER TABLE realtime_live_sessions ADD COLUMN {column} TEXT;")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc):
                        raise
                    conn.rollback()
    conn.execute("PRAGMA user_version = 104;")
    conn.commit()


def run_migration_v105(conn: sqlite3.Connection) -> None:
    """Add ``activity_segments.state`` (provisional/sealed) — v105.

    Existing segments are treated as sealed so historical records and seeded
    data keep their meaning; only incremental refreshes create provisional
    trailing rows.
    """
    cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(activity_segments);").fetchall()
    }
    if cols and "state" not in cols:
        conn.execute(
            "ALTER TABLE activity_segments ADD COLUMN state TEXT NOT NULL DEFAULT 'sealed';"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activity_segments_state "
            "ON activity_segments(state, activity_date);"
        )
    conn.execute("PRAGMA user_version = 105;")
    conn.commit()


def run_migration_v106(conn: sqlite3.Connection) -> None:
    """Add transcript fragment source and typed-input append state (v106)."""
    cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_transcript_fragments);").fetchall()
    }
    for column, ddl in (
        ("source", "ALTER TABLE realtime_transcript_fragments ADD COLUMN source TEXT NOT NULL DEFAULT 'voice';"),
        ("append_state", "ALTER TABLE realtime_transcript_fragments ADD COLUMN append_state TEXT;"),
    ):
        if cols and column not in cols:
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc):
                    raise
                conn.rollback()
    conn.execute("PRAGMA user_version = 106;")
    conn.commit()


def run_migration_v107(conn: sqlite3.Connection) -> None:
    """Add resume provenance and immutable history seed snapshots (v107)."""
    session_cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_live_sessions);").fetchall()
    }
    if session_cols and "resumed_from_live_session_id" not in session_cols:
        try:
            conn.execute(
                "ALTER TABLE realtime_live_sessions ADD COLUMN resumed_from_live_session_id TEXT;"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
            conn.rollback()
    delegation_cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_delegations);").fetchall()
    }
    if delegation_cols and "seed_snapshot_id" not in delegation_cols:
        try:
            conn.execute(
                "ALTER TABLE realtime_delegations ADD COLUMN seed_snapshot_id TEXT;"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
            conn.rollback()
    if session_cols:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS realtime_session_seeds (
                seed_id TEXT PRIMARY KEY,
                live_session_id TEXT NOT NULL UNIQUE
                    REFERENCES realtime_live_sessions(live_session_id) ON DELETE CASCADE,
                source_live_session_id TEXT NOT NULL,
                messages_json TEXT NOT NULL,
                message_count INTEGER NOT NULL,
                estimated_tokens INTEGER NOT NULL,
                truncated INTEGER NOT NULL DEFAULT 0,
                content_hash TEXT NOT NULL,
                unfinished_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_seeds_source "
            "ON realtime_session_seeds(source_live_session_id);"
        )
    conn.execute("PRAGMA user_version = 107;")
    conn.commit()


def run_migration_v108(conn: sqlite3.Connection) -> None:
    """Add negotiated video flag and video-state transition records (v108)."""
    session_cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_live_sessions);").fetchall()
    }
    if session_cols and "video_enabled" not in session_cols:
        try:
            conn.execute(
                "ALTER TABLE realtime_live_sessions ADD COLUMN video_enabled INTEGER NOT NULL DEFAULT 0;"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
            conn.rollback()
    if session_cols:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS realtime_video_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                live_session_id TEXT NOT NULL
                    REFERENCES realtime_live_sessions(live_session_id) ON DELETE CASCADE,
                client_event_id TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('off', 'camera', 'screen')),
                start_ms INTEGER NOT NULL,
                append_state TEXT NOT NULL DEFAULT 'pending'
                    CHECK (append_state IN ('pending', 'sent', 'failed', 'deferred')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(live_session_id, client_event_id)
            );
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_video_events_live "
            "ON realtime_video_events(live_session_id, start_ms, id);"
        )
    conn.execute("PRAGMA user_version = 108;")
    conn.commit()


def run_migration_v109(conn: sqlite3.Connection) -> None:
    """Track all HITL runs per delegation and voice-answer provenance (v109)."""
    delegation_cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_delegations);").fetchall()
    }
    if delegation_cols and "hitl_run_ids_json" not in delegation_cols:
        try:
            conn.execute(
                "ALTER TABLE realtime_delegations ADD COLUMN hitl_run_ids_json TEXT;"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
            conn.rollback()
    session_cols = {
        row[1] if not isinstance(row, sqlite3.Row) else row["name"]
        for row in conn.execute("PRAGMA table_info(realtime_live_sessions);").fetchall()
    }
    if session_cols:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS realtime_voice_answers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                live_session_id TEXT NOT NULL
                    REFERENCES realtime_live_sessions(live_session_id) ON DELETE CASCADE,
                hitl_run_id TEXT NOT NULL,
                delegation_id TEXT,
                question_key TEXT NOT NULL,
                answered_via TEXT NOT NULL DEFAULT 'voice'
                    CHECK (answered_via IN ('voice')),
                fragment_ids_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(live_session_id, hitl_run_id, question_key)
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_voice_answers_live "
            "ON realtime_voice_answers(live_session_id, id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_realtime_voice_answers_hitl "
            "ON realtime_voice_answers(hitl_run_id, question_key);"
        )
    conn.execute("PRAGMA user_version = 109;")
    conn.commit()
