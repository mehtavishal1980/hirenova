"""
Anthropic LLM client wrapper for HireNova agents.

Provides a thin abstraction over the Anthropic SDK with:
  - Named model aliases: "haiku" and "sonnet"
  - Consistent message format
  - Usage tracking returned on every call
  - Secrets Manager integration (API key cached per Lambda container)

Usage:
    client = LLMClient.from_secrets()

    # Cheap classification (Haiku)
    result = client.complete(
        messages=[{"role": "user", "content": "Classify this email..."}],
        system="You are an email classifier.",
        model="haiku",
        max_tokens=256,
    )
    print(result["text"])        # the response text
    print(result["input_tokens"], result["output_tokens"])

    # Rich generation (Sonnet)
    result = client.complete(
        messages=[{"role": "user", "content": "Draft a follow-up email..."}],
        system="You are a professional business writer.",
        model="sonnet",
        max_tokens=1024,
    )
"""
import json
import logging
import os
from typing import Optional

import boto3
import anthropic

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────
# Model IDs
# ──────────────────────────────────────────
MODEL_HAIKU = "claude-haiku-4-5-20251001"   # Fast, cheap — classification & extraction
MODEL_SONNET = "claude-sonnet-4-6"          # Smart, capable — generation & research

_MODEL_MAP = {
    "haiku": MODEL_HAIKU,
    "sonnet": MODEL_SONNET,
}

# Secrets cache — lives for the lifetime of the Lambda container
_secrets_cache: dict = {}


def _load_secrets() -> dict:
    """Load API keys from Secrets Manager (cached after first call)."""
    if _secrets_cache:
        return _secrets_cache

    secrets_arn = os.environ.get("SECRETS_ARN")
    if not secrets_arn:
        # Local/test fallback: read directly from env
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if api_key:
            _secrets_cache["ANTHROPIC_API_KEY"] = api_key
            return _secrets_cache
        raise EnvironmentError(
            "Neither SECRETS_ARN nor ANTHROPIC_API_KEY env var is set."
        )

    client = boto3.client("secretsmanager")
    resp = client.get_secret_value(SecretId=secrets_arn)
    _secrets_cache.update(json.loads(resp["SecretString"]))
    return _secrets_cache


class LLMClient:
    """
    Thin wrapper around the Anthropic Messages API.

    Prefer using LLMClient.from_secrets() to construct an instance —
    it handles API key loading automatically.
    """

    def __init__(self, api_key: str):
        self._client = anthropic.Anthropic(api_key=api_key)

    @classmethod
    def from_secrets(cls) -> "LLMClient":
        """Construct an LLMClient using the API key from Secrets Manager."""
        secrets = _load_secrets()
        api_key = secrets.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY not found in secrets.")
        return cls(api_key=api_key)

    def complete(
        self,
        messages: list[dict],
        system: str = "",
        model: str = "sonnet",
        max_tokens: int = 1024,
        tools: Optional[list[dict]] = None,
        temperature: Optional[float] = None,
    ) -> dict:
        """
        Send a messages request to the Anthropic API.

        Args:
            messages:   List of {"role": "user"|"assistant", "content": str|list}
            system:     System prompt string
            model:      "haiku" or "sonnet" (aliases) — or a raw model ID
            max_tokens: Maximum tokens in the response
            tools:      Optional tool definitions for tool-use flows
            temperature: Optional temperature override (0.0–1.0)

        Returns:
            {
                "text":          str   — the assistant's text response
                "stop_reason":   str   — "end_turn" | "tool_use" | "max_tokens"
                "input_tokens":  int
                "output_tokens": int
                "content":       list  — raw content blocks (for tool-use parsing)
            }
        """
        model_id = _MODEL_MAP.get(model, model)

        kwargs: dict = {
            "model": model_id,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = tools
        if temperature is not None:
            kwargs["temperature"] = temperature

        logger.info("[LLM] %s | max_tokens=%d | messages=%d",
                    model_id, max_tokens, len(messages))

        response = self._client.messages.create(**kwargs)

        # Extract text from content blocks
        text_parts = [
            block.text
            for block in response.content
            if block.type == "text"
        ]
        text = "\n".join(text_parts)

        result = {
            "text": text,
            "stop_reason": response.stop_reason,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "content": response.content,  # raw blocks, needed for tool-use agents
        }

        logger.info("[LLM] stop=%s in=%d out=%d",
                    result["stop_reason"],
                    result["input_tokens"],
                    result["output_tokens"])

        return result
