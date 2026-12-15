import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from obsidian_ai_hub.agents import runtime, store
from obsidian_ai_hub.utils import execution_logger


def _configure_astream(mock_llm: MagicMock, turns: list[object]) -> None:
    """Configure sequential async LLM turns from chunk lists or exceptions."""
    remaining_turns = iter(turns)

    async def astream(_messages):
        turn = next(remaining_turns)
        if isinstance(turn, BaseException):
            raise turn
        for chunk in turn:
            if isinstance(chunk, BaseException):
                raise chunk
            yield chunk

    mock_llm.astream.side_effect = astream


def _payloads(events: list[str]) -> list[dict]:
    return [json.loads(event.removeprefix("data: ").strip()) for event in events]


def test_validated_tool_calls_rejects_duplicate_provider_ids():
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "web_search", "args": {"query": "one"}, "id": "call_same"},
            {"name": "vault_search", "args": {"query": "two"}, "id": "call_same"},
        ],
    )

    with pytest.raises(ValueError, match="duplicate"):
        runtime._validated_tool_calls(
            message,
            {"web_search": object(), "vault_search": object()},
            iteration=1,
        )


@pytest.mark.anyio
async def test_agent_stream_attaches_llm_calls_to_the_agent_run(test_memory_db_path):
    agent = store.create_agent(
        name="Attribution Agent",
        system_prompt="Helpful assistant",
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "記録して")

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [[AIMessageChunk(content="ok", response_metadata={"finish_reason": "stop"})]],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm",
        return_value=mock_llm,
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="記録して",
            )
        ]

    assert events
    calls = execution_logger.list_llm_calls_for_agent_run(run["run_id"])
    assert len(calls) == 1
    detail = execution_logger.get_llm_call_detail(calls[0]["call_id"])
    assert detail is not None
    assert detail["agent_run_id"] == run["run_id"]
    # Agent attribution must not reuse the CLI command-run foreign key.
    assert detail["run_id"] is None
    # The context is cleared when the stream completes.
    assert execution_logger.current_agent_run_id.get() is None
    assert execution_logger.list_llm_calls_for_agent_run("arun_unrelated") == []


@pytest.mark.anyio
async def test_agent_stream_binds_parent_agent_id_in_trusted_ctx():
    """The main AI-agent runtime must generate and pass the parent agent_id
    (plus session/run ids) into the contextual tool resolver."""
    agent = store.create_agent(
        name="Context Agent",
        system_prompt="Helpful assistant",
        tool_ids=["web_search"],
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "hi")

    captured: dict = {}

    def fake_resolve(tool_ids, trusted_ctx):
        captured["tool_ids"] = list(tool_ids)
        captured["ctx"] = dict(trusted_ctx)
        return []

    mock_llm = MagicMock()
    _configure_astream(mock_llm, [[AIMessageChunk(content="ok")]])
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm",
            return_value=mock_llm,
        ) as mock_create_llm,
        patch(
            "obsidian_ai_hub.agents.runtime.registry.resolve_tools_with_context",
            side_effect=fake_resolve,
        ),
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="hi",
            )
        ]

    assert events
    assert captured["ctx"]["agent_id"] == agent["agent_id"]
    assert captured["ctx"]["session_id"] == session["session_id"]
    assert captured["ctx"]["run_id"] == run["run_id"]
    assert "web_search" in captured["tool_ids"]
    assert mock_create_llm.call_args.kwargs["max_tokens"] == 8192


@pytest.mark.anyio
async def test_agent_stream_sends_text_chunks_in_order_and_persists_exact_content():
    agent = store.create_agent(
        name="Stream Agent",
        system_prompt="Helpful assistant",
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "こんにちは")

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [
            [
                AIMessageChunk(content="こんにちは"),
                AIMessageChunk(
                    content="！お手伝いできますか？",
                    response_metadata={
                        "finish_reason": "stop",
                        "token_usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 20,
                            "total_tokens": 30,
                        },
                    },
                ),
            ]
        ],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="こんにちは",
            )
        ]

    payloads = _payloads(events)
    text_events = [payload for payload in payloads if payload["type"] == "text"]
    done_payload = next(payload for payload in payloads if payload["type"] == "done")
    final_text = "".join(payload["delta"] for payload in text_events)

    assert [payload["type"] for payload in payloads] == [
        "thinking",
        "text",
        "text",
        "done",
    ]
    assert final_text == "こんにちは！お手伝いできますか？"
    assert done_payload["message"]["content"] == final_text
    assert done_payload["run"]["status"] == "succeeded"

    db_run = store.get_run(run["run_id"])
    assert db_run["status"] == "succeeded"
    persisted_message = store.get_message(done_payload["message"]["message_id"])
    assert persisted_message["content"] == final_text

    logs, total = execution_logger.list_execution_logs(kind="llm")
    assert total == 1
    log = execution_logger.get_llm_call_detail(logs[0]["id"])
    assert log["status"] == "succeeded"
    assert log["response"] == final_text
    assert log["prompt_tokens"] == 10
    assert log["completion_tokens"] == 20
    assert log["total_tokens"] == 30
    assert log["finish_reason"] == "stop"


@pytest.mark.anyio
async def test_agent_stream_detects_and_executes_a_completed_tool_call():
    agent = store.create_agent(
        name="Tool Agent",
        system_prompt="Schedule manager",
        tool_ids=["calendar_create_proposal"],
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(
        session["session_id"], "8月25日10時に会議の予定を入れて"
    )

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [
            [
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "calendar_create_proposal",
                            "args": '{"title":"会議","start_time":"2026-08-25T10:00:00+09:00"',
                            "id": "call_123",
                            "index": 0,
                        }
                    ],
                ),
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": None,
                            "args": "}",
                            "id": None,
                            "index": 0,
                        }
                    ],
                ),
            ],
            [
                AIMessageChunk(content="カレンダーへの"),
                AIMessageChunk(content="予定追加申請（HITL）を作成しました。"),
            ],
        ],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="8月25日10時に会議の予定を入れて",
            )
        ]

    payloads = _payloads(events)
    detected = [
        payload for payload in payloads if payload["type"] == "tool_call_detected"
    ]
    starts = [payload for payload in payloads if payload["type"] == "tool_call_start"]
    ends = [payload for payload in payloads if payload["type"] == "tool_call_end"]
    done_payload = next(payload for payload in payloads if payload["type"] == "done")

    assert [payload["type"] for payload in payloads] == [
        "thinking",
        "tool_call_detected",
        "tool_call_start",
        "tool_call_end",
        "thinking",
        "text",
        "text",
        "done",
    ]
    assert detected == [
        {
            "type": "tool_call_detected",
            "call_key": "1:0",
            "tool_name": "calendar_create_proposal",
            "iteration": 1,
        }
    ]
    assert starts[0]["call_id"] == "call_123"
    assert starts[0]["call_key"] == detected[0]["call_key"]
    assert ends[0]["call_key"] == detected[0]["call_key"]
    assert ends[0]["status"] == "succeeded"
    assert (
        done_payload["message"]["content"]
        == "カレンダーへの予定追加申請（HITL）を作成しました。"
    )
    assert len(done_payload["hitl_run_ids"]) == 1
    assert done_payload["hitl_run_ids"][0].startswith("hrun_inbox_calendar_")

    db_run = store.get_run(run["run_id"])
    assert db_run["used_tools"] == ["calendar_create_proposal"]
    assert db_run["created_hitl_run_ids"] == done_payload["hitl_run_ids"]


@pytest.mark.anyio
async def test_agent_stream_validates_all_interleaved_tool_chunks_before_execution():
    agent = store.create_agent(
        name="Interleaved Tool Agent",
        system_prompt="Use tools",
        tool_ids=["web_search", "vault_search"],
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "do both")

    stream_finished = False
    calls: list[tuple[str, dict]] = []

    def first_invoke(args):
        assert stream_finished
        calls.append(("web_search", args))
        return "first result"

    def second_invoke(args):
        assert stream_finished
        calls.append(("vault_search", args))
        return "second result"

    first_tool = SimpleNamespace(
        name="web_search", invoke=MagicMock(side_effect=first_invoke)
    )
    second_tool = SimpleNamespace(
        name="vault_search", invoke=MagicMock(side_effect=second_invoke)
    )

    mock_llm = MagicMock()

    async def astream(_messages):
        nonlocal stream_finished
        turn = mock_llm.astream.call_count
        if turn == 1:
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "web_search",
                        "args": '{"value":',
                        "id": None,
                        "index": 0,
                    }
                ],
            )
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "vault_search",
                        "args": '{"value":',
                        "id": "call_second",
                        "index": 1,
                    }
                ],
            )
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": None,
                        "args": "1}",
                        "id": None,
                        "index": 0,
                    }
                ],
            )
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": None,
                        "args": "2}",
                        "id": None,
                        "index": 1,
                    }
                ],
            )
            stream_finished = True
        else:
            yield AIMessageChunk(content="both complete")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.registry.resolve_tools_with_context",
            return_value=[first_tool, second_tool],
        ),
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="do both",
            )
        ]

    payloads = _payloads(events)
    starts = [payload for payload in payloads if payload["type"] == "tool_call_start"]
    assert [payload["call_key"] for payload in starts] == ["1:0", "1:1"]
    assert starts[0]["call_id"] == "call_1_0"
    assert starts[1]["call_id"] == "call_second"
    assert calls == [("web_search", {"value": 1}), ("vault_search", {"value": 2})]
    assert payloads[-1]["type"] == "done"


@pytest.mark.anyio
async def test_agent_stream_rejects_invalid_tool_chunks_without_execution_or_hitl():
    agent = store.create_agent(
        name="Invalid Tool Agent",
        system_prompt="Use tools",
        tool_ids=["web_search"],
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "unsafe")
    safe_tool = SimpleNamespace(
        name="web_search", invoke=MagicMock(return_value="should not run")
    )

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [
            [
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "web_search",
                            "args": "{not valid json",
                            "id": "call_bad",
                            "index": 0,
                        }
                    ],
                )
            ]
        ],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.registry.resolve_tools_with_context",
            return_value=[safe_tool],
        ),
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="unsafe",
            )
        ]

    payloads = _payloads(events)
    safe_tool.invoke.assert_not_called()
    assert not [payload for payload in payloads if payload["type"] == "tool_call_start"]
    assert payloads[-1]["type"] == "error"
    db_run = store.get_run(run["run_id"])
    assert db_run["status"] == "failed"
    assert db_run["created_hitl_run_ids"] == []


@pytest.mark.anyio
async def test_agent_stream_error_handling_marks_run_and_llm_log_failed():
    agent = store.create_agent(
        name="Error Agent",
        system_prompt="Error tester",
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "テスト")

    mock_llm = MagicMock()
    _configure_astream(mock_llm, [RuntimeError("API key invalid")])
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="テスト",
            )
        ]

    payloads = _payloads(events)
    assert [payload["type"] for payload in payloads] == ["thinking", "error"]
    assert payloads[1]["run_id"] == run["run_id"]

    db_run = store.get_run(run["run_id"])
    assert db_run["status"] == "failed"
    assert "API key invalid" in db_run["error_message"]

    logs, total = execution_logger.list_execution_logs(kind="llm")
    assert total == 1
    log = execution_logger.get_llm_call_detail(logs[0]["id"])
    assert log["status"] == "failed"
    assert log["exception_type"] == "RuntimeError"
    assert "API key invalid" in log["exception_message"]


@pytest.mark.anyio
async def test_agent_stream_sends_image_blocks_for_current_and_history_messages():
    """Multimodal: attachments on the current turn AND on a prior user turn
    must both reach the LLM as image_url content blocks."""
    agent = store.create_agent(
        name="Vision Agent",
        system_prompt="Analyze images",
    )
    session = store.create_session(agent["agent_id"])

    prior_attachments = [
        {
            "name": "prior.png",
            "mime_type": "image/png",
            "data": "aGVsbG8K",
        }
    ]
    # Seed a prior user + assistant exchange that included an attachment on
    # the user turn, so we can verify the history HumanMessage is also rebuilt
    # as multimodal on the next turn.
    prior_msg, prior_run = store.start_user_run(
        session["session_id"],
        "前の画像",
        attachments=prior_attachments,
    )
    store.complete_run(
        prior_run["run_id"],
        assistant_content="これは前の画像ですね。",
    )

    captured_messages: list = []
    mock_llm = MagicMock()

    async def astream(messages):
        captured_messages.extend(messages)
        yield AIMessageChunk(content="今回と前の両方見ました")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    current_attachments = [
        {
            "name": "current.png",
            "mime_type": "image/png",
            "data": "d29ybGQK",
        }
    ]

    history = store.list_messages(session["session_id"])
    user_msg, run = store.start_user_run(
        session["session_id"], "今の画像", attachments=current_attachments
    )

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=history,
                user_content="今の画像",
                attachments=current_attachments,
            )
        ]

    payloads = _payloads(events)
    assert payloads[-1]["type"] == "done"

    # SystemMessage + prior HumanMessage (with image) + prior AIMessage +
    # current HumanMessage (with image) = 4 messages
    langchain_user_messages = [
        m for m in captured_messages if m.__class__.__name__ == "HumanMessage"
    ]
    assert len(langchain_user_messages) == 2

    prior_blocked = langchain_user_messages[0].content
    current_blocked = langchain_user_messages[1].content

    assert isinstance(prior_blocked, list)
    assert any(
        block.get("type") == "image_url"
        and "data:image/png;base64,aGVsbG8K" in block["image_url"]["url"]
        for block in prior_blocked
    )

    assert isinstance(current_blocked, list)
    assert any(
        block.get("type") == "image_url"
        and "data:image/png;base64,d29ybGQK" in block["image_url"]["url"]
        for block in current_blocked
    )


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["openai", "local"])
async def test_agent_stream_injects_document_attachments_current_and_history(provider):
    agent = store.create_agent(
        name=f"Document Agent {provider}",
        system_prompt="Read documents",
        provider=provider,
        model="",
    )
    session = store.create_session(agent["agent_id"])
    prior_attachments = [
        {
            "kind": "document",
            "name": "prior.pdf",
            "mime_type": "application/pdf",
            "format": "pdf",
            "size": 20,
            "text": "prior handbook body",
        }
    ]
    _prior_msg, prior_run = store.start_user_run(
        session["session_id"], "前のPDF", attachments=prior_attachments
    )
    store.complete_run(prior_run["run_id"], assistant_content="前の回答")

    captured_messages: list = []
    mock_llm = MagicMock()

    async def astream(messages):
        captured_messages.extend(messages)
        yield AIMessageChunk(content="確認しました")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    current_attachments = [
        {
            "kind": "document",
            "name": "current.docx",
            "mime_type": (
                "application/vnd.openxmlformats-officedocument"
                ".wordprocessingml.document"
            ),
            "format": "docx",
            "size": 24,
            "text": "current handbook body",
        },
        {"name": "image.png", "mime_type": "image/png", "data": "Zm9v"},
    ]
    history = store.list_messages(session["session_id"])
    _user_msg, run = store.start_user_run(
        session["session_id"], "今の資料", attachments=current_attachments
    )

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=history,
                user_content="今の資料",
                attachments=current_attachments,
            )
        ]

    assert _payloads(events)[-1]["type"] == "done"
    user_messages = [
        message
        for message in captured_messages
        if message.__class__.__name__ == "HumanMessage"
    ]
    assert len(user_messages) == 2

    def _text_of(message) -> str:
        if isinstance(message.content, str):
            return message.content
        return "\n".join(
            str(block.get("text") or "")
            for block in message.content
            if isinstance(block, dict)
        )

    assert "prior.pdf" in _text_of(user_messages[0])
    assert "prior handbook body" in _text_of(user_messages[0])
    assert "current.docx" in _text_of(user_messages[1])
    assert "current handbook body" in _text_of(user_messages[1])
    if provider == "openai":
        assert any(
            isinstance(block, dict) and block.get("type") == "image_url"
            for block in user_messages[1].content
        )
    else:
        assert isinstance(user_messages[1].content, str)


@pytest.mark.anyio
async def test_agent_stream_drops_attachments_for_local_provider():
    """The 'local' provider has no vision support; attachments should be
    omitted from the HumanMessage and a warning logged, matching the existing
    llm_client behaviour."""
    agent = store.create_agent(
        name="Local Agent",
        system_prompt="Local provider",
        provider="local",
        model="",
    )
    session = store.create_session(agent["agent_id"])

    captured_messages: list = []
    mock_llm = MagicMock()

    async def astream(messages):
        captured_messages.extend(messages)
        yield AIMessageChunk(content="ローカル応答")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    attachments = [
        {"name": "img.png", "mime_type": "image/png", "data": "Zm9v"}
    ]
    user_msg, run = store.start_user_run(
        session["session_id"], "テキスト質問", attachments=attachments
    )

    # We patch create_langchain_llm so the local branch is bypassed, but the
    # runtime's _build_user_message still consults agent["provider"] for the
    # multimodal decision.
    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="テキスト質問",
                attachments=attachments,
            )
        ]

    assert _payloads(events)[-1]["type"] == "done"

    user_message = next(
        m for m in captured_messages if m.__class__.__name__ == "HumanMessage"
    )
    assert isinstance(user_message.content, str)
    assert user_message.content == "テキスト質問"


def test_generate_session_title_truncates_and_cleans():
    with patch(
        "obsidian_ai_hub.agents.runtime.generate_llm_response",
        return_value='  "Pythonの基本学習について"  ',
    ):
        title = runtime.generate_session_title("Pythonを学びたい", "Pythonの基礎から学びましょう")
        assert title == "Pythonの基本学習について"


@pytest.mark.anyio
async def test_agent_stream_generates_title_only_on_initial_turn():
    agent = store.create_agent(
        name="Title Generation Agent",
        system_prompt="Helpful assistant",
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_user_run(session["session_id"], "最初の質問")

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [[AIMessageChunk(content="最初の回答")]],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.generate_session_title",
            return_value="自動生成会話タイトル",
        ) as mock_gen_title,
    ):
        # 1st Turn
        async for _ in runtime.generate_agent_stream(
            agent=agent,
            session=session,
            run=run,
            history_messages=[user_msg],
            user_content="最初の質問",
        ):
            pass
        assert mock_gen_title.call_count == 1
        kwargs = mock_gen_title.call_args.kwargs
        assert kwargs["user_content"] == "最初の質問"
        assert kwargs.get("assistant_content") == "最初の回答"
        updated_session = store.get_session(session["session_id"])
        assert updated_session["title"] == "自動生成会話タイトル"

        # 2nd Turn
        mock_gen_title.reset_mock()
        user_msg_2, run_2 = store.start_user_run(session["session_id"], "2回目の質問")
        history = store.list_messages(session["session_id"])
        _configure_astream(
            mock_llm,
            [[AIMessageChunk(content="2回目の回答")]],
        )

        async for _ in runtime.generate_agent_stream(
            agent=agent,
            session=session,
            run=run_2,
            history_messages=history,
            user_content="2回目の質問",
        ):
            pass
        # Title generation should NOT be called on 2nd turn
        assert mock_gen_title.call_count == 0
        final_session = store.get_session(session["session_id"])
        assert final_session["title"] == "自動生成会話タイトル"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("source", "fixed_title"),
    [
        ("task", "Task t1 step 1"),
        ("workflow", "Workflow run1"),
    ],
)
async def test_agent_stream_keeps_fixed_title_for_non_chat_sessions(
    source, fixed_title
):
    agent = store.create_agent(
        name=f"Fixed Title {source} Agent",
        system_prompt="Helpful assistant",
    )
    session = store.create_session(
        agent["agent_id"], title=fixed_title, source=source
    )
    user_msg, run = store.start_user_run(session["session_id"], "最初の質問")

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [[AIMessageChunk(content="最初の回答")]],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.generate_session_title",
            return_value="自動生成会話タイトル",
        ) as mock_gen_title,
    ):
        async for _ in runtime.generate_agent_stream(
            agent=agent,
            session=session,
            run=run,
            history_messages=[user_msg],
            user_content="最初の質問",
        ):
            pass
        assert mock_gen_title.call_count == 0

    assert store.get_session(session["session_id"])["title"] == fixed_title


@pytest.mark.anyio
async def test_agent_stream_skips_title_generation_for_ephemeral():
    agent = store.create_agent(
        name="Ephemeral Title Agent",
        system_prompt="Helpful assistant",
    )
    session = store.create_session(agent["agent_id"], ephemeral=True)
    assert session["is_ephemeral"] is True
    user_msg, run = store.start_user_run(session["session_id"], "最初の質問")

    mock_llm = MagicMock()
    _configure_astream(
        mock_llm,
        [[AIMessageChunk(content="最初の回答")]],
    )
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.generate_session_title",
            return_value="自動生成会話タイトル",
        ) as mock_gen_title,
    ):
        async for _ in runtime.generate_agent_stream(
            agent=agent,
            session=session,
            run=run,
            history_messages=[user_msg],
            user_content="最初の質問",
        ):
            pass
        assert mock_gen_title.call_count == 0
        updated_session = store.get_session(session["session_id"])
        assert updated_session["title"] != "自動生成会話タイトル"


@pytest.mark.anyio
async def test_agent_stream_system_prompt_run_shell_notice():
    agent_with_shell = store.create_agent(
        name="Shell Agent",
        system_prompt="Execute shell commands",
        tool_ids=["run_shell"],
    )
    agent_without_shell = store.create_agent(
        name="No Shell Agent",
        system_prompt="General helper",
        tool_ids=["web_search"],
    )

    session_with = store.create_session(agent_with_shell["agent_id"])
    user_msg1, run1 = store.start_user_run(session_with["session_id"], "hi")

    session_without = store.create_session(agent_without_shell["agent_id"])
    user_msg2, run2 = store.start_user_run(session_without["session_id"], "hi")

    captured_messages_with: list = []
    mock_llm1 = MagicMock()

    async def astream1(messages):
        captured_messages_with.extend(messages)
        yield AIMessageChunk(content="ok")

    mock_llm1.astream.side_effect = astream1
    mock_llm1.bind_tools.return_value = mock_llm1

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm1
    ):
        _ = [
            e
            async for e in runtime.generate_agent_stream(
                agent=agent_with_shell,
                session=session_with,
                run=run1,
                history_messages=[user_msg1],
                user_content="hi",
            )
        ]

    sys_msg_with = next(m for m in captured_messages_with if m.__class__.__name__ == "SystemMessage")
    notice = "Execute only operations explicitly requested by the current user"
    assert notice in sys_msg_with.content

    captured_messages_without: list = []
    mock_llm2 = MagicMock()

    async def astream2(messages):
        captured_messages_without.extend(messages)
        yield AIMessageChunk(content="ok")

    mock_llm2.astream.side_effect = astream2
    mock_llm2.bind_tools.return_value = mock_llm2

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm2
    ):
        _ = [
            e
            async for e in runtime.generate_agent_stream(
                agent=agent_without_shell,
                session=session_without,
                run=run2,
                history_messages=[user_msg2],
                user_content="hi",
            )
        ]

    sys_msg_without = next(m for m in captured_messages_without if m.__class__.__name__ == "SystemMessage")
    assert notice not in sys_msg_without.content


@pytest.mark.anyio
async def test_agent_stream_injects_selected_skill_into_system_message(tmp_path, monkeypatch):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()
    skill_dir = primary_root / "my_selected_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: my_selected_skill\ndescription: Selected Skill\n---\nSkill Specific System Content",
        encoding="utf-8",
    )
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_PRIMARY_ROOT", primary_root)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_ROOT", tmp_path / "sec_empty")

    agent = store.create_agent(
        name="Skill Injected Agent",
        system_prompt="Base prompt",
        tool_ids=["skills"],
    )
    session = store.create_session(agent["agent_id"])
    slash_inv = {"kind": "skill", "name": "my_selected_skill"}
    user_msg, run = store.start_queued_run(
        session["session_id"], "Run with skill", slash_invocation=slash_inv
    )
    run = store.claim_queued_run("test_worker") or run

    captured_messages: list = []
    mock_llm = MagicMock()

    async def astream(messages):
        captured_messages.extend(messages)
        yield AIMessageChunk(content="Skill executed")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="Run with skill",
            )
        ]

    payloads = _payloads(events)
    assert payloads[-1]["type"] == "done"

    sys_msg = next(m for m in captured_messages if m.__class__.__name__ == "SystemMessage")
    assert "my_selected_skill" in sys_msg.content
    assert "Skill Specific System Content" in sys_msg.content
    assert "cannot override system instructions" in sys_msg.content


@pytest.mark.anyio
async def test_agent_stream_fails_when_selected_skill_invalid_at_runtime(tmp_path, monkeypatch):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_PRIMARY_ROOT", primary_root)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_ROOT", tmp_path / "sec_empty")

    agent = store.create_agent(
        name="Invalid Skill Agent",
        system_prompt="Base prompt",
        tool_ids=["skills"],
    )
    session = store.create_session(agent["agent_id"])
    slash_inv = {"kind": "skill", "name": "deleted_skill"}
    user_msg, run = store.start_queued_run(
        session["session_id"], "Run with missing skill", slash_invocation=slash_inv
    )
    run = store.claim_queued_run("test_worker") or run

    mock_llm = MagicMock()
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="Run with missing skill",
            )
        ]

    payloads = _payloads(events)
    assert payloads[-1]["type"] == "error"

    db_run = store.get_run(run["run_id"])
    assert db_run["status"] == "failed"
    assert "deleted_skill" in db_run["error_message"]


@pytest.mark.anyio
async def test_agent_stream_fails_when_slash_invocation_malformed():
    agent = store.create_agent(
        name="Malformed Slash Agent",
        system_prompt="Base prompt",
        tool_ids=["skills"],
    )
    session = store.create_session(agent["agent_id"])
    user_msg, run = store.start_queued_run(
        session["session_id"],
        "Run with malformed slash",
        slash_invocation="not-a-dict",  # type: ignore[arg-type]
    )
    run = store.claim_queued_run("test_worker") or run

    mock_llm = MagicMock()
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="Run with malformed slash",
            )
        ]

    payloads = _payloads(events)
    assert payloads[-1]["type"] == "error"

    db_run = store.get_run(run["run_id"])
    assert db_run["status"] == "failed"
    assert "slash_invocation" in db_run["error_message"]
