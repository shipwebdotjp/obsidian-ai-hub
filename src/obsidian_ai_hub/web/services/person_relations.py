import re
import sqlite3
import unicodedata
import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.utils.dates import (
    get_partial_date_bounds,
    parse_and_normalize_partial_date,
)
from obsidian_ai_hub.web.services.person_properties import register_nfkc_casefold

JST = ZoneInfo("Asia/Tokyo")


class SlugConflictError(ValueError):
    def __init__(self, message="Conflict: relation_type slug already exists"):
        super().__init__(message)


class InactiveRelationTypeError(ValueError):
    def __init__(self, message="Inactive relation type cannot be used for new relations"):
        super().__init__(message)


class SelfRelationError(ValueError):
    def __init__(self, message="Self-relations are not allowed"):
        super().__init__(message)


class InvalidDateError(ValueError):
    def __init__(self, message="Invalid date format or date order"):
        super().__init__(message)


def get_jst_today_str() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def compute_relation_status(
    started_on: Optional[str], ended_on: Optional[str], today_str: Optional[str] = None
) -> str:
    s = (started_on or "").strip() or None
    e = (ended_on or "").strip() or None
    if s is None and e is None:
        return "undated"
    if today_str is None:
        today_str = get_jst_today_str()

    s_min, _ = get_partial_date_bounds(s)
    _, e_max = get_partial_date_bounds(e)

    if s_min is not None and s_min > today_str:
        return "upcoming"
    if e_max is not None and e_max < today_str:
        return "ended"
    return "active"


def validate_dates(started_on: Optional[str], ended_on: Optional[str]) -> None:
    """Validate strict YYYY-MM-DD dates (Evidence observed_at).

    Relation period dates (started_on/ended_on) accept partial dates; use
    ``validate_and_normalize_relation_dates`` for those instead.
    """
    for d_val in (started_on, ended_on):
        if d_val is not None:
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_val):
                raise InvalidDateError(f"Date must be YYYY-MM-DD: {d_val}")
            try:
                datetime.strptime(d_val, "%Y-%m-%d")
            except ValueError as e:
                raise InvalidDateError(f"Invalid date: {d_val}") from e

    if started_on and ended_on and started_on > ended_on:
        raise InvalidDateError("started_on must be less than or equal to ended_on")


def _normalize_relation_date(d_val: Optional[str], field_name: str) -> Optional[str]:
    if d_val is None:
        return None
    s = str(d_val).strip()
    if not s:
        return None
    try:
        return parse_and_normalize_partial_date(s)
    except ValueError as e:
        raise InvalidDateError(f"Invalid date for {field_name}: {d_val}") from e


def validate_and_normalize_relation_dates(
    started_on: Optional[str], ended_on: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """Validate relation period dates and return normalized partial date strings.

    Accepts YYYY, YYYY-MM, or YYYY-MM-DD (plus slash variants), normalized to
    ISO form. Empty/whitespace-only values are treated as None. Order is
    checked on date bounds (started_on_min <= ended_on_max) so mixed-precision
    pairs such as ("2023-05", "2023") are accepted. Raises InvalidDateError.
    """
    norm_started_on = _normalize_relation_date(started_on, "started_on")
    norm_ended_on = _normalize_relation_date(ended_on, "ended_on")
    s_min, _ = get_partial_date_bounds(norm_started_on)
    _, e_max = get_partial_date_bounds(norm_ended_on)
    if s_min is not None and e_max is not None and s_min > e_max:
        raise InvalidDateError("started_on must be less than or equal to ended_on")
    return norm_started_on, norm_ended_on


def normalize_endpoints(
    cursor: sqlite3.Cursor,
    relation_type_id: str,
    subject_person_id: str,
    object_person_id: str,
) -> tuple[str, str, dict[str, Any]]:
    if subject_person_id == object_person_id:
        raise SelfRelationError()

    cursor.execute(
        "SELECT relation_type_id, slug, forward_label, reverse_label, directionality, description, is_builtin, is_active "
        "FROM person_relation_types WHERE relation_type_id = ?",
        (relation_type_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise FileNotFoundError(f"Relation type not found: {relation_type_id}")
    rel_type = dict(row)

    directionality = rel_type["directionality"]
    if directionality == "symmetric":
        if subject_person_id > object_person_id:
            return object_person_id, subject_person_id, rel_type
        return subject_person_id, object_person_id, rel_type
    else:
        return subject_person_id, object_person_id, rel_type


def concatenate_notes(existing_note: Optional[str], incoming_note: Optional[str]) -> Optional[str]:
    lines = []

    def _add_text(text: Optional[str]):
        if not text:
            return
        for line in text.splitlines():
            s = line.strip()
            if s and s not in lines:
                lines.append(s)

    _add_text(existing_note)
    _add_text(incoming_note)

    if not lines:
        return None
    return "\n".join(lines)


def _normalize_evidence_tuple(
    source_type: str,
    source_ref: Optional[str],
    quote: Optional[str],
    note: Optional[str],
    observed_at: Optional[str],
) -> tuple[str, str, str, str, str]:
    return (
        (source_type or "").strip(),
        (source_ref or "").strip(),
        (quote or "").strip(),
        (note or "").strip(),
        (observed_at or "").strip(),
    )


def _is_empty_evidence(ev: dict[str, Any]) -> bool:
    """True when all four evidence content fields are None or blank.

    Mirrors the ``PersonRelationEvidenceCreateRequest`` model validator so
    direct service calls (which bypass schema validation) get the same
    protection without duplicating the rule.
    """
    return not any(
        (ev.get(field) or "").strip()
        for field in ("source_ref", "quote", "note", "observed_at")
    )


def deduplicate_and_add_evidence(
    cursor: sqlite3.Cursor,
    target_relation_id: str,
    evidence_list: list[dict[str, Any]],
    now_iso: str,
) -> int:
    cursor.execute(
        "SELECT source_type, source_ref, quote, note, observed_at FROM person_relation_evidence WHERE relation_id = ?",
        (target_relation_id,),
    )
    existing_ev_rows = cursor.fetchall()
    existing_tuples = {
        _normalize_evidence_tuple(
            r["source_type"], r["source_ref"], r["quote"], r["note"], r["observed_at"]
        )
        for r in existing_ev_rows
    }

    added_count = 0
    for ev in evidence_list:
        # Never persist (or transfer) content-free rows, including legacy
        # empty rows that predate validation.
        if _is_empty_evidence(ev):
            continue
        norm_tup = _normalize_evidence_tuple(
            ev.get("source_type", "manual"),
            ev.get("source_ref"),
            ev.get("quote"),
            ev.get("note"),
            ev.get("observed_at"),
        )
        if norm_tup in existing_tuples:
            continue

        existing_tuples.add(norm_tup)
        ev_id = f"rle_{uuid.uuid4().hex}"
        cursor.execute(
            """
            INSERT INTO person_relation_evidence (
                evidence_id, relation_id, source_type, source_ref, quote, note, observed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev_id,
                target_relation_id,
                norm_tup[0] or "manual",
                ev.get("source_ref"),
                ev.get("quote"),
                ev.get("note"),
                ev.get("observed_at"),
                now_iso,
                now_iso,
            ),
        )
        added_count += 1

    return added_count


def create_person_relation_in_tx(
    cursor: sqlite3.Cursor,
    subject_person_id: str,
    object_person_id: str,
    relation_type_id: str,
    started_on: Optional[str] = None,
    ended_on: Optional[str] = None,
    note: Optional[str] = None,
    initial_evidence: Optional[list[dict[str, Any]]] = None,
) -> tuple[dict[str, Any], Literal["created", "merged_into_existing"]]:
    started_on, ended_on = validate_and_normalize_relation_dates(started_on, ended_on)
    s_min, _ = get_partial_date_bounds(started_on)
    _, e_max = get_partial_date_bounds(ended_on)

    if initial_evidence and any(_is_empty_evidence(ev) for ev in initial_evidence):
        raise ValueError(
            "At least one of source_ref, quote, note, or observed_at is required"
        )

    norm_subj, norm_obj, rel_type = normalize_endpoints(
        cursor, relation_type_id, subject_person_id, object_person_id
    )

    if not rel_type["is_active"]:
        raise InactiveRelationTypeError()

    # Check for existing relation with same 5 elements
    cursor.execute(
        """
        SELECT relation_id, subject_person_id, object_person_id, relation_type_id, started_on, ended_on, note, created_at, updated_at
        FROM person_relations
        WHERE relation_type_id = ? AND subject_person_id = ? AND object_person_id = ?
          AND COALESCE(started_on, '') = COALESCE(?, '')
          AND COALESCE(ended_on, '') = COALESCE(?, '')
        """,
        (relation_type_id, norm_subj, norm_obj, started_on or "", ended_on or ""),
    )
    existing_row = cursor.fetchone()
    now_iso = datetime.now(JST).isoformat()

    if existing_row is not None:
        existing_rel = dict(existing_row)
        merged_note = concatenate_notes(existing_rel["note"], note)

        cursor.execute(
            "UPDATE person_relations SET note = ?, updated_at = ? WHERE relation_id = ?",
            (merged_note, now_iso, existing_rel["relation_id"]),
        )

        if initial_evidence:
            deduplicate_and_add_evidence(
                cursor, existing_rel["relation_id"], initial_evidence, now_iso
            )

        res_rel = get_person_relation_by_id_in_tx(cursor, existing_rel["relation_id"])
        return res_rel, "merged_into_existing"

    # Create new relation
    rel_id = f"rel_{uuid.uuid4().hex}"
    cursor.execute(
        """
        INSERT INTO person_relations (
            relation_id, subject_person_id, object_person_id, relation_type_id,
            started_on, started_on_min, ended_on, ended_on_max, note, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rel_id,
            norm_subj,
            norm_obj,
            relation_type_id,
            started_on,
            s_min,
            ended_on,
            e_max,
            note,
            now_iso,
            now_iso,
        ),
    )

    if initial_evidence:
        deduplicate_and_add_evidence(cursor, rel_id, initial_evidence, now_iso)

    res_rel = get_person_relation_by_id_in_tx(cursor, rel_id)
    return res_rel, "created"


def get_person_relation_by_id_in_tx(
    cursor: sqlite3.Cursor, relation_id: str
) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT r.relation_id, r.subject_person_id, r.object_person_id, r.relation_type_id,
               r.started_on, r.ended_on, r.note, r.created_at, r.updated_at,
               t.slug, t.forward_label, t.reverse_label, t.directionality, t.description, t.is_builtin, t.is_active,
               t.created_at AS type_created_at, t.updated_at AS type_updated_at
        FROM person_relations r
        JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
        WHERE r.relation_id = ?
        """,
        (relation_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise FileNotFoundError(f"Person relation not found: {relation_id}")

    rel_dict = dict(row)
    rel_type = {
        "relation_type_id": rel_dict["relation_type_id"],
        "slug": rel_dict["slug"],
        "forward_label": rel_dict["forward_label"],
        "reverse_label": rel_dict["reverse_label"],
        "directionality": rel_dict["directionality"],
        "description": rel_dict["description"],
        "is_builtin": bool(rel_dict["is_builtin"]),
        "is_active": bool(rel_dict["is_active"]),
        "created_at": rel_dict["type_created_at"],
        "updated_at": rel_dict["type_updated_at"],
    }

    cursor.execute(
        "SELECT evidence_id, relation_id, source_type, source_ref, quote, note, observed_at, created_at, updated_at "
        "FROM person_relation_evidence WHERE relation_id = ? ORDER BY created_at ASC",
        (relation_id,),
    )
    ev_rows = [dict(r) for r in cursor.fetchall()]

    status = compute_relation_status(rel_dict["started_on"], rel_dict["ended_on"])

    return {
        "relation_id": rel_dict["relation_id"],
        "subject_person_id": rel_dict["subject_person_id"],
        "object_person_id": rel_dict["object_person_id"],
        "relation_type_id": rel_dict["relation_type_id"],
        "started_on": rel_dict["started_on"],
        "ended_on": rel_dict["ended_on"],
        "note": rel_dict["note"],
        "status": status,
        "created_at": rel_dict["created_at"],
        "updated_at": rel_dict["updated_at"],
        "relation_type": rel_type,
        "evidence": ev_rows,
    }


def update_person_relation_in_tx(
    cursor: sqlite3.Cursor,
    relation_id: str,
    started_on: Optional[str] = None,
    ended_on: Optional[str] = None,
    note: Optional[str] = None,
    provided: Collection[str] | None = None,
) -> tuple[dict[str, Any], Literal["updated", "merged_into_existing"]]:
    """Update dates/note of a relation.

    ``provided`` holds the field names explicitly supplied by the caller
    (e.g. ``body.model_fields_set``). When given, an explicit ``None``
    clears the field to NULL; omitted fields keep their current value.
    When ``None`` (legacy direct calls), ``None`` keeps the current value.
    """
    current_rel = get_person_relation_by_id_in_tx(cursor, relation_id)

    if provided is None:
        new_started_on = started_on if started_on is not None else current_rel["started_on"]
        new_ended_on = ended_on if ended_on is not None else current_rel["ended_on"]
        merged_note = note if note is not None else current_rel["note"]
    else:
        new_started_on = started_on if "started_on" in provided else current_rel["started_on"]
        new_ended_on = ended_on if "ended_on" in provided else current_rel["ended_on"]
        merged_note = note if "note" in provided else current_rel["note"]
    new_started_on, new_ended_on = validate_and_normalize_relation_dates(
        new_started_on, new_ended_on
    )
    new_s_min, _ = get_partial_date_bounds(new_started_on)
    _, new_e_max = get_partial_date_bounds(new_ended_on)

    now_iso = datetime.now(JST).isoformat()

    # Check if updating dates causes semantic collision with another existing relation
    cursor.execute(
        """
        SELECT relation_id, note
        FROM person_relations
        WHERE relation_type_id = ? AND subject_person_id = ? AND object_person_id = ?
          AND COALESCE(started_on, '') = COALESCE(?, '')
          AND COALESCE(ended_on, '') = COALESCE(?, '')
          AND relation_id != ?
        """,
        (
            current_rel["relation_type_id"],
            current_rel["subject_person_id"],
            current_rel["object_person_id"],
            new_started_on or "",
            new_ended_on or "",
            relation_id,
        ),
    )
    target_collision = cursor.fetchone()

    if target_collision is not None:
        surviving_id = target_collision["relation_id"]
        # merged_note already honors `provided` (explicit None -> NULL);
        # never resurrect cleared text from the absorbed relation here.
        merged_note = concatenate_notes(target_collision["note"], merged_note)

        cursor.execute(
            "UPDATE person_relations SET note = ?, updated_at = ? WHERE relation_id = ?",
            (merged_note, now_iso, surviving_id),
        )

        # Move evidence from relation_id to surviving_id with deduplication
        cursor.execute(
            "SELECT source_type, source_ref, quote, note, observed_at FROM person_relation_evidence WHERE relation_id = ?",
            (relation_id,),
        )
        current_evs = [dict(r) for r in cursor.fetchall()]
        deduplicate_and_add_evidence(cursor, surviving_id, current_evs, now_iso)

        # Delete relation_id
        cursor.execute("DELETE FROM person_relations WHERE relation_id = ?", (relation_id,))

        surviving_rel = get_person_relation_by_id_in_tx(cursor, surviving_id)
        return surviving_rel, "merged_into_existing"

    # Standard update (merged_note already resolved above, honoring `provided`)
    cursor.execute(
        "UPDATE person_relations SET started_on = ?, started_on_min = ?, ended_on = ?, ended_on_max = ?, note = ?, updated_at = ? WHERE relation_id = ?",
        (new_started_on, new_s_min, new_ended_on, new_e_max, merged_note, now_iso, relation_id),
    )

    updated_rel = get_person_relation_by_id_in_tx(cursor, relation_id)
    return updated_rel, "updated"


def delete_person_relation_in_tx(cursor: sqlite3.Cursor, relation_id: str) -> None:
    cursor.execute("SELECT relation_id FROM person_relations WHERE relation_id = ?", (relation_id,))
    if cursor.fetchone() is None:
        raise FileNotFoundError(f"Person relation not found: {relation_id}")
    cursor.execute("DELETE FROM person_relations WHERE relation_id = ?", (relation_id,))


def preview_person_relation_merge(
    cursor: sqlite3.Cursor, from_person_id: str, to_person_id: str
) -> dict[str, Any]:
    # Fetch all relations involving from_person_id
    cursor.execute(
        """
        SELECT r.relation_id, r.subject_person_id, r.object_person_id, r.relation_type_id,
               r.started_on, r.ended_on, r.note,
               t.slug, t.forward_label, t.reverse_label, t.directionality
        FROM person_relations r
        JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
        WHERE r.subject_person_id = ? OR r.object_person_id = ?
        """,
        (from_person_id, from_person_id),
    )
    from_relations = cursor.fetchall()

    # Pre-fetch person names map for display
    cursor.execute("SELECT person_id, display_name FROM people")
    people_map = {r["person_id"]: r["display_name"] for r in cursor.fetchall()}

    impacts = []
    transferred_count = 0
    merged_count = 0
    self_conflict_count = 0

    for r in from_relations:
        r_id = r["relation_id"]
        type_id = r["relation_type_id"]
        started_on = r["started_on"]
        ended_on = r["ended_on"]

        # Calculate endpoint substitution
        new_subj = to_person_id if r["subject_person_id"] == from_person_id else r["subject_person_id"]
        new_obj = to_person_id if r["object_person_id"] == from_person_id else r["object_person_id"]

        # If symmetric, order endpoints
        if r["directionality"] == "symmetric":
            if new_subj > new_obj:
                new_subj, new_obj = new_obj, new_subj

        # Identify other person
        other_person_id = new_obj if new_subj == to_person_id else new_subj
        other_person_name = people_map.get(other_person_id, other_person_id)

        # Check self-relation
        if new_subj == new_obj:
            self_conflict_count += 1
            impacts.append(
                {
                    "relation_id": r_id,
                    "other_person_id": to_person_id,
                    "other_person_name": people_map.get(to_person_id, to_person_id),
                    "relation_type_id": type_id,
                    "relation_type_slug": r["slug"],
                    "relation_type_forward_label": r["forward_label"],
                    "relation_type_reverse_label": r["reverse_label"],
                    "started_on": started_on,
                    "ended_on": ended_on,
                    "result_type": "self_relation_conflict",
                    "surviving_relation_id": None,
                }
            )
            continue

        # Check semantic collision on target side
        cursor.execute(
            """
            SELECT relation_id FROM person_relations
            WHERE relation_type_id = ? AND subject_person_id = ? AND object_person_id = ?
              AND COALESCE(started_on, '') = COALESCE(?, '')
              AND COALESCE(ended_on, '') = COALESCE(?, '')
              AND relation_id != ?
            """,
            (type_id, new_subj, new_obj, started_on or "", ended_on or "", r_id),
        )
        existing_target = cursor.fetchone()

        if existing_target is not None:
            merged_count += 1
            surviving_id = existing_target["relation_id"]
            impacts.append(
                {
                    "relation_id": r_id,
                    "other_person_id": other_person_id,
                    "other_person_name": other_person_name,
                    "relation_type_id": type_id,
                    "relation_type_slug": r["slug"],
                    "relation_type_forward_label": r["forward_label"],
                    "relation_type_reverse_label": r["reverse_label"],
                    "started_on": started_on,
                    "ended_on": ended_on,
                    "result_type": "merged_into_existing",
                    "surviving_relation_id": surviving_id,
                }
            )
        else:
            transferred_count += 1
            impacts.append(
                {
                    "relation_id": r_id,
                    "other_person_id": other_person_id,
                    "other_person_name": other_person_name,
                    "relation_type_id": type_id,
                    "relation_type_slug": r["slug"],
                    "relation_type_forward_label": r["forward_label"],
                    "relation_type_reverse_label": r["reverse_label"],
                    "started_on": started_on,
                    "ended_on": ended_on,
                    "result_type": "transferred",
                    "surviving_relation_id": None,
                }
            )

    return {
        "transferred_relations_count": transferred_count,
        "merged_relations_count": merged_count,
        "self_relation_conflicts_count": self_conflict_count,
        "relation_impacts": impacts,
    }


def transfer_person_relations_on_merge(
    cursor: sqlite3.Cursor, from_person_id: str, to_person_id: str
) -> None:
    preview = preview_person_relation_merge(cursor, from_person_id, to_person_id)
    if preview["self_relation_conflicts_count"] > 0:
        raise SelfRelationError("Self-relation detected during merge execution")

    now_iso = datetime.now(JST).isoformat()

    cursor.execute(
        """
        SELECT r.relation_id, r.subject_person_id, r.object_person_id, r.relation_type_id,
               r.started_on, r.ended_on, r.note, t.directionality
        FROM person_relations r
        JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
        WHERE r.subject_person_id = ? OR r.object_person_id = ?
        """,
        (from_person_id, from_person_id),
    )
    relations_to_process = cursor.fetchall()

    for r in relations_to_process:
        r_id = r["relation_id"]
        type_id = r["relation_type_id"]
        started_on = r["started_on"]
        ended_on = r["ended_on"]
        note = r["note"]

        new_subj = to_person_id if r["subject_person_id"] == from_person_id else r["subject_person_id"]
        new_obj = to_person_id if r["object_person_id"] == from_person_id else r["object_person_id"]

        if r["directionality"] == "symmetric":
            if new_subj > new_obj:
                new_subj, new_obj = new_obj, new_subj

        # Check semantic collision with existing target relation
        cursor.execute(
            """
            SELECT relation_id, note FROM person_relations
            WHERE relation_type_id = ? AND subject_person_id = ? AND object_person_id = ?
              AND COALESCE(started_on, '') = COALESCE(?, '')
              AND COALESCE(ended_on, '') = COALESCE(?, '')
              AND relation_id != ?
            """,
            (type_id, new_subj, new_obj, started_on or "", ended_on or "", r_id),
        )
        existing_target = cursor.fetchone()

        if existing_target is not None:
            surviving_id = existing_target["relation_id"]
            merged_note = concatenate_notes(existing_target["note"], note)

            cursor.execute(
                "UPDATE person_relations SET note = ?, updated_at = ? WHERE relation_id = ?",
                (merged_note, now_iso, surviving_id),
            )

            # Move evidence to surviving_id with deduplication
            cursor.execute(
                "SELECT source_type, source_ref, quote, note, observed_at FROM person_relation_evidence WHERE relation_id = ?",
                (r_id,),
            )
            evs = [dict(ev) for ev in cursor.fetchall()]
            deduplicate_and_add_evidence(cursor, surviving_id, evs, now_iso)

            # Delete transferred relation r_id
            cursor.execute("DELETE FROM person_relations WHERE relation_id = ?", (r_id,))
        else:
            # Simple endpoint update
            cursor.execute(
                "UPDATE person_relations SET subject_person_id = ?, object_person_id = ?, updated_at = ? WHERE relation_id = ?",
                (new_subj, new_obj, now_iso, r_id),
            )


# --- Public Service Functions (Managing DB connection/transaction) ---


def list_person_relation_types() -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT relation_type_id, slug, forward_label, reverse_label, directionality,
                   description, is_builtin, is_active, created_at, updated_at
            FROM person_relation_types
            ORDER BY is_builtin DESC, slug ASC
            """
        )
        rows = cursor.fetchall()
        return [
            {
                "relation_type_id": r["relation_type_id"],
                "slug": r["slug"],
                "forward_label": r["forward_label"],
                "reverse_label": r["reverse_label"],
                "directionality": r["directionality"],
                "description": r["description"],
                "is_builtin": bool(r["is_builtin"]),
                "is_active": bool(r["is_active"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def create_person_relation_type(
    slug: str,
    forward_label: str,
    reverse_label: str,
    directionality: Literal["directed", "symmetric"],
    description: Optional[str] = None,
) -> dict[str, Any]:
    slug_clean = slug.strip()
    f_label = forward_label.strip()
    r_label = reverse_label.strip()
    if not slug_clean or not f_label or not r_label:
        raise ValueError("slug, forward_label, and reverse_label must not be empty")
    if directionality not in ("directed", "symmetric"):
        raise ValueError("directionality must be 'directed' or 'symmetric'")

    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            cursor.execute("SELECT relation_type_id FROM person_relation_types WHERE slug = ?", (slug_clean,))
            if cursor.fetchone() is not None:
                raise SlugConflictError(f"Relation type slug already exists: {slug_clean}")

            type_id = f"rlt_{uuid.uuid4().hex}"
            now_iso = datetime.now(JST).isoformat()
            cursor.execute(
                """
                INSERT INTO person_relation_types (
                    relation_type_id, slug, forward_label, reverse_label, directionality,
                    description, is_builtin, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                """,
                (type_id, slug_clean, f_label, r_label, directionality, description, now_iso, now_iso),
            )
            cursor.execute(
                """
                SELECT relation_type_id, slug, forward_label, reverse_label, directionality,
                       description, is_builtin, is_active, created_at, updated_at
                FROM person_relation_types WHERE relation_type_id = ?
                """,
                (type_id,),
            )
            r = dict(cursor.fetchone())
            r["is_builtin"] = bool(r["is_builtin"])
            r["is_active"] = bool(r["is_active"])
            return r
    finally:
        conn.close()


def update_person_relation_type(
    relation_type_id: str,
    forward_label: Optional[str] = None,
    reverse_label: Optional[str] = None,
    description: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT relation_type_id, forward_label, reverse_label, description, is_active "
                "FROM person_relation_types WHERE relation_type_id = ?",
                (relation_type_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise FileNotFoundError(f"Relation type not found: {relation_type_id}")
            curr = dict(row)

            new_f = forward_label.strip() if forward_label is not None else curr["forward_label"]
            new_r = reverse_label.strip() if reverse_label is not None else curr["reverse_label"]
            if not new_f or not new_r:
                raise ValueError("forward_label and reverse_label must not be empty")

            new_desc = description if description is not None else curr["description"]
            new_active = int(is_active) if is_active is not None else curr["is_active"]
            now_iso = datetime.now(JST).isoformat()

            cursor.execute(
                """
                UPDATE person_relation_types
                SET forward_label = ?, reverse_label = ?, description = ?, is_active = ?, updated_at = ?
                WHERE relation_type_id = ?
                """,
                (new_f, new_r, new_desc, new_active, now_iso, relation_type_id),
            )

            cursor.execute(
                """
                SELECT relation_type_id, slug, forward_label, reverse_label, directionality,
                       description, is_builtin, is_active, created_at, updated_at
                FROM person_relation_types WHERE relation_type_id = ?
                """,
                (relation_type_id,),
            )
            r = dict(cursor.fetchone())
            r["is_builtin"] = bool(r["is_builtin"])
            r["is_active"] = bool(r["is_active"])
            return r
    finally:
        conn.close()


def list_person_relations_for_person(
    person_id: str, status_filter: Optional[str] = None
) -> list[dict[str, Any]]:
    if status_filter and status_filter not in ("upcoming", "active", "ended", "undated"):
        raise ValueError(f"Invalid status filter: {status_filter}")

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT person_id FROM people WHERE person_id = ?", (person_id,))
        if cursor.fetchone() is None:
            raise FileNotFoundError(f"Person not found: {person_id}")

        cursor.execute(
            "SELECT relation_id FROM person_relations WHERE subject_person_id = ? OR object_person_id = ? "
            "ORDER BY created_at DESC",
            (person_id, person_id),
        )
        rel_ids = [r["relation_id"] for r in cursor.fetchall()]

        results = []
        for r_id in rel_ids:
            rel = get_person_relation_by_id_in_tx(cursor, r_id)
            if status_filter and rel["status"] != status_filter:
                continue
            results.append(rel)
        return results
    finally:
        conn.close()


def list_person_relations(
    *,
    person_id: Optional[str] = None,
    q: Optional[str] = None,
    relation_type_id: Optional[str] = None,
    status: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    include_inactive_types: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """List relations across people with filters and page-based pagination.

    ``person_id`` matches either endpoint. ``q`` matches the display name,
    normalized name, or alias of either endpoint. ``from_date`` / ``to_date``
    are partial dates and select relations whose period overlaps the range
    (undated relations are treated as unbounded, matching
    ``temporal_ranges_overlap``). Inactive relation types are hidden by
    default and can be included explicitly.
    """
    if status and status not in ("upcoming", "active", "ended", "undated"):
        raise ValueError(f"Invalid status filter: {status}")
    if limit < 1 or limit > 100:
        raise ValueError("Limit must be between 1 and 100")
    if offset < 0:
        raise ValueError("Offset must be non-negative")

    person_id_value = person_id.strip() if person_id and person_id.strip() else None
    q_value = q.strip() if q and q.strip() else None
    relation_type_value = (
        relation_type_id.strip()
        if relation_type_id and relation_type_id.strip()
        else None
    )

    today = datetime.now(JST).strftime("%Y-%m-%d")
    from_min: Optional[str] = None
    to_max: Optional[str] = None
    if from_date and str(from_date).strip():
        from_min, _ = get_partial_date_bounds(
            parse_and_normalize_partial_date(str(from_date))
        )
    if to_date and str(to_date).strip():
        _, to_max = get_partial_date_bounds(
            parse_and_normalize_partial_date(str(to_date))
        )
    if from_min and to_max and from_min > to_max:
        raise ValueError("from must be less than or equal to to")

    conditions: list[str] = []
    params: list[Any] = []

    if person_id_value:
        conditions.append("(r.subject_person_id = ? OR r.object_person_id = ?)")
        params.extend([person_id_value, person_id_value])
    if relation_type_value:
        conditions.append("r.relation_type_id = ?")
        params.append(relation_type_value)
    if not include_inactive_types:
        conditions.append("t.is_active = 1")

    if status == "upcoming":
        conditions.append("r.started_on_min IS NOT NULL AND r.started_on_min > ?")
        params.append(today)
    elif status == "ended":
        conditions.append("r.ended_on_max IS NOT NULL AND r.ended_on_max < ?")
        params.append(today)
    elif status == "active":
        conditions.append("NOT (r.started_on_min IS NULL AND r.ended_on_max IS NULL)")
        conditions.append("(r.started_on_min IS NULL OR r.started_on_min <= ?)")
        params.append(today)
        conditions.append("(r.ended_on_max IS NULL OR r.ended_on_max >= ?)")
        params.append(today)
    elif status == "undated":
        conditions.append("r.started_on_min IS NULL AND r.ended_on_max IS NULL")

    if from_min:
        conditions.append("(r.ended_on_max IS NULL OR r.ended_on_max >= ?)")
        params.append(from_min)
    if to_max:
        conditions.append("(r.started_on_min IS NULL OR r.started_on_min <= ?)")
        params.append(to_max)

    if q_value:
        pattern = f"%{unicodedata.normalize('NFKC', q_value).casefold()}%"
        name_clause = """
            (
                nfkc_casefold({alias}.display_name) LIKE ? OR
                nfkc_casefold({alias}.normalized_name) LIKE ? OR
                EXISTS (
                    SELECT 1 FROM person_aliases pa
                    WHERE pa.person_id = {alias}.person_id
                      AND (nfkc_casefold(pa.display_name) LIKE ?
                           OR nfkc_casefold(pa.normalized_name) LIKE ?)
                )
            )
        """
        conditions.append(
            "("
            + name_clause.format(alias="s")
            + " OR "
            + name_clause.format(alias="o")
            + ")"
        )
        params.extend([pattern] * 8)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    base_from = """
        FROM person_relations r
        JOIN person_relation_types t ON t.relation_type_id = r.relation_type_id
        JOIN people s ON s.person_id = r.subject_person_id
        JOIN people o ON o.person_id = r.object_person_id
    """
    count_sql = f"SELECT COUNT(*) AS total {base_from}{where_clause}"
    data_sql = f"""
        SELECT r.relation_id, r.subject_person_id, r.object_person_id,
               r.relation_type_id, r.started_on, r.ended_on, r.note,
               r.created_at, r.updated_at,
               t.slug, t.forward_label, t.reverse_label, t.directionality,
               t.description, t.is_builtin, t.is_active,
               t.created_at AS type_created_at, t.updated_at AS type_updated_at,
               s.display_name AS subject_display_name,
               o.display_name AS object_display_name,
               (SELECT COUNT(*) FROM person_relation_evidence e
                WHERE e.relation_id = r.relation_id) AS evidence_count
        {base_from}{where_clause}
        ORDER BY r.updated_at DESC, r.relation_id DESC
        LIMIT ? OFFSET ?
    """

    conn = get_db_connection()
    try:
        register_nfkc_casefold(conn)
        cursor = conn.cursor()
        if person_id_value:
            cursor.execute(
                "SELECT person_id FROM people WHERE person_id = ?",
                (person_id_value,),
            )
            if cursor.fetchone() is None:
                raise FileNotFoundError(f"Person not found: {person_id_value}")
        cursor.execute(count_sql, params)
        total = cursor.fetchone()["total"]
        cursor.execute(data_sql, [*params, limit, offset])
        rows = [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "relation_id": row["relation_id"],
                "subject": {
                    "person_id": row["subject_person_id"],
                    "display_name": row["subject_display_name"],
                },
                "object": {
                    "person_id": row["object_person_id"],
                    "display_name": row["object_display_name"],
                },
                "relation_type": {
                    "relation_type_id": row["relation_type_id"],
                    "slug": row["slug"],
                    "forward_label": row["forward_label"],
                    "reverse_label": row["reverse_label"],
                    "directionality": row["directionality"],
                    "description": row["description"],
                    "is_builtin": bool(row["is_builtin"]),
                    "is_active": bool(row["is_active"]),
                    "created_at": row["type_created_at"],
                    "updated_at": row["type_updated_at"],
                },
                "started_on": row["started_on"],
                "ended_on": row["ended_on"],
                "note": row["note"],
                "status": compute_relation_status(
                    row["started_on"], row["ended_on"], today
                ),
                "evidence_count": row["evidence_count"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_person_relation(relation_id: str) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        return get_person_relation_by_id_in_tx(cursor, relation_id)
    finally:
        conn.close()


def create_person_relation(
    person_id: str,
    subject_person_id: str,
    object_person_id: str,
    relation_type_id: str,
    started_on: Optional[str] = None,
    ended_on: Optional[str] = None,
    note: Optional[str] = None,
    initial_evidence: Optional[list[dict[str, Any]]] = None,
) -> tuple[dict[str, Any], Literal["created", "merged_into_existing"]]:
    if person_id not in (subject_person_id, object_person_id):
        raise ValueError("URL person_id must match either subject_person_id or object_person_id")

    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            # Verify subject and object people exist
            cursor.execute("SELECT person_id FROM people WHERE person_id = ?", (subject_person_id,))
            if cursor.fetchone() is None:
                raise FileNotFoundError(f"Person not found: {subject_person_id}")
            cursor.execute("SELECT person_id FROM people WHERE person_id = ?", (object_person_id,))
            if cursor.fetchone() is None:
                raise FileNotFoundError(f"Person not found: {object_person_id}")

            return create_person_relation_in_tx(
                cursor,
                subject_person_id=subject_person_id,
                object_person_id=object_person_id,
                relation_type_id=relation_type_id,
                started_on=started_on,
                ended_on=ended_on,
                note=note,
                initial_evidence=initial_evidence,
            )
    finally:
        conn.close()


def update_person_relation(
    relation_id: str,
    started_on: Optional[str] = None,
    ended_on: Optional[str] = None,
    note: Optional[str] = None,
    provided: Collection[str] | None = None,
) -> tuple[dict[str, Any], Literal["updated", "merged_into_existing"]]:
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            return update_person_relation_in_tx(
                cursor,
                relation_id=relation_id,
                started_on=started_on,
                ended_on=ended_on,
                note=note,
                provided=provided,
            )
    finally:
        conn.close()


def delete_person_relation(relation_id: str) -> None:
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            delete_person_relation_in_tx(cursor, relation_id)
    finally:
        conn.close()


def add_relation_evidence(
    relation_id: str,
    source_type: str = "manual",
    source_ref: Optional[str] = None,
    quote: Optional[str] = None,
    note: Optional[str] = None,
    observed_at: Optional[str] = None,
) -> dict[str, Any]:
    if source_type != "manual":
        raise ValueError("source_type must be 'manual'")
    if observed_at is not None:
        validate_dates(observed_at, None)
    if _is_empty_evidence(
        {
            "source_ref": source_ref,
            "quote": quote,
            "note": note,
            "observed_at": observed_at,
        }
    ):
        raise ValueError(
            "At least one of source_ref, quote, note, or observed_at is required"
        )

    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            # Existence check (raises FileNotFoundError for unknown IDs).
            get_person_relation_by_id_in_tx(cursor, relation_id)
            now_iso = datetime.now(JST).isoformat()
            deduplicate_and_add_evidence(
                cursor,
                relation_id,
                [
                    {
                        "source_type": source_type,
                        "source_ref": source_ref,
                        "quote": quote,
                        "note": note,
                        "observed_at": observed_at,
                    }
                ],
                now_iso,
            )
            return get_person_relation_by_id_in_tx(cursor, relation_id)
    finally:
        conn.close()


def update_relation_evidence(
    evidence_id: str,
    source_ref: Optional[str] = None,
    quote: Optional[str] = None,
    note: Optional[str] = None,
    observed_at: Optional[str] = None,
    provided: Collection[str] | None = None,
) -> dict[str, Any]:
    """Update evidence fields.

    ``provided`` holds explicitly supplied field names (see
    ``update_person_relation_in_tx``): explicit ``None`` clears to NULL.
    """
    if observed_at is not None:
        validate_dates(observed_at, None)

    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT evidence_id, relation_id, source_ref, quote, note, observed_at "
                "FROM person_relation_evidence WHERE evidence_id = ?",
                (evidence_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise FileNotFoundError(f"Relation evidence not found: {evidence_id}")
            ev = dict(row)

            now_iso = datetime.now(JST).isoformat()
            if provided is None:
                new_ref = source_ref if source_ref is not None else ev["source_ref"]
                new_quote = quote if quote is not None else ev["quote"]
                new_note = note if note is not None else ev["note"]
                new_obs = observed_at if observed_at is not None else ev["observed_at"]
            else:
                new_ref = source_ref if "source_ref" in provided else ev["source_ref"]
                new_quote = quote if "quote" in provided else ev["quote"]
                new_note = note if "note" in provided else ev["note"]
                new_obs = observed_at if "observed_at" in provided else ev["observed_at"]

            cursor.execute(
                """
                UPDATE person_relation_evidence
                SET source_ref = ?, quote = ?, note = ?, observed_at = ?, updated_at = ?
                WHERE evidence_id = ?
                """,
                (new_ref, new_quote, new_note, new_obs, now_iso, evidence_id),
            )
            return get_person_relation_by_id_in_tx(cursor, ev["relation_id"])
    finally:
        conn.close()


def delete_relation_evidence(evidence_id: str) -> None:
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT evidence_id FROM person_relation_evidence WHERE evidence_id = ?",
                (evidence_id,),
            )
            if cursor.fetchone() is None:
                raise FileNotFoundError(f"Relation evidence not found: {evidence_id}")
            cursor.execute("DELETE FROM person_relation_evidence WHERE evidence_id = ?", (evidence_id,))
    finally:
        conn.close()


def get_person_relations_for_ai(person_id: str) -> list[dict[str, Any]]:
    """Return minimal direct person relations projection for AI tools (people_get).

    Returns list of dicts with 7 exact fields:
    - person_id: partner person ID
    - display_name: partner display name
    - relation: label from target person's perspective (forward_label if subject, reverse_label if object)
    - relation_type_slug: relation type slug
    - endpoint_role: 'subject' or 'object' (target person's role)
    - started_on: YYYY, YYYY-MM, YYYY-MM-DD, or None (normalized partial date)
    - ended_on: YYYY, YYYY-MM, YYYY-MM-DD, or None (normalized partial date)

    Sorted by created_at DESC, relation_id ASC.
    Returns [] if no direct relations exist.
    """
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT r.relation_id, r.subject_person_id, r.object_person_id,
                   r.started_on, r.ended_on, r.created_at,
                   t.slug AS relation_type_slug, t.forward_label, t.reverse_label,
                   sp.display_name AS subject_display_name,
                   op.display_name AS object_display_name
            FROM person_relations r
            JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
            LEFT JOIN people sp ON r.subject_person_id = sp.person_id
            LEFT JOIN people op ON r.object_person_id = op.person_id
            WHERE r.subject_person_id = ? OR r.object_person_id = ?
            ORDER BY r.created_at DESC, r.relation_id ASC
            """,
            (person_id, person_id),
        )
        rows = cursor.fetchall()
        result = []
        for r in rows:
            is_subject = (r["subject_person_id"] == person_id)
            if is_subject:
                partner_id = r["object_person_id"]
                partner_name = r["object_display_name"] or partner_id
                relation_label = r["forward_label"]
                endpoint_role = "subject"
            else:
                partner_id = r["subject_person_id"]
                partner_name = r["subject_display_name"] or partner_id
                relation_label = r["reverse_label"]
                endpoint_role = "object"

            result.append(
                {
                    "person_id": partner_id,
                    "display_name": partner_name,
                    "relation": relation_label,
                    "relation_type_slug": r["relation_type_slug"],
                    "endpoint_role": endpoint_role,
                    "started_on": r["started_on"],
                    "ended_on": r["ended_on"],
                }
            )
        return result
    finally:
        conn.close()


_WALK_MAX_HOPS = 3
_WALK_DEFAULT_MAX_NODES = 50
_WALK_DEFAULT_MAX_EDGES = 200


def _fetch_relations_touching(
    cursor: sqlite3.Cursor,
    frontier: Collection[str],
    direction: Literal["both", "outgoing", "incoming"],
) -> list[sqlite3.Row]:
    placeholders = ", ".join("?" for _ in frontier)
    params: list[Any] = list(frontier)
    if direction == "outgoing":
        where = f"r.subject_person_id IN ({placeholders})"
    elif direction == "incoming":
        where = f"r.object_person_id IN ({placeholders})"
    else:
        where = (
            f"r.subject_person_id IN ({placeholders}) "
            f"OR r.object_person_id IN ({placeholders})"
        )
        params = params * 2
    cursor.execute(
        f"""
        SELECT r.relation_id, r.subject_person_id, r.object_person_id,
               r.started_on, r.ended_on,
               t.slug AS relation_type_slug, t.forward_label,
               sp.display_name AS subject_display_name,
               op.display_name AS object_display_name
        FROM person_relations r
        JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
        LEFT JOIN people sp ON r.subject_person_id = sp.person_id
        LEFT JOIN people op ON r.object_person_id = op.person_id
        WHERE {where}
        ORDER BY r.created_at DESC, r.relation_id ASC
        """,
        params,
    )
    return cursor.fetchall()


def _relation_status_if_selected(
    row: sqlite3.Row,
    slug_filter: Optional[set[str]],
    status_filter: Optional[set[str]],
    status_cache: dict[str, str],
) -> Optional[str]:
    slug = row["relation_type_slug"]
    if slug_filter is not None and slug not in slug_filter:
        return None
    relation_id = row["relation_id"]
    status = status_cache.get(relation_id)
    if status is None:
        status = compute_relation_status(row["started_on"], row["ended_on"])
        status_cache[relation_id] = status
    if status_filter is not None and status not in status_filter:
        return None
    return status


def walk_person_relations_for_ai(
    person_id: str,
    max_hops: int = 2,
    relation_type_slugs: Optional[Collection[str]] = None,
    statuses: Optional[Collection[str]] = None,
    direction: Literal["both", "outgoing", "incoming"] = "both",
    max_nodes: int = _WALK_DEFAULT_MAX_NODES,
    max_edges: int = _WALK_DEFAULT_MAX_EDGES,
) -> dict[str, Any]:
    """Walk person relations up to ``max_hops`` and return a bounded graph.

    Breadth-first from ``person_id``. ``direction`` decides which edges are
    traversed: ``outgoing`` follows subject -> object, ``incoming`` follows
    object -> subject, ``both`` (default) ignores orientation. Optional
    ``relation_type_slugs`` / ``statuses`` filters restrict traversal and the
    returned edges. The result is the induced subgraph over the reachable
    nodes: nodes carry their shortest hop from the root, edges carry the
    forward label and computed status. Internal IDs, notes, descriptions and
    evidence are never exposed (matches ``get_person_relations_for_ai``).

    ``max_hops`` is capped at 3. ``max_nodes`` / ``max_edges`` bound the
    output; when a bound is hit ``truncated`` is True. Returns
    ``{"error": "人物が見つかりません"}`` when the root person does not exist.
    """
    if not isinstance(max_hops, int) or max_hops < 1 or max_hops > _WALK_MAX_HOPS:
        raise ValueError(f"max_hops must be between 1 and {_WALK_MAX_HOPS}")
    if max_nodes < 1:
        raise ValueError("max_nodes must be >= 1")
    if max_edges < 1:
        raise ValueError("max_edges must be >= 1")
    if direction not in ("both", "outgoing", "incoming"):
        raise ValueError("direction must be one of: both, outgoing, incoming")

    slug_filter: Optional[set[str]] = None
    if relation_type_slugs is not None:
        slug_filter = {str(s) for s in relation_type_slugs if str(s)}
    status_filter: Optional[set[str]] = None
    if statuses is not None:
        status_filter = {str(s) for s in statuses if str(s)}

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT person_id, display_name FROM people WHERE person_id = ?",
            (person_id,),
        )
        root_row = cursor.fetchone()
        if root_row is None:
            return {"error": "人物が見つかりません"}
        root_name = root_row["display_name"] or person_id

        visited: dict[str, int] = {person_id: 0}
        names: dict[str, str] = {person_id: root_name}
        truncated = False
        frontier = [person_id]
        status_cache: dict[str, str] = {}

        for hop in range(1, max_hops + 1):
            if not frontier:
                break
            rows = _fetch_relations_touching(cursor, frontier, direction)
            next_frontier: list[str] = []
            for row in rows:
                if _relation_status_if_selected(row, slug_filter, status_filter, status_cache) is None:
                    continue
                if direction == "outgoing":
                    candidates = [(row["object_person_id"], row["object_display_name"])]
                elif direction == "incoming":
                    candidates = [(row["subject_person_id"], row["subject_display_name"])]
                else:
                    candidates = []
                    if row["subject_person_id"] in frontier:
                        candidates.append((row["object_person_id"], row["object_display_name"]))
                    if row["object_person_id"] in frontier:
                        candidates.append((row["subject_person_id"], row["subject_display_name"]))
                for neighbor_id, neighbor_name in candidates:
                    if neighbor_id in visited:
                        continue
                    if len(visited) >= max_nodes:
                        truncated = True
                        continue
                    visited[neighbor_id] = hop
                    names[neighbor_id] = neighbor_name or neighbor_id
                    next_frontier.append(neighbor_id)
            frontier = next_frontier

        edges: dict[str, dict[str, Any]] = {}
        visited_ids = list(visited)
        placeholders = ", ".join("?" for _ in visited_ids)
        cursor.execute(
            f"""
            SELECT r.relation_id, r.subject_person_id, r.object_person_id,
                   r.started_on, r.ended_on,
                   t.slug AS relation_type_slug, t.forward_label
            FROM person_relations r
            JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
            WHERE r.subject_person_id IN ({placeholders})
              AND r.object_person_id IN ({placeholders})
            ORDER BY r.created_at DESC, r.relation_id ASC
            """,
            visited_ids * 2,
        )
        for row in cursor.fetchall():
            rel_status = _relation_status_if_selected(row, slug_filter, status_filter, status_cache)
            if rel_status is None:
                continue
            if len(edges) >= max_edges:
                truncated = True
                continue
            edges[row["relation_id"]] = {
                "from_person_id": row["subject_person_id"],
                "to_person_id": row["object_person_id"],
                "relation": row["forward_label"],
                "relation_type_slug": row["relation_type_slug"],
                "status": rel_status,
                "started_on": row["started_on"],
                "ended_on": row["ended_on"],
            }

        nodes = [
            {"person_id": pid, "display_name": names.get(pid, pid), "hop": hop}
            for pid, hop in sorted(
                visited.items(),
                key=lambda kv: (kv[1], names.get(kv[0], kv[0]), kv[0]),
            )
        ]
        edge_list = sorted(
            edges.values(),
            key=lambda e: (
                e["from_person_id"],
                e["to_person_id"],
                e["relation_type_slug"],
                e["started_on"] or "",
                e["ended_on"] or "",
            ),
        )
        return {
            "root": {"person_id": person_id, "display_name": root_name},
            "max_hops": max_hops,
            "direction": direction,
            "nodes": nodes,
            "edges": edge_list,
            "truncated": truncated,
        }
    finally:
        conn.close()


def get_relationship_to_principal_for_ai(
    target_person_id: str,
    principal_person_id: Optional[str],
    principal_display_name: Optional[str],
    today_str: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Return relationship_to_principal projection for AI tools (people_get).

    - If principal_person_id is None / unset -> returns None.
    - If target_person_id == principal_person_id:
        returns {
            "principal_person_id": principal_person_id,
            "principal_display_name": principal_display_name,
            "is_principal": True,
            "relations": []
        }
    - If target_person_id != principal_person_id:
        returns {
            "principal_person_id": principal_person_id,
            "principal_display_name": principal_display_name,
            "is_principal": False,
            "relations": [
                {
                    "person_to_principal": label,
                    "principal_to_person": label,
                    "relation_type_slug": slug,
                    "status": "active"|"undated"|"ended"|"upcoming",
                    "started_on": YYYY|YYYY-MM|YYYY-MM-DD|None,
                    "ended_on": YYYY|YYYY-MM|YYYY-MM-DD|None,
                }, ...
            ]
        }
    """
    if not principal_person_id:
        return None

    if target_person_id == principal_person_id:
        return {
            "principal_person_id": principal_person_id,
            "principal_display_name": principal_display_name or principal_person_id,
            "is_principal": True,
            "relations": [],
        }

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT r.subject_person_id, r.object_person_id,
                   r.started_on, r.ended_on,
                   t.slug AS relation_type_slug, t.forward_label, t.reverse_label
            FROM person_relations r
            JOIN person_relation_types t ON r.relation_type_id = t.relation_type_id
            WHERE (r.subject_person_id = ? AND r.object_person_id = ?)
               OR (r.subject_person_id = ? AND r.object_person_id = ?)
            ORDER BY r.created_at DESC, r.relation_id ASC
            """,
            (target_person_id, principal_person_id, principal_person_id, target_person_id),
        )
        rows = cursor.fetchall()
        relations = []
        for r in rows:
            is_target_subject = (r["subject_person_id"] == target_person_id)
            if is_target_subject:
                # Target is subject, Principal is object
                person_to_principal = r["forward_label"]
                principal_to_person = r["reverse_label"]
            else:
                # Target is object, Principal is subject
                person_to_principal = r["reverse_label"]
                principal_to_person = r["forward_label"]

            rel_status = compute_relation_status(
                started_on=r["started_on"],
                ended_on=r["ended_on"],
                today_str=today_str,
            )

            relations.append(
                {
                    "person_to_principal": person_to_principal,
                    "principal_to_person": principal_to_person,
                    "relation_type_slug": r["relation_type_slug"],
                    "status": rel_status,
                    "started_on": r["started_on"],
                    "ended_on": r["ended_on"],
                }
            )

        return {
            "principal_person_id": principal_person_id,
            "principal_display_name": principal_display_name or principal_person_id,
            "is_principal": False,
            "relations": relations,
        }
    finally:
        conn.close()
