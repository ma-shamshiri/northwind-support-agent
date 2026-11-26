# ADR 0009: The voice channel

- Status: Accepted
- Date: 2026-11-16
- Decisions: 7 (voice pipeline), 20 (LiveKit server), 21 (speech providers), 44 (voice
  confirmation), 45 (voice latency budget) in [implementation-plan.md](../implementation-plan.md).
  Builds on [ADR 0001](0001-session-tokens-and-cross-origin-auth.md) (session tokens),
  [ADR 0005](0005-streaming-and-turn-leases.md) (streamed replies, leases) and
  [ADR 0006](0006-action-requests-confirmation-and-approval.md) (confirmations).
- Evidence: `results/latency/README.md` (the agent's share of the budget); tests and the
  voice latency measurement named in milestone E's record.

## Context

Customers can talk to the agent as well as type. The agent, its tools and its rules
already exist and are evaluated: identity from the server-side session, the policy gate,
action requests confirmed in a later customer turn, operator approvals, the audit log.
Voice must not get a second, weaker copy of any of them.

Speech is different from text in two ways that matter for safety:

- **The customer cannot reread what they heard.** A read-back they talked over was not
  heard.
- **Speech recognition turns hesitation into words.** "Uh, maybe" arrives as text that a
  model might read as consent.

Latency matters more than in chat: silence on a call reads as a fault. Milestone E's
Part 1 measured the agent's time to first reply text at 4.21 s p50 and 7.55 s p95. It
also measured how the provider's latency varies by day; the one change tried, prefetch,
was not adopted.

## Options considered

- **Pipeline:**
  - Cascaded: speech-to-text, then the existing agent, then text-to-speech.
  - A speech-to-speech model (a realtime voice model that hears and speaks directly).
- **Transport:**
  - LiveKit (WebRTC rooms, open-source agent framework), self-hosted or LiveKit Cloud.
  - A hand-written WebSocket audio stream.
- **Speech providers:** the existing OpenAI account, or a dedicated speech vendor.
- **How the worker acts for the customer:**
  - forward the customer's session token;
  - a worker service token that the API trusts with a thread ID;
  - a scoped voice grant.
- **What counts as a spoken "yes":** the model's judgement as in text, or a code
  allowlist.

## Decision

**Cascaded, on LiveKit Agents, self-hosted.**

- The voice worker (`services/voice`) runs a LiveKit `AgentSession`: VAD
  (voice-activity detection: Silero), speech-to-text and text-to-speech.
- Its `llm_node` does not call a model. It posts the final transcript to the API as a
  customer message and streams the API's `reply.delta` events back as text.
- So every turn goes through the same route, rate limits, budgets, kill switch, graph
  and policy as a typed one.
- A speech-to-speech model was rejected: it would answer without the agent core, the
  policy gate and the structured replies, so every protection would need rebuilding
  around a different model.
- The LiveKit server runs in Docker Compose (profile `voice`, loopback ports), with
  keys from `.env`. No LiveKit Cloud account. LiveKit Agents was chosen over a
  hand-written transport because it already handles WebRTC, end-of-turn detection,
  interruption and transcript synchronisation.

**Preemptive generation is off.** LiveKit can start a reply before the end of the turn
is confirmed. For us that would post a customer message, and possibly a confirmation,
that the customer may not have finished saying, and possibly more than once.

**Providers on the existing OpenAI key**, chosen by `VOICE_SPEECH_PROVIDER` (`openai`
or `scripted`) behind LiveKit's own `stt.STT` and `tts.TTS` interfaces. No abstraction
layer of ours.

| | Model | Price (OpenAI pricing page, read 2026-11-16) | Why |
|---|---|---|---|
| Speech-to-text | `gpt-transcribe` (`VOICE_STT_MODEL`) | $0.0045 per minute | OpenAI's recommended model for finished audio. The Python plugin transcribes each utterance after VAD ends it; OpenAI's streaming models (`gpt-live-transcribe`, $0.017 per minute) are not used by the Python plugin. |
| Text-to-speech | `gpt-4o-mini-tts`, voice `marin` (`VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`) | $12 per 1M audio output tokens | The plugin's default model; `marin` is one of the two voices OpenAI recommends for quality. |

The Silero VAD model runs locally. LiveKit's turn-detector model is not used yet: it
needs a model download and CPU, and VAD silence is measured first.

**A scoped voice grant** (author's decision, 2026-11-16):

- `POST /v1/threads/{id}/voice-calls`, called by the thread's owner, returns a LiveKit
  token for a new room and dispatches the worker with a voice grant in the job's
  metadata, which the browser never receives.
- The grant is a random token, stored as its SHA-256 hash, tied to the same user,
  session and thread. It expires with the call (at most 30 minutes) and is revoked
  when the call ends.
- It is valid only for posting messages to that one thread, reading its events and
  reporting what was spoken.
- The message's channel (`voice`) comes from the credential, never from the request
  body.
- Rejected alternatives:
  - forwarding the session token would put a full two-hour customer credential in the
    worker and the LiveKit server;
  - a service token would make identity rest on the worker's word.

**Stricter confirmation by voice** (decision 44; author's decision: voice only, text
unchanged). A spoken `confirm_action` succeeds only if all of these hold:

1. **A later turn and the first step,** as in text.
2. **A clear yes.** The customer's transcript, normalised, matches a small allowlist ("yes",
   "yes please", "go ahead", "confirm", "yes, go ahead", ...). Leading fillers ("uh",
   "um") are allowed. Any hedge or condition ("maybe", "I think", "not sure", "but",
   "if", "wait") or other content fails. The check fails closed, and the model is told
   to ask for a clear yes.
3. **The read-back was heard.** The request's latest read-back was played to the end,
   or talked over only after "Please say yes to confirm": every detail and the question
   itself were heard, and the customer may answer over "..., or no to cancel". A
   read-back cut off earlier, or never reported as played, does not count; code then
   reads the same request again ("I want to make sure you heard everything, so here it
   is again.") and the next yes answers that read-back. Amended 2026-11-26: the first
   call in the cluster had every yes refused, because the customer answered over the
   end of the question and the gate judged only the first read-back, which nothing
   ever replaced (`agent_core.spoken.read_back_heard`, tests in
   `test_api_voice_confirmations.py`, mutation-checked).

The read-back is written by code, not the model: for a voice turn that proposes an
action, `finalize` appends the action summary in words (amounts, dates and times
spelled out) and "Please say yes to confirm, or no to cancel."

**What was said is what was heard.**

- When the customer talks over the agent, LiveKit stops playback and truncates the
  agent's message to what was played.
- The worker reports that text; it must be a prefix of the stored reply, or it is
  refused.
- The message keeps the full reply (the record of what the agent decided) and the
  spoken part. The model's history for the next turn holds only the spoken part, with a
  note that it was cut off. The operator console marks the rest "not heard".

**Voice formatting and acknowledgements.**

- A voice turn adds a short system instruction (`prompts/voice_v1.md`): short replies,
  no lists, links or markdown. Citations stay on the stored message and are not read
  out. The text prompt `system_v3` is unchanged.
- While tools run, the worker may speak one acknowledgement per tool label, built from
  the existing customer-safe `TOOL_LABELS`, never invented. It does so only if no
  reply text has arrived 1.0 s after the customer stopped.

**Latency budget** (decision 45): from the end of the customer's speech to audio.

| Stage | Allowance (p50) | Basis |
|---|---|---|
| End of speech detected (VAD silence) | 0.6 s | design allowance, measured in E11 |
| Speech-to-text, final transcript | 0.8 s | design allowance, measured in E11 |
| Agent: first reply text | 4.2 s | measured: 4.21 s p50, 7.55 s p95 (`results/latency/README.md`, section 3) |
| Agent: rest of the first sentence | 0.4 s | design allowance, measured in E11 |
| Text-to-speech, first audio | 0.7 s | design allowance, measured in E11 |
| **First answer audio** | **6.7 s p50** | sum |
| **First audio of any kind** (an acknowledgement counts) | **3.1 s p50** | end of speech + speech-to-text + 1.0 s acknowledgement wait + text-to-speech |

Most of the wait is the agent, as Part 1 found. The acknowledgement is what keeps the
line from going silent.

## As built (2026-11-22)

Where the implementation differs from or adds to the decision above. Evidence:
`results/voice-latency/README.md`.

- **The dispatch is server to server.** The API asks the LiveKit server to dispatch the
  worker to the call's room (`agent_dispatch.create_dispatch`, `northwind_api/voice.py`).
  A dispatch inside the customer's LiveKit token would work too, but the browser can
  read its token, and the dispatch's metadata carries the grant.
- **A turn ends 1.2 s after the end of speech, not 0.6 s**
  (`VOICE_MIN_ENDPOINTING_DELAY_SECONDS`). The speech-to-text is not streamed, and the
  final transcript of a last sentence took about 1.1 s. With 0.5 s, LiveKit ended the
  turn without it, and the last sentence became a turn of its own. Streaming
  speech-to-text is the next latency improvement (plan, known gaps).
- **One API turn at a time per call.** If LiveKit abandons a reply because the customer
  kept speaking, its API turn still runs and holds the thread. The worker waits for it
  (up to 60 s) before posting the next words, instead of getting 409.
- **A placeholder LLM.** LiveKit 1.8.8 replies to a finished turn only if the session has
  an LLM, even with `llm_node` overridden. One that is never called stands in.
- **Acknowledgements are flushed** to text-to-speech as soon as they are written;
  otherwise LiveKit's sentence tokenizer held them until the reply's first sentence.
- **Measured** (one scripted call, 8 turns, 2026-11-22, commit `c3a92e9`): first agent
  audio 5.31 s p50, 6.38 s p95, usually the acknowledgement. That is under the 6.7 s
  answer budget and over the 3.1 s any-audio target. End of turn 1.20 s (allowance
  0.6 s), final transcript 1.01 s (0.8 s), the agent's first text 2.65 s (4.2 s),
  text-to-speech first audio 1.01 s (0.7 s). The time to the answer's own first audio is
  not measured separately.

## Consequences

- One agent, one set of rules. Voice-specific code is limited to the voice worker, the
  grant, the spoken-text record and the stricter confirmation. Each of these is tested
  with scripted speech, so CI needs no audio and no key.
- A customer who hesitates must say yes again, and a customer who interrupts a
  read-back hears it again. Slower, and intended.
- Speech-to-text costs $0.0045 per minute of customer speech. Text-to-speech is priced
  per audio token; its cost per minute is measured with the voice latency run (E11),
  not assumed here.
- The first answer audio inherits the agent's latency and the provider's daily
  variation. On a day like 2026-11-12, it would be far above budget. The
  acknowledgement only covers the silence.
- New moving parts: a LiveKit server and a worker process. Under Kubernetes (F) they
  need UDP ports, which the plain HTTP services do not.
