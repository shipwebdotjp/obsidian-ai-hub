from __future__ import annotations

import pytest

from obsidian_ai_hub.todo.markdown import (
    TodoConflictError,
    TodoStructureError,
    add_item,
    delete_item,
    edit_item,
    migrate_legacy,
    move_item,
    parse_todo,
    render_lines,
    toggle_item,
)

SAMPLE = """# ToDo

> 導入文はそのまま保持する

---

## 急ぎの件

- [ ] 最初のタスク
- [x] もう終わったタスク
- [ ] 
  - [ ] 空行下のサブではない行

---

## 検討中の件

* [ ] これは古い形式のタスク

---

## 備考メモ

* [ ] メモ節のチェックは対象外

---

## 終わったこと（完了）

- [ ] 完了節の未チェック

---

## メモ

* 気づき
"""


def _lines(content: str) -> list[str]:
    return content.splitlines()


def _render(lines: list[str]) -> str:
    return render_lines(lines)


def test_parse_classifies_sections_and_items():
    parsed = parse_todo(SAMPLE)
    by_heading = {s.heading: s for s in parsed.sections}

    assert by_heading["急ぎの件"].kind == "open"
    assert by_heading["終わったこと（完了）"].kind == "completed"
    assert by_heading["備考メモ"].kind == "excluded"
    assert by_heading["検討中の件"].kind == "open"

    urgent = by_heading["急ぎの件"]
    # Empty checkbox line is not an item; the indented sub line is its own item.
    texts = [item.text for item in urgent.items]
    assert texts == ["最初のタスク", "もう終わったタスク", "空行下のサブではない行"]
    assert urgent.items[1].checked is True
    assert urgent.items[0].item_id == f"{urgent.ordinal}:0"


def test_toggle_open_item_moves_to_completed_end():
    parsed = parse_todo(SAMPLE)
    urgent = parsed.sections[0]
    item = urgent.items[0]
    new_lines = toggle_item(parsed.lines, item.item_id, item.text, True)
    reparsed = parse_todo(_render(new_lines))

    completed = next(s for s in reparsed.sections if s.kind == "completed")
    assert [i.text for i in completed.items][-1] == "最初のタスク"
    assert completed.items[-1].checked is True
    assert "最初のタスク" not in [i.text for i in reparsed.sections[0].items]
    # Untouched prose preserved.
    assert "> 導入文はそのまま保持する" in new_lines


def test_toggle_completed_item_returns_to_first_open_section():
    parsed = parse_todo(SAMPLE)
    completed = next(s for s in parsed.sections if s.kind == "completed")
    item = completed.items[0]
    new_lines = toggle_item(parsed.lines, item.item_id, item.text, False)
    reparsed = parse_todo(_render(new_lines))

    first_open = reparsed.sections[0]
    assert first_open.heading == "急ぎの件"
    assert [i.text for i in first_open.items][-1] == "完了節の未チェック"
    assert first_open.items[-1].checked is False


def test_toggle_without_completed_section_errors():
    content = "# ToDo\n\n## 急ぎの件\n\n- [ ] だけのタスク\n"
    parsed = parse_todo(content)
    item = parsed.sections[0].items[0]
    with pytest.raises(TodoStructureError):
        toggle_item(parsed.lines, item.item_id, item.text, True)


def test_expected_text_mismatch_conflicts_without_change():
    parsed = parse_todo(SAMPLE)
    item = parsed.sections[0].items[0]
    with pytest.raises(TodoConflictError):
        edit_item(parsed.lines, item.item_id, "書き換わった本文", "新しい本文")


def test_add_edit_move_delete_round_trip():
    parsed = parse_todo(SAMPLE)
    lines = add_item(parsed.lines, 0, "追加したタスク")
    reparsed = parse_todo(_render(lines))
    added = reparsed.sections[0].items[-1]
    assert added.text == "追加したタスク"
    assert added.checked is False

    lines = edit_item(lines, added.item_id, added.text, "編集したタスク")
    reparsed = parse_todo(_render(lines))
    assert reparsed.sections[0].items[-1].text == "編集したタスク"

    # Move to the "検討中の件" section (ordinal 1).
    lines = move_item(lines, added.item_id, "編集したタスク", 1)
    reparsed = parse_todo(_render(lines))
    assert reparsed.sections[1].items[-1].text == "編集したタスク"
    assert "編集したタスク" not in [i.text for i in reparsed.sections[0].items]

    moved_id = reparsed.sections[1].items[-1].item_id
    lines = delete_item(lines, moved_id, "編集したタスク")
    reparsed = parse_todo(_render(lines))
    assert "編集したタスク" not in [i.text for s in reparsed.sections for i in s.items]


def test_add_to_completed_section_is_checked():
    parsed = parse_todo(SAMPLE)
    completed = next(s for s in parsed.sections if s.kind == "completed")
    lines = add_item(parsed.lines, completed.ordinal, "完了扱いで追加")
    reparsed = parse_todo(_render(lines))
    new_completed = next(s for s in reparsed.sections if s.kind == "completed")
    assert new_completed.items[-1].checked is True


def test_migrate_legacy_moves_checked_and_drops_empty():
    new_content, moved, removed_empty = migrate_legacy(SAMPLE)
    assert moved == 1
    assert removed_empty == 1

    parsed = parse_todo(new_content)
    completed = next(s for s in parsed.sections if s.kind == "completed")
    assert [i.text for i in completed.items] == ["完了節の未チェック", "もう終わったタスク"]
    assert all(i.checked for i in completed.items if i.text == "もう終わったタスク")

    open_texts = [i.text for s in parsed.sections if s.kind == "open" for i in s.items]
    assert "もう終わったタスク" not in open_texts
    # Excluded memo content is preserved verbatim.
    assert "* [ ] メモ節のチェックは対象外" in new_content.splitlines()


def test_indented_sub_tasks_move_with_parent_block():
    content = (
        "# ToDo\n\n## 急ぎの件\n\n"
        "- [ ] 親タスク\n"
        "  - [ ] サブタスク\n"
        "  補足行\n"
        "- [ ] 別のタスク\n\n"
        "## 終わったこと（完了）\n\n- [x] 前の完了\n"
    )
    parsed = parse_todo(content)
    parent = parsed.sections[0].items[0]
    assert [i.text for i in parsed.sections[0].items] == ["親タスク", "別のタスク"]

    lines = toggle_item(parsed.lines, parent.item_id, parent.text, True)
    reparsed = parse_todo(_render(lines))
    rendered = _render(lines)
    assert "- [x] 親タスク" in rendered
    assert "  - [ ] サブタスク" in rendered
    assert "  補足行" in rendered
    completed = next(s for s in reparsed.sections if s.kind == "completed")
    assert "親タスク" in [i.text for i in completed.items]
    assert "サブタスク" not in [i.text for s in reparsed.sections for i in s.items]


def test_migrate_empty_only_needs_no_completed_section():
    content = "# ToDo\n\n## 急ぎの件\n\n- [ ] だけのタスク\n- [ ] \n"
    new_content, moved, removed_empty = migrate_legacy(content)
    assert (moved, removed_empty) == (0, 1)
    assert "だけのタスク" in new_content
    assert "- [ ] \n" not in new_content


@pytest.mark.parametrize(
    "bad_text",
    ["通常の文\n## 完了", "通常の文 セパレータ", "通常の文\x0b縦タブ", "通常の文NEL"],
)
def test_validate_rejects_all_line_separators(bad_text):
    from obsidian_ai_hub.todo.markdown import validate_item_text

    with pytest.raises(ValueError):
        validate_item_text(bad_text)


def test_migrate_drops_empty_lines_inside_moved_blocks():
    content = (
        "# ToDo\n\n## 急ぎの件\n\n"
        "- [x] 親タスク\n"
        "  - [ ] \n"
        "  サブ補足\n\n"
        "## 終わったこと（完了）\n\n- [x] 前の完了\n"
    )
    new_content, moved, removed_empty = migrate_legacy(content)
    assert moved == 1
    assert removed_empty == 1
    assert "親タスク" in new_content
    assert "サブ補足" in new_content
    assert "  - [ ] \n" not in new_content


def test_migrate_legacy_is_idempotent_on_migrated_content():
    once, _, _ = migrate_legacy(SAMPLE)
    twice, moved, removed_empty = migrate_legacy(once)
    assert (moved, removed_empty) == (0, 0)
    assert twice == once
