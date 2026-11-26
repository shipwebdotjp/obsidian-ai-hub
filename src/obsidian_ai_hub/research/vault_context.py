"""Format Vault search results and repair note links in research reports.

macOS keeps some Japanese file names in NFD (decomposed) form while LLMs emit
NFC (composed) text. Obsidian resolves ``[[...]]`` links by exact name, so an
NFC link to an NFD file does not open. This module keeps the on-disk name for
the link target and rewrites report links by comparing names after Unicode
normalization.
"""

from __future__ import annotations

from collections import Counter
import json
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata
from typing import Iterable, Optional

MAX_VAULT_CONTEXT_CHARS = 6000
MAX_VAULT_NOTE_CHARS = 1500

_WIKILINK_RE = re.compile(r"(!?)\[\[([^\[\]\n]+?)\]\]")
_MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[([^\]\n]*)\]\((?:<)?([^)>\n]+?)(?:>)?\)")


@dataclass(frozen=True)
class VaultNote:
    stem: str
    relative_path: str
    excerpt: str
    link_target: str


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _merge_chunks(chunks: Iterable[str]) -> str:
    merged = ""
    for chunk in chunks:
        text = chunk.strip()
        if not text:
            continue
        if not merged:
            merged = text
        elif text in merged:
            continue
        elif merged in text:
            merged = text
        else:
            merged = f"{merged}\n\n{text}"
    return merged


def parse_vault_results(raw: str) -> list[VaultNote]:
    """Parse the vector-search JSON into deduplicated notes.

    Results are chunks, so the same file can appear multiple times. Chunks are
    merged per file and each file becomes one note.
    """
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(items, list):
        return []

    grouped: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        metadata = item.get("metadata") or {}
        relative_path = str(metadata.get("relative_path") or "")
        if not relative_path:
            file_path = str(metadata.get("file_path") or "")
            source_path = str(metadata.get("source_path") or "")
            if file_path and source_path:
                try:
                    relative_path = str(Path(file_path).relative_to(source_path))
                except ValueError:
                    relative_path = Path(file_path).name
            elif file_path:
                relative_path = Path(file_path).name
        content = str(item.get("content") or "")
        if not relative_path or not content:
            continue

        key = _normalize(relative_path)
        entry = grouped.setdefault(
            key,
            {"relative_path": relative_path, "chunks": []},
        )
        entry["chunks"].append((metadata.get("chunk_index"), content))

    notes: list[VaultNote] = []
    for entry in grouped.values():
        # Unindexed chunks are real results too; keep them in input order
        # instead of colliding on a ``None`` dict key.
        chunks = [
            content
            for _index, content in sorted(
                entry["chunks"],
                key=lambda item: (item[0] is None, item[0]),
            )
        ]
        excerpt = _merge_chunks(chunks)[:MAX_VAULT_NOTE_CHARS].strip()
        relative_path = entry["relative_path"]
        notes.append(
            VaultNote(
                stem=Path(relative_path).stem,
                relative_path=relative_path,
                excerpt=excerpt,
                link_target="",
            )
        )

    stem_counts = Counter(_normalize(note.stem) for note in notes)
    resolved: list[VaultNote] = []
    for note in notes:
        if stem_counts[_normalize(note.stem)] == 1:
            link_target = note.stem
        else:
            link_target = str(Path(note.relative_path).with_suffix(""))
        resolved.append(
            VaultNote(
                stem=note.stem,
                relative_path=note.relative_path,
                excerpt=note.excerpt,
                link_target=link_target,
            )
        )
    return resolved


def render_vault_notes(notes: Iterable[VaultNote]) -> str:
    """Render Vault notes as a compact Markdown reference block.

    The link targets are the exact on-disk names, so copying them preserves
    the NFD form Obsidian expects.
    """
    note_list = list(notes)
    if not note_list:
        return ""

    parts = [
        "## Vaultの参考記録",
        "以下はユーザーのVaultにある過去の記録です。外部ソースの事実根拠ではなく、"
        "ユーザー自身の考えや過去の提案として扱ってください。"
        "参照した記録は本文と参考文献で `[[ノート名]]` の形式で示してください。"
        "ノート名は各見出しのリンクをそのままコピーし、文字を正規化しないでください。",
    ]

    remaining = MAX_VAULT_CONTEXT_CHARS
    for note in note_list:
        head = f"### [[{note.link_target}]]\nパス: `{note.relative_path}`"
        excerpt_label = "抜粋:\n"
        excerpt_budget = remaining - len(head) - len(excerpt_label)
        if excerpt_budget < 1:
            break
        excerpt = note.excerpt[:excerpt_budget]
        block = [head]
        if excerpt:
            block.append(f"{excerpt_label}{excerpt}")
        remaining -= len(head) + (len(excerpt_label) + len(excerpt) if excerpt else 0)
        parts.append("\n".join(block))

    return "\n\n".join(parts)


def _build_index(notes: Iterable[VaultNote]) -> dict[str, list[VaultNote]]:
    index: dict[str, list[VaultNote]] = {}
    for note in notes:
        keys = {
            _normalize(note.stem),
            _normalize(note.relative_path),
            _normalize(str(Path(note.relative_path).with_suffix(""))),
            _normalize(Path(note.relative_path).name),
        }
        for key in keys:
            index.setdefault(key, []).append(note)
    return index


def _match_note(
    target: str, index: dict[str, list[VaultNote]]
) -> Optional[VaultNote]:
    cleaned = target.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3]
    if not cleaned:
        return None

    for key in (_normalize(cleaned), _normalize(Path(cleaned).name)):
        matches = index.get(key)
        if not matches:
            continue
        unique = {note.relative_path: note for note in matches}
        if len(unique) == 1:
            return next(iter(unique.values()))
    return None


def _looks_like_note_name(text: str, note: VaultNote) -> bool:
    cleaned = text.strip().strip("`").strip()
    return _normalize(cleaned) in {
        _normalize(note.stem),
        _normalize(note.relative_path),
        _normalize(Path(note.relative_path).name),
    }


def rewrite_vault_links(markdown: str, notes: Iterable[VaultNote]) -> str:
    """Repair report links that point at known Vault notes.

    Wikilinks are matched after NFC normalization and rewritten with the exact
    on-disk name. Markdown links to Vault files are converted to wikilinks so
    they keep working when the report is moved or opened from another folder.
    """
    note_list = list(notes)
    if not markdown or not note_list:
        return markdown
    index = _build_index(note_list)

    def replace_wikilink(match: re.Match) -> str:
        bang, inner = match.group(1), match.group(2)
        target_part, alias_sep, alias = inner.partition("|")
        target, heading_sep, heading = target_part.partition("#")
        note = _match_note(target, index)
        if note is None:
            return match.group(0)
        rebuilt = note.link_target
        if heading_sep:
            rebuilt += heading_sep + heading
        if alias_sep:
            rebuilt += alias_sep + alias
        return f"{bang}[[{rebuilt}]]"

    markdown = _WIKILINK_RE.sub(replace_wikilink, markdown)

    def replace_markdown_link(match: re.Match) -> str:
        text, target = match.group(1), match.group(2).strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            return match.group(0)
        target_path, fragment_sep, fragment = target.partition("#")
        note = _match_note(target_path, index)
        if note is None:
            return match.group(0)
        link = note.link_target
        if fragment_sep:
            link += fragment_sep + fragment
        if _looks_like_note_name(text, note):
            return f"[[{link}]]"
        return f"[[{link}|{text}]]"

    return _MARKDOWN_LINK_RE.sub(replace_markdown_link, markdown)
