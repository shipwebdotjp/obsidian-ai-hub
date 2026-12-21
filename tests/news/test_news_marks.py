import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.news.marks import NewsMarkStore


@pytest.fixture
def store() -> NewsMarkStore:
    return NewsMarkStore(get_db_connection())


def test_set_get_and_update_mark(store: NewsMarkStore) -> None:
    created, was_created, previous_note = store.set_mark(
        "a1", status="candidate", note="切り口: 比較"
    )

    assert was_created is True
    assert previous_note is None
    assert created["status"] == "candidate"
    assert created["note"] == "切り口: 比較"
    assert created["marked_at"]
    assert created["updated_at"] == created["marked_at"]
    assert store.get_marks() == {"a1": created}

    updated, was_created, previous_note = store.set_mark(
        "a1", status="selected", note="尺: 3分"
    )
    assert was_created is False
    assert previous_note == "切り口: 比較"
    assert updated["status"] == "selected"
    assert updated["note"] == "尺: 3分"
    assert updated["marked_at"] == created["marked_at"]


def test_empty_note_is_stored_as_null(store: NewsMarkStore) -> None:
    mark, _, _ = store.set_mark("a1", status="candidate", note="   ")

    assert mark["note"] is None


def test_delete_mark_reports_whether_it_existed(store: NewsMarkStore) -> None:
    store.set_mark("a1", status="candidate", note=None)

    assert store.delete_mark("a1") is True
    assert store.delete_mark("a1") is False
    assert store.get_marks() == {}


def test_invalid_status_is_rejected(store: NewsMarkStore) -> None:
    with pytest.raises(ValueError):
        store.set_mark("a1", status="archived", note=None)
