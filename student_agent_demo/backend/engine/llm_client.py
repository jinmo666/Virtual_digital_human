"""Async OpenAI-compatible LLM client for Slow Brain, Fast Brain, and Optional Multimodal Vision (VLM)."""

from __future__ import annotations

import json
import re
from typing import Any
import httpx

from backend.config import Settings


class LLMClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def has_live_key(self) -> bool:
        return bool(self.settings.llm_api_key and not self.settings.llm_api_key.startswith("your_"))

    @property
    def has_vision_key(self) -> bool:
        return bool(
            self.settings.vision_ready
            and self.settings.vision_api_key
            and self.settings.vision_model
            and self.settings.vision_base_url
        )

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role_target: str = "cognitive",  # "cognitive" | "speaker" | "vision"
        temperature: float = 0.4,
        max_tokens: int = 350,
        json_mode: bool = False,
        timeout_sec: float = 35.0,
    ) -> str:
        if role_target == "vision":
            base_url = self.settings.vision_base_url
            model = self.settings.vision_model
            api_key = self.settings.vision_api_key
        elif role_target == "speaker":
            base_url = self.settings.speaker_base_url
            model = self.settings.speaker_model
            api_key = self.settings.speaker_api_key
        else:
            base_url = self.settings.llm_base_url
            model = self.settings.llm_model
            api_key = self.settings.llm_api_key

        if not api_key or api_key.startswith("your_"):
            raise RuntimeError(f"{role_target.upper()} LLM API Key 未配置")

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            if resp.status_code >= 400:
                body = resp.text[:400].replace(api_key, "[REDACTED]")
                raise RuntimeError(f"LLM HTTP {resp.status_code}: {body}")
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        return str(content).strip()

    @staticmethod
    def extract_json(raw: str) -> dict[str, Any]:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("无法从模型输出解析合法 JSON")
