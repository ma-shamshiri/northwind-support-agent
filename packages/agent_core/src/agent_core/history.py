"""What the model sees of the conversation: a bounded window over the checkpoint.

The checkpoint keeps every message of the thread, including tool calls and results
(the agent's working state). The model gets:

- the current turn in full;
- the previous `full_turns` turns in full;
- older turns reduced to the customer's message and the agent's final reply, with
  tool traffic dropped;
- then, while the estimate exceeds `budget_tokens`, the oldest turns are dropped.

A turn starts at a customer message. Cuts fall only on turn boundaries, so the model
never receives a tool result without the call that produced it. No model writes a
summary: compaction is deterministic, costs nothing and cannot drift. If evaluations
(M8) show lost context, a written summary of dropped turns is the next step.
"""

from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from agent_core.tools import RESPOND

# A rough size estimate for the budget: about four characters per token in English.
_CHARS_PER_TOKEN = 4


def estimate_tokens(messages: Sequence[BaseMessage]) -> int:
    chars = 0
    for message in messages:
        chars += len(message.text)
        if isinstance(message, AIMessage):
            chars += sum(len(str(call["args"])) for call in message.tool_calls)
    return chars // _CHARS_PER_TOKEN + 1


def split_turns(messages: Sequence[BaseMessage]) -> list[list[BaseMessage]]:
    """Groups messages into turns, each starting at a customer message."""
    turns: list[list[BaseMessage]] = []
    for message in messages:
        if isinstance(message, HumanMessage) or not turns:
            turns.append([message])
        else:
            turns[-1].append(message)
    return turns


def final_reply(turn: Sequence[BaseMessage]) -> str | None:
    """The text the customer was shown at the end of a turn, if any."""
    for message in reversed(turn):
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                if call["name"] == RESPOND and isinstance(call["args"].get("reply"), str):
                    return str(call["args"]["reply"])
            if not message.tool_calls and message.text:
                return message.text
    return None


def _compact(turn: Sequence[BaseMessage]) -> list[BaseMessage]:
    kept: list[BaseMessage] = [message for message in turn[:1] if isinstance(message, HumanMessage)]
    reply = final_reply(turn)
    if reply is not None:
        kept.append(AIMessage(content=reply))
    return kept


def window(
    messages: Sequence[BaseMessage], turn_start: int, *, full_turns: int, budget_tokens: int
) -> list[BaseMessage]:
    """The conversation to send to the model, before the system prompt."""
    current = list(messages[turn_start:])
    earlier = split_turns(messages[:turn_start])
    recent = earlier[len(earlier) - full_turns :] if full_turns else []
    older = earlier[: len(earlier) - len(recent)]
    turns = [_compact(turn) for turn in older] + [list(turn) for turn in recent]
    while turns and estimate_tokens([m for turn in turns for m in turn] + current) > budget_tokens:
        turns.pop(0)
    selected = [m for turn in turns for m in turn] + current
    _check_pairs(selected)
    return selected


def _check_pairs(messages: Sequence[BaseMessage]) -> None:
    """Every tool result follows the call that produced it (providers reject orphans)."""
    open_calls: set[str] = set()
    for message in messages:
        if isinstance(message, AIMessage):
            # Unparseable calls count too: they are sent back to the provider as calls.
            open_calls |= {call["id"] for call in message.tool_calls if call["id"]}
            open_calls |= {call["id"] for call in message.invalid_tool_calls if call["id"]}
        elif isinstance(message, ToolMessage) and message.tool_call_id not in open_calls:
            raise ValueError(f"tool result without its call: {message.tool_call_id}")
