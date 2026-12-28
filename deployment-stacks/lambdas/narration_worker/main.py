"""Lambda handler that reads one message aloud.

The messaging Lambda invokes it asynchronously after each new scene,
and for a learner's reply when they listen to the finished story, with a
`sanora_contracts.NarrationRequest`. The audio goes to the narration audio
bucket, and the message's narration status is marked `ready` or `failed`.
"""

import os
from functools import cache
from typing import Any

import boto3
from botocore.config import Config
from sanora_contracts import NarrationRequest

from config.logger import configure_logger
from service import gemini
from service.gemini_synthesizer import GeminiSynthesizer, tts_client
from service.narrator import Narrator
from service.store import NarrationStore

logger = configure_logger(__name__)
REGION = "eu-central-1"


@cache
def narrator() -> Narrator:
    """Built once per container so warm invocations reuse the clients."""
    table = boto3.resource("dynamodb", region_name=REGION).Table(
        os.environ["NARRATION_TABLE_NAME"]
    )
    s3 = boto3.client("s3", region_name=REGION, config=Config(signature_version="s3v4"))
    store = NarrationStore(table, s3, os.environ["NARRATION_AUDIO_BUCKET_NAME"])
    return Narrator(
        store=store,
        text_client=gemini.text_client,
        synthesizer=lambda: _synthesizer(),
    )


@cache
def _synthesizer() -> GeminiSynthesizer:
    return GeminiSynthesizer(tts_client(gemini.api_key()))


def handler(event: dict[str, Any], _context: Any) -> dict[str, str]:
    """Make and store the audio of the message in `event`."""
    request = NarrationRequest.model_validate(event)
    narrator().narrate(request)
    return {"status": "ready", "message_id": request.message_id}
