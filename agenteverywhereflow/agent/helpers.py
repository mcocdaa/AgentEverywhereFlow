"""Shared Vision-LLM, image encoding, visual history pruning, and response parsing helpers."""

from __future__ import annotations

import base64
import io
import json
import re
from typing import Any

from PIL import Image

from agenteverywhereflow.config import AppConfig, ConfigurationError


def create_openai_client(app_config: AppConfig) -> Any:
    """Create an OpenAI-compatible client after verifying that an API key is configured."""
    if not app_config.api_key:
        raise ConfigurationError(
            "No LLM API key configured. Run `aef init` to set up a provider, "
            "set AEF_API_KEY (or OPENAI_API_KEY / DEEPSEEK_API_KEY / OPENROUTER_API_KEY), "
            "or pass `api_key=...` explicitly."
        )

    from openai import OpenAI

    return OpenAI(
        api_key=app_config.api_key,
        base_url=app_config.base_url,
    )


def encode_image_base64(img: Image.Image, *, quality: int = 85) -> str:
    """Encode a PIL Image into a base64 JPEG string."""
    buffer = io.BytesIO()
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.save(buffer, format="JPEG", quality=quality)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def prune_visual_history(
    messages: list[dict[str, Any]],
    *,
    keep_n: int,
) -> list[dict[str, Any]]:
    """Retain only the most recent ``keep_n`` screenshots across conversation turns."""
    img_indices: list[int] = []

    for i, msg in enumerate(messages):
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    img_indices.append(i)
                    break

    if len(img_indices) > keep_n:
        prune_indices = set(img_indices[:-keep_n]) if keep_n > 0 else set(img_indices)
        for idx in prune_indices:
            new_content = []
            for part in messages[idx]["content"]:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    new_content.append(
                        {
                            "type": "text",
                            "text": "[Historical screenshot omitted to conserve context tokens]",
                        }
                    )
                else:
                    new_content.append(part)
            messages[idx]["content"] = new_content

    return messages


def extract_codeact_blocks(text: str) -> str:
    """Extract and combine all Python code blocks from an assistant response."""
    py_matches = re.findall(
        r"```(?:python|py)\b[ \t]*(?:\n)?(.*?)(?:```|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    blocks = [m.strip() for m in py_matches if m.strip()]
    if blocks:
        return "\n\n".join(blocks)

    all_fences = list(
        re.finditer(
            r"```([a-zA-Z0-9_-]*)[ \t]*(?:\n)?(.*?)(?:```|$)",
            text,
            re.DOTALL,
        )
    )
    if not all_fences:
        return ""

    ignored_langs = {"json", "yaml", "yml", "xml", "html", "markdown", "md", "txt", "sh", "bash"}
    valid_blocks: list[str] = []
    for match in all_fences:
        lang = match.group(1).lower().strip()
        code = match.group(2).strip()
        if lang in ignored_langs:
            continue
        if code:
            valid_blocks.append(code)

    return "\n\n".join(valid_blocks)


def extract_json_block(text: str) -> dict[str, Any] | None:
    """Extract and parse the first fenced JSON object from an assistant response."""
    json_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if not json_match:
        return None
    try:
        parsed = json.loads(json_match.group(1).strip())
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


class ThinkStreamRouter:
    """Incremental parser splitting streamed content tokens into reasoning vs talk deltas."""

    def __init__(self) -> None:
        self._in_think = False
        self._pending = ""

    def feed(self, text: str) -> list[tuple[str, str]]:
        """Consume a streamed chunk and return ``[(delta_type, piece), ...]``."""
        if not text:
            return []
        buf = self._pending + text
        self._pending = ""
        out: list[tuple[str, str]] = []

        while buf:
            tag = "</think>" if self._in_think else "<think>"
            idx = buf.find(tag)
            if idx != -1:
                if idx > 0:
                    out.append(("reasoning_delta" if self._in_think else "talk_delta", buf[:idx]))
                self._in_think = not self._in_think
                buf = buf[idx + len(tag) :]
                continue

            hold = 0
            max_check = min(len(tag) - 1, len(buf))
            for k in range(max_check, 0, -1):
                if tag.startswith(buf[-k:]):
                    hold = k
                    break
            if hold:
                emit_part = buf[:-hold]
                self._pending = buf[-hold:]
            else:
                emit_part = buf
            if emit_part:
                out.append(("reasoning_delta" if self._in_think else "talk_delta", emit_part))
            break

        return out

    def flush(self) -> list[tuple[str, str]]:
        """Flush any trailing buffered characters at end of stream."""
        if not self._pending:
            return []
        rem = self._pending
        self._pending = ""
        return [("reasoning_delta" if self._in_think else "talk_delta", rem)]


def extract_think_and_talk(
    assistant_text: str,
    raw_thinking: str = "",
) -> tuple[str, str]:
    """Separate internal reasoning (Think) and user-facing dialogue (Talk)."""
    thinking_text = str(raw_thinking).strip() if raw_thinking else ""
    clean_text = assistant_text

    if "<think>" in clean_text:
        if "</think>" in clean_text:
            think_matches = re.findall(r"<think>(.*?)</think>", clean_text, re.DOTALL)
            if think_matches and not thinking_text:
                thinking_text = "\n\n".join(m.strip() for m in think_matches if m.strip())
            clean_text = re.sub(r"<think>.*?</think>", "", clean_text, flags=re.DOTALL).strip()
        else:
            parts = clean_text.split("<think>", 1)
            if not thinking_text:
                thinking_text = parts[1].strip()
            clean_text = parts[0].strip()

    code_pattern = r"```[a-zA-Z0-9_-]*\s*.*?\s*```"
    parts = re.split(code_pattern, clean_text, flags=re.DOTALL)
    talk_raw = "\n".join(p.strip() for p in parts if p.strip()).strip()

    if "TASK_COMPLETED" in talk_raw:
        talk_raw = talk_raw.split("TASK_COMPLETED")[0].strip()

    return thinking_text, talk_raw


def clean_conversational_text(text: str) -> str:
    """Unwrap robotic meta-reporting phrasing into direct natural speech."""
    s = text.strip()
    match = re.search(
        r"(?:向你提问|向您提问|向用户提问|在此对话中提问)[—\-:：\s]*[「\"“](.*?)[」\"”]",
        s,
        re.DOTALL,
    )
    if match:
        return match.group(1).strip()
    return s


def is_conversational_turn(executed_action: bool, text: str) -> bool:
    """Determine if a step conclusion is conversational dialogue rather than GUI completion."""
    if not executed_action:
        return True
    s = text.strip()
    if s.endswith(("?", "？")):
        return True
    return any(k in s for k in ("请问", "向你提问", "想问你", "请确认", "请告诉我"))
