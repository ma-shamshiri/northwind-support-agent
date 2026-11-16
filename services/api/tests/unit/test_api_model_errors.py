"""The errors the OpenAI integration actually raises are classified as the router expects."""

import httpx2
import openai
from langchain_openai.chat_models.base import OpenAIConnectionError, OpenAITimeoutError

from agent_core.router import is_transient

REQUEST = httpx2.Request("POST", "https://api.openai.com/v1/responses")


def test_connection_errors_and_timeouts_are_retried() -> None:
    # langchain-openai 1.7 re-raises the SDK's errors as these subclasses; a dropped
    # connection in a milestone E evaluation run ended a turn without a retry.
    assert is_transient(OpenAIConnectionError(message="Connection error.", request=REQUEST))
    assert is_transient(OpenAITimeoutError(REQUEST))
    assert is_transient(openai.APIConnectionError(request=REQUEST))


def test_a_rejected_request_is_not_retried() -> None:
    response = httpx2.Response(400, request=REQUEST)
    assert not is_transient(openai.BadRequestError("bad", response=response, body=None))
