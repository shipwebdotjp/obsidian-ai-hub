"""Content store and vectorsearch source registration service (plan Phase 1 items 3-4).

The content store tests pin the application-owned root, content-addressed
paths, idempotent writes, and the inherited containment rules. The service
tests use a fake Notebook store module so they cover the orchestration order
without touching a database; the real store is exercised by the migration
tests.
"""

from __future__ import annotations

import hashlib
import sys
import types
from pathlib import Path

import pytest

from obsidian_ai_hub.notebooks import content_store, service
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.notebooks.vectorsearch_source import VectorSearchProvider
from obsidian_ai_hub.utils import config as app_config


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Replace ``obsidian_ai_hub.notebooks.store`` for service tests."""
    module = types.ModuleType("obsidian_ai_hub.notebooks.store")
    module.calls = []  # type: ignore[attr-defined]

    def add_source(provider_kind, canonical_key, **kwargs):
        module.calls.append(  # type: ignore[attr-defined]
            ("add_source", provider_kind, canonical_key, kwargs)
        )
        return {"source_id": "src_1", "provider_kind": provider_kind,
                "canonical_key": canonical_key}

    def add_representation(source_id, kind, **kwargs):
        module.calls.append(  # type: ignore[attr-defined]
            ("add_representation", source_id, kind, kwargs)
        )
        return {"representation_id": "rep_1", "source_id": source_id}

    def add_notebook_source(notebook_id, source_id, **kwargs):
        module.calls.append(  # type: ignore[attr-defined]
            ("add_notebook_source", notebook_id, source_id, kwargs)
        )
        return {"notebook_source_id": "ns_1", "notebook_id": notebook_id}

    module.add_source = add_source  # type: ignore[attr-defined]
    module.add_representation = add_representation  # type: ignore[attr-defined]
    module.add_notebook_source = add_notebook_source  # type: ignore[attr-defined]
    monkeypatch.setitem(
        sys.modules, "obsidian_ai_hub.notebooks.store", module
    )
    return module


def _candidate(**overrides) -> SourceCandidate:
    values = {
        "provider_kind": "vectorsearch",
        "canonical_key": "2026001",
        "normalized_url": "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001",
        "title": "祈りを学ぶ",
        "language": "ja",
        "excerpt": "祈りは神との親しい関係を保つ助けになります。",
        "position_label": "15",
        "raw_metadata": {
            "docid": "2026001",
            "paragraph": "15",
            "book": "ものみの塔 2026年第1号",
            "collection": "wol-ja",
        },
    }
    values.update(overrides)
    return SourceCandidate(**values)


def test_put_bytes_uses_content_addressed_relative_path(tmp_path):
    data = b"excerpt body"

    result = content_store.put_bytes(data)

    digest = hashlib.sha256(data).hexdigest()
    assert result == {
        "content_path": f"{digest[0:2]}/{digest[2:4]}/{digest}",
        "content_hash": digest,
        "size": len(data),
    }
    root = Path(app_config.CONTENT_STORE_ROOT)
    assert root.resolve().is_relative_to(tmp_path.resolve())
    stored = root / result["content_path"]
    assert stored.read_bytes() == data
    assert list(root.rglob("*.part")) == []


def test_put_bytes_is_idempotent_on_hash(tmp_path):
    data = b"same excerpt"

    first = content_store.put_bytes(data)
    second = content_store.put_bytes(data)

    assert first == second
    root = Path(app_config.CONTENT_STORE_ROOT)
    assert len([p for p in root.rglob("*") if p.is_file()]) == 1
    assert (root / first["content_path"]).read_bytes() == data


def test_put_bytes_separates_different_content(tmp_path):
    first = content_store.put_bytes(b"one")
    second = content_store.put_bytes(b"two")

    assert first["content_path"] != second["content_path"]
    assert first["content_hash"] != second["content_hash"]


def test_suggest_name_does_not_change_the_content_path(tmp_path):
    data = b"named excerpt"

    plain = content_store.put_bytes(data)
    named = content_store.put_bytes(data, suggest_name="2026001.html")

    assert named == plain


@pytest.mark.parametrize("value", ["z" * 64, "A" * 64, "abc", "ab/cd"])
def test_content_relative_path_rejects_non_hex_digests(value):
    with pytest.raises(ValueError):
        content_store.content_relative_path(value)


def test_content_root_is_absolute(monkeypatch):
    monkeypatch.setattr(
        app_config, "CONTENT_STORE_ROOT", Path("relative-content-store")
    )

    root = content_store.content_root()

    assert root.is_absolute()
    assert root == (Path.cwd() / "relative-content-store").resolve()


@pytest.mark.parametrize("data", ["text", None, 3])
def test_put_bytes_rejects_non_bytes(data):
    with pytest.raises(ValueError):
        content_store.put_bytes(data)  # type: ignore[arg-type]


def test_put_bytes_rejects_symlink_escape(tmp_path):
    data = b"escape attempt"
    digest = hashlib.sha256(data).hexdigest()
    root = Path(app_config.CONTENT_STORE_ROOT)
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / digest[0:2]).symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError):
        content_store.put_bytes(data)

    assert list(outside.rglob("*")) == []


def test_register_vectorsearch_result_orchestrates_store_and_content(fake_store, tmp_path):
    result = service.register_vectorsearch_result("nb_1", _candidate())

    assert result["source"]["source_id"] == "src_1"
    assert result["representation"]["representation_id"] == "rep_1"
    assert result["notebook_source"]["notebook_source_id"] == "ns_1"

    assert [call[0] for call in fake_store.calls] == [
        "add_source",
        "add_representation",
        "add_notebook_source",
    ]

    _, provider_kind, canonical_key, source_kwargs = fake_store.calls[0]
    assert provider_kind == "vectorsearch"
    assert canonical_key == "2026001"
    assert source_kwargs["normalized_url"] == (
        "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001"
    )
    assert source_kwargs["title"] == "祈りを学ぶ"
    assert source_kwargs["language"] == "ja"
    assert source_kwargs["metadata"]["docid"] == "2026001"

    _, source_id, kind, representation_kwargs = fake_store.calls[1]
    assert source_id == "src_1"
    assert kind == "excerpt"
    assert representation_kwargs["status"] == "ready"
    stored = Path(app_config.CONTENT_STORE_ROOT) / (
        representation_kwargs["content_path"]
    )
    assert stored.read_bytes() == _candidate().excerpt.encode("utf-8")
    assert representation_kwargs["content_hash"] == hashlib.sha256(
        _candidate().excerpt.encode("utf-8")
    ).hexdigest()
    assert representation_kwargs["provider_metadata"]["position_label"] == "15"

    _, notebook_id, linked_source_id, link_kwargs = fake_store.calls[2]
    assert notebook_id == "nb_1"
    assert linked_source_id == "src_1"
    assert link_kwargs["context_policy"] == "retrievable"


def test_registering_the_same_source_in_two_notebooks_keeps_one_source(fake_store):
    service.register_vectorsearch_result("nb_1", _candidate())
    service.register_vectorsearch_result("nb_2", _candidate())

    source_calls = [c for c in fake_store.calls if c[0] == "add_source"]
    link_calls = [c for c in fake_store.calls if c[0] == "add_notebook_source"]
    assert [c[2] for c in source_calls] == ["2026001", "2026001"]
    assert [c[1] for c in link_calls] == ["nb_1", "nb_2"]
    assert {c[3]["context_policy"] for c in link_calls} == {"retrievable"}


def test_context_policy_accepts_retrievable(fake_store):
    service.register_vectorsearch_result(
        "nb_1", _candidate(), context_policy="retrievable"
    )

    assert fake_store.calls[-1][3]["context_policy"] == "retrievable"


def test_register_rejects_pinned_policy_before_writing(fake_store):
    with pytest.raises(ValueError, match="context_policy"):
        service.register_vectorsearch_result(
            "nb_1", _candidate(), context_policy="pinned"
        )

    assert fake_store.calls == []


def test_register_rejects_candidate_without_canonical_key(fake_store):
    with pytest.raises(ValueError, match="canonical_key"):
        service.register_vectorsearch_result(
            "nb_1", _candidate(canonical_key="")
        )

    assert fake_store.calls == []


def test_register_rejects_unsafe_canonical_key(fake_store):
    with pytest.raises(ValueError, match="normalized"):
        service.register_vectorsearch_result(
            "nb_1", _candidate(canonical_key="../admin")
        )

    assert fake_store.calls == []


def test_register_rejects_candidate_without_excerpt(fake_store):
    with pytest.raises(ValueError, match="excerpt"):
        service.register_vectorsearch_result("nb_1", _candidate(excerpt="   "))

    assert fake_store.calls == []
    assert not Path(app_config.CONTENT_STORE_ROOT).exists()


def test_register_rejects_foreign_provider(fake_store):
    with pytest.raises(ValueError, match="vectorsearch"):
        service.register_vectorsearch_result(
            "nb_1", _candidate(provider_kind="other")
        )

    assert fake_store.calls == []


def test_register_rejects_blank_notebook_id(fake_store):
    with pytest.raises(ValueError, match="notebook_id"):
        service.register_vectorsearch_result("  ", _candidate())

    assert fake_store.calls == []


def test_register_trims_the_notebook_id(fake_store):
    service.register_vectorsearch_result(" nb_1 ", _candidate())

    assert fake_store.calls[-1][1] == "nb_1"


def test_register_accepts_a_parsed_provider_candidate(fake_store, tmp_path):
    provider = VectorSearchProvider(
        base_url="https://wol.jw.org/ja/wol/d/r7/lp-j",
        search_loader=lambda query, limit: {
            "collection": "wol-ja",
            "results": [
                {
                    "metadata": {
                        "docid": "2026001",
                        "paragraph": "15",
                        "title": "祈りを学ぶ",
                        "book": "ものみの塔 2026年第1号",
                        "source": "/srv/vectorsearch/data/wol/2026/2026001.html",
                    },
                    "content": "祈りは神との親しい関係を保つ助けになります。",
                }
            ],
        }
    )
    candidate = provider.search("祈り", limit=1)[0]

    service.register_vectorsearch_result("nb_1", candidate)

    source_kwargs = fake_store.calls[0][3]
    assert source_kwargs["title"] == "祈りを学ぶ"
    assert "source" not in source_kwargs["metadata"]
    assert not any(
        isinstance(value, str) and value.startswith("/srv/")
        for value in source_kwargs["metadata"].values()
    )
