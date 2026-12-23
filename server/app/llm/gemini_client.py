"""Gemini, behind :class:`app.llm.base.LLM`: one ``generate_content`` call per agent turn.

Uses the unified ``google-genai`` SDK with ``GEMINI_API_KEY``. Preserves each model
part (including ``thought`` parts and ``thought_signature`` bytes) on ``Block.raw`` so
multi-turn tool use passes Gemini's signature validation without changing the harness.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import httpx2
from google import genai
from google.genai import errors, types

from app.core.errors import LLMError
from app.llm.base import Block, Turn

logger = logging.getLogger(__name__)

REFUSAL_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.RECITATION,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.SPII,
    types.FinishReason.IMAGE_SAFETY,
    types.FinishReason.IMAGE_PROHIBITED_CONTENT,
    types.FinishReason.MODEL_ARMOR,
}


def _clean_schema(node: Any) -> Any:
    """Strip JSON Schema keywords that Gemini's FunctionDeclaration rejects."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if k != "additionalProperties"}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


def _to_gemini_tools(tools: list[dict]) -> list[types.Tool]:
    declarations = [
        types.FunctionDeclaration(
            name=t["name"],
            description=t.get("description", ""),
            parameters_json_schema=_clean_schema(t["input_schema"]),
        )
        for t in tools
    ]
    return [types.Tool(function_declarations=declarations)]


def _parse_tool_output(raw: Any, is_error: bool) -> dict[str, Any]:
    if is_error:
        return {"error": str(raw)}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {"result": raw}
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    return {"result": raw}


def _to_gemini_contents(messages: list[dict]) -> list[types.Content]:
    contents: list[types.Content] = []
    # Map tool_use_id -> (function_name, original_gemini_call_id) across turns.
    call_meta: dict[str, tuple[str, str | None]] = {}

    for msg in messages:
        role = msg["role"]
        content = msg["content"]

        if role == "assistant":
            parts: list[types.Part] = []
            for block in content:
                if isinstance(block, Block):
                    if block.type == "tool_use":
                        fc_id = (
                            block.raw.function_call.id
                            if isinstance(block.raw, types.Part) and block.raw.function_call
                            else None
                        )
                        call_meta[block.id] = (block.name, fc_id)
                    if isinstance(block.raw, types.Part):
                        parts.append(block.raw)
                    elif block.type == "tool_use":
                        parts.append(
                            types.Part.from_function_call(name=block.name, args=block.input)
                        )
                    elif block.type == "text" and block.text:
                        parts.append(types.Part.from_text(text=block.text))
            if parts:
                contents.append(types.Content(role="model", parts=parts))
            continue

        if isinstance(content, str):
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=content)]))
            continue

        parts = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_result":
                call_id = item.get("tool_use_id", "")
                name, fc_id = call_meta.get(call_id, ("unknown_tool", None))
                payload = _parse_tool_output(item.get("content", ""), bool(item.get("is_error")))
                kwargs: dict[str, Any] = {"name": name, "response": payload}
                if fc_id:
                    kwargs["id"] = fc_id
                parts.append(types.Part.from_function_response(**kwargs))
            elif item.get("type") == "text" and item.get("text"):
                parts.append(types.Part.from_text(text=item["text"]))
        if parts:
            contents.append(types.Content(role="user", parts=parts))

    return contents


class GeminiLLM:
    name = "gemini"

    def __init__(self, *, model: str, api_key: str | None = None) -> None:
        try:
            http_options = types.HttpOptions(
                timeout=60_000,
                retry_options=types.HttpRetryOptions(attempts=2, initial_delay=1.0, max_delay=3.0),
            )
            self._client = genai.Client(api_key=api_key or None, http_options=http_options)
        except ValueError as exc:
            raise LLMError(
                "No Gemini API key configured. Set GEMINI_API_KEY in server/.env, "
                "or set LLM=fake for the offline demo."
            ) from exc
        self.model = model
        self._ids = 0

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Turn:
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=_to_gemini_tools(tools),
        )
        contents = _to_gemini_contents(messages)

        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
        except errors.APIError as exc:
            if exc.code in (401, 403):
                raise LLMError(
                    "Gemini rejected the API key. Check GEMINI_API_KEY in server/.env, "
                    "or set LLM=fake for the offline demo."
                ) from exc
            if exc.code == 429:
                raise LLMError("Rate limited by Gemini; try again in a minute.") from exc
            raise LLMError(
                f"Gemini API error {exc.code}: {exc.message or exc.status or exc}"
            ) from exc
        except (httpx.HTTPError, httpx2.HTTPError, ConnectionError, TimeoutError) as exc:
            raise LLMError("Could not reach the Gemini API; check your network.") from exc

        candidates = response.candidates or []
        if not candidates:
            return Turn(content=[], stop_reason="refusal", model=self.model)

        candidate = candidates[0]
        if candidate.finish_reason in REFUSAL_REASONS:
            return Turn(content=[], stop_reason="refusal", model=self.model)

        blocks: list[Block] = []
        raw_parts = (candidate.content.parts if candidate.content else None) or []
        for part in raw_parts:
            if part.thought:
                blocks.append(Block(type="thought", text=part.text or "", raw=part))
            elif part.function_call:
                fc = part.function_call
                self._ids += 1
                call_id = fc.id or f"toolu_gemini_{self._ids:04d}"
                blocks.append(
                    Block(
                        type="tool_use",
                        id=call_id,
                        name=fc.name or "",
                        input=dict(fc.args or {}),
                        raw=part,
                    )
                )
            elif part.text:
                blocks.append(Block(type="text", text=part.text, raw=part))

        usage = response.usage_metadata
        usage_dict: dict[str, int] = {}
        if usage is not None:
            in_tok = usage.prompt_token_count or 0
            cached_tok = usage.cached_content_token_count or 0
            out_tok = usage.candidates_token_count or 0
            usage_dict = {"input": in_tok, "output": out_tok}
            logger.info(
                "%s: %s in (%s cached) / %s out tokens, finish=%s",
                self.model,
                in_tok,
                cached_tok,
                out_tok,
                candidate.finish_reason,
            )

        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
        return Turn(
            content=blocks,
            stop_reason=stop_reason,
            model=getattr(response, "model_version", None) or self.model,
            usage=usage_dict,
        )
