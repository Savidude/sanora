"""The Gemini API key and clients the narration worker uses."""

from __future__ import annotations

import json
import os
from functools import cache

import boto3
from google import genai
from google.genai import types

from exceptions import GeminiConfigurationError


def _read_api_key_secret(secret_id: str) -> str:
    """Read the Gemini API key, stored as plaintext or as a JSON object."""
    client = boto3.client("secretsmanager", region_name="eu-central-1")
    secret_string = client.get_secret_value(SecretId=secret_id).get("SecretString")
    if not secret_string:
        raise GeminiConfigurationError("The Gemini API key secret has no value")

    try:
        secret_value = json.loads(secret_string)
    except json.JSONDecodeError:
        return secret_string
    if not isinstance(secret_value, dict):
        raise GeminiConfigurationError(
            "The Gemini API key secret must be plaintext or a JSON object"
        )

    api_key = secret_value.get("GEMINI_API_KEY") or secret_value.get("api_key")
    if not api_key:
        raise GeminiConfigurationError(
            "The Gemini API key secret must contain GEMINI_API_KEY or api_key"
        )
    return api_key


@cache
def api_key() -> str:
    """Return the Gemini API key, read once per warm Lambda container.

    Local development can set GEMINI_API_KEY directly; in AWS the key is read
    from the Secrets Manager secret named by GEMINI_API_KEY_SECRET_NAME.
    Failures are not cached, so a transient error does not stick.
    """
    key = os.getenv("GEMINI_API_KEY")
    if key:
        return key

    secret_id = os.getenv("GEMINI_API_KEY_SECRET_NAME")
    if not secret_id:
        raise GeminiConfigurationError("The Gemini API key is not configured")
    try:
        return _read_api_key_secret(secret_id)
    except GeminiConfigurationError:
        raise
    except Exception as error:
        raise GeminiConfigurationError("Failed to read the Gemini API key") from error


@cache
def text_client() -> genai.Client:
    """A client for the performance script."""
    return genai.Client(
        api_key=api_key(), http_options=types.HttpOptions(timeout=30_000)
    )
