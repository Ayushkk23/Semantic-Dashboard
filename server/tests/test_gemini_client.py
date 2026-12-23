"""What the Gemini client sends and parses, checked against a stub (no network, no key)."""

from types import SimpleNamespace

import pytest
from google.genai import errors, types

from app.agent.tools import TOOLS
from app.container import build_llm
from app.core.config import Settings
from app.core.errors import LLMError
from app.llm.gemini_client import GeminiLLM


class Recorder:
    def __init__(self, responses: list[object]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        resp = self.responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp


def _make(responses):
    llm = GeminiLLM(model="gemini-4-hydrogen", api_key="test")
    rec = Recorder(responses)
    llm._client = SimpleNamespace(models=rec)
    return llm, rec


def _response(parts, finish_reason=types.FinishReason.STOP):
    usage = SimpleNamespace(
        prompt_token_count=12,
        cached_content_token_count=4,
        candidates_token_count=6,
    )
    candidate = SimpleNamespace(
        content=types.Content(role="model", parts=parts),
        finish_reason=finish_reason,
    )
    return SimpleNamespace(
        candidates=[candidate],
        usage_metadata=usage,
        model_version="gemini-4-hydrogen",
    )


def test_request_shape_and_all_tool_schemas():
    llm, rec = _make([_response([types.Part.from_text(text="hi")])])
    turn = llm.create(system="sys", tools=TOOLS, messages=[{"role": "user", "content": "x"}])

    assert len(rec.calls) == 1
    call = rec.calls[0]
    assert call["model"] == "gemini-4-hydrogen"
    assert call["config"].system_instruction == "sys"
    decls = call["config"].tools[0].function_declarations
    assert [d.name for d in decls] == [t["name"] for t in TOOLS]
    assert "additionalProperties" not in str(decls[0].parameters_json_schema)
    assert turn.stop_reason == "end_turn"
    assert turn.content[0].text == "hi"


def test_multiturn_preserves_thought_signature_and_maps_tool_results():
    sig = b"opaque-thought-signature"
    thought_part = types.Part(text="thinking...", thought=True)
    call_part = types.Part(
        function_call=types.FunctionCall(
            id="fc_1", name="describe_metric", args={"name": "profit_margin"}
        ),
        thought_signature=sig,
    )
    llm, rec = _make(
        [
            _response([thought_part, call_part]),
            _response([types.Part.from_text(text="Closest defined metrics: net_revenue.")]),
        ]
    )

    messages: list[dict] = [{"role": "user", "content": "add profit margin"}]
    turn1 = llm.create(system="sys", tools=TOOLS, messages=messages)
    assert turn1.stop_reason == "tool_use"
    tool_blocks = [b for b in turn1.content if b.type == "tool_use"]
    assert len(tool_blocks) == 1 and tool_blocks[0].name == "describe_metric"

    messages.append({"role": "assistant", "content": turn1.content})
    messages.append(
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_blocks[0].id,
                    "content": "'profit_margin' is not a metric.",
                    "is_error": True,
                }
            ],
        }
    )

    turn2 = llm.create(system="sys", tools=TOOLS, messages=messages)
    assert turn2.stop_reason == "end_turn"
    assert "net_revenue" in turn2.content[0].text

    sent = rec.calls[1]["contents"]
    assert [c.role for c in sent] == ["user", "model", "user"]
    assert sent[1].parts[0].thought is True
    assert sent[1].parts[1].thought_signature == sig
    fr = sent[2].parts[0].function_response
    assert fr.name == "describe_metric" and fr.id == "fc_1"
    assert fr.response == {"error": "'profit_margin' is not a metric."}


def test_safety_finish_reason_maps_to_refusal():
    llm, _ = _make([_response([], finish_reason=types.FinishReason.SAFETY)])
    turn = llm.create(system="sys", tools=TOOLS, messages=[{"role": "user", "content": "x"}])
    assert turn.stop_reason == "refusal"


def test_api_errors_wrap_as_llm_error():
    err = errors.APIError(
        401, {"error": {"message": "API key not valid", "status": "UNAUTHENTICATED"}}
    )
    llm, _ = _make([err])
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        llm.create(system="sys", tools=TOOLS, messages=[{"role": "user", "content": "x"}])


def test_build_llm_selects_gemini():
    llm = build_llm(
        Settings(llm="gemini", gemini_api_key="test-key", gemini_model="gemini-4-hydrogen")
    )
    assert isinstance(llm, GeminiLLM) and llm.model == "gemini-4-hydrogen"
