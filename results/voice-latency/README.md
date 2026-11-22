# Voice latency (milestone E)

Real calls with a scripted customer, measured against the budget in decision 45
(ADR 0009). The customer is a LiveKit participant that plays the fixed utterances in
`evals/voice/utterances/` in real time (`evals/voice/measure.py`). LiveKit's own
per-turn timings come from the worker's log; the customer's clock measures from the
last audio frame it sent to the first agent audio it heard.

```
uv run python evals/voice/measure.py --worker-log <worker log> \
    --out results/voice-latency/<stamp>_call_<commit>
```

Setup: the API with `gpt-6.1-sol` (reasoning effort `low`), the voice worker with
`gpt-transcribe` and `gpt-4o-mini-tts`, the LiveKit server in Compose
(profile `voice`), all on one machine. Scenario `evening_disconnects`: a
troubleshooting question, an outage check, a technician booking with a spoken
read-back and a spoken yes, three more questions, then the first question again,
talked over after 1.5 s.

## 1. The recorded call (2026-11-17, commit 4f489d4)

`2026-11-17T153243Z_call_4f489d4/` (`summary.md`, `turns.jsonl`, `call.json`).

| Stage (LiveKit metric) | Budget p50 | Measured p50 | p95 | n |
|---|---|---|---|---|
| End of speech to end of turn (`end_of_turn_delay`) | 0.6 s | 1.20 s | 1.52 s | 8 |
| Final transcript (`transcription_delay`) | 0.8 s | 1.20 s | 1.52 s | 8 |
| Agent first text (`llm_node_ttft`) | 4.2 s | 2.61 s | 3.42 s | 8 |
| Agent first complete sentence (`llm_node_ttfs`) | 4.6 s | 4.75 s | 6.25 s | 8 |
| Text-to-speech first audio (`tts_node_ttfb`) | 0.7 s | 1.26 s | 1.44 s | 8 |
| End of speech to first agent audio (`e2e_latency`) | 6.7 s | 7.57 s | 8.65 s | 8 |
| Same, on the customer's clock | 6.7 s | 8.48 s | 9.89 s | 8 |

All 8 turns were answered. Every reply was reported as heard in full except the one
talked over, stored with `interrupted = true` and only "There's" as heard. The
read-back was heard in full, so the spoken "Yes, please go ahead." booked the visit.
The n is one call of 8 turns: p95 here is the largest or second largest value.

Over budget: first audio is 7.6 s p50 by LiveKit's measure (budget 6.7 s), and the
spoken acknowledgement did not bring "any audio" near 3.1 s. Where the time went:

- **End of turn, 1.2 s instead of 0.6 s.** Deliberate: see finding 3 below.
- **The agent's first sentence, 4.75 s.** The first text often arrives at about 2.6 s,
  but in this run that was an acknowledgement held by LiveKit's sentence tokenizer
  until the reply's first sentence came (finding 5).
- **Text-to-speech, 1.26 s instead of 0.7 s.** The provider's time to first audio for
  `gpt-4o-mini-tts`; not tuned.

The customer's clock adds about 0.9 s to LiveKit's measure. Most likely this is the
silence the voice activity detector waits for before it reports the end of speech,
and the audio transport; it was not broken down further.

## 2. After the acknowledgement fix (2026-11-22, commit c3a92e9)

`2026-11-22T141335Z_call_c3a92e9/`. The same call, same utterances, after 57377db: an
acknowledgement is flushed to text-to-speech as soon as it is yielded.

| Stage (p50) | 2026-11-17 (4f489d4) | 2026-11-22 (c3a92e9) | Budget |
|---|---|---|---|
| End of speech to end of turn | 1.20 s | 1.20 s | 0.6 s |
| Final transcript | 1.20 s | 1.01 s | 0.8 s |
| Agent first text | 2.61 s | 2.65 s | 4.2 s |
| Agent first complete sentence | 4.75 s | 2.65 s | 4.6 s |
| Text-to-speech first audio | 1.26 s | 1.01 s | 0.7 s |
| **End of speech to first agent audio** | **7.57 s** (p95 8.65) | **5.31 s** (p95 6.38) | 6.7 s |
| Same, on the customer's clock | 8.48 s | 6.07 s | |

All 8 turns answered, every reply reported as heard, the read-back heard and the
spoken yes booked the visit, the talked-over reply stored as interrupted. Model cost
$0.0840 (10 replies).

The first sentence now comes with the first text: it is the acknowledgement. The
first agent audio, 5.31 s, is therefore usually "One moment, ..." rather than the
answer. That is under the 6.7 s answer budget but over the 3.1 s any-audio target,
and the time to the answer's own first audio is not measured separately (LiveKit's
metrics report the first audio of the whole reply).

What would bring "any audio" toward 3.1 s: the acknowledgement waits for the first
model call to name a tool (about 2.3 s) and for the 1.2 s end of turn. The larger and
cheaper of the two is the end of turn: streaming speech-to-text (section 4).

## 3. What the runs before it found

Each earlier attempt found a defect, fixed in its own commit before the recorded run.
Their folders were not kept as evidence of latency.

1. **Two writers on one audio source** (the measurement itself): the silence loop and
   the utterance both called `capture_frame`; LiveKit refused with `InvalidState`.
   Fixed with a lock (53b964b).
2. **No reply at all**: LiveKit 1.8.8 skips the reply to a finished turn when the
   session has no LLM (`agent_activity.py`), even with `llm_node` overridden. A
   placeholder LLM that is never called stands in (53b964b).
3. **Questions split in two**: the speech-to-text is not streaming, and the final
   transcript of a last sentence took about 1.1 s. With a 0.5 s endpointing delay,
   LiveKit committed the turn with the first sentences only; the last one became a
   second turn, which the API refused with 409 while the first still ran. Streaming
   transcription (`use_realtime=True`) split the same way. The delay is now 1.2 s, and
   a turn that starts while the previous API turn runs waits for it (53b964b).
4. **A completed turn that never ended** (API, not voice-specific): the lease
   heartbeat fired just after the turn was stored, took the failed renewal for a lost
   lease and cancelled the work before `turn.completed` was published. The worker
   waited 86 s, and the read-back that had played was never recorded as heard, so the
   spoken yes was refused, as the rule requires (4f489d4).
5. **Acknowledgements spoken late**: found in the 2026-11-17 numbers; flushed since
   57377db and measured in section 2.

## 4. Next: streaming speech-to-text

The 1.2 s end of turn exists only because the transcript is not streamed: LiveKit
must wait for the final transcript of the last sentence (about 1.1 s with
`gpt-transcribe` on the transcription endpoint) before ending the turn. A streaming
transcription gives interim text while the customer speaks and the final shortly
after; the delay could then go back toward 0.5 s, about 0.6 s per turn. One attempt
(`use_realtime=True`, 2026-11-17, at 0.5 s) still split a question, so a candidate
needs a measured comparison of the split rate, the delay and the price. Recorded in
the plan's known gaps.

## 5. Cost

Model: $0.0716 for the recorded call (10 replies), $0.2296 for all seven voice calls of
2026-11-17 (sum of `cost_usd` of the voice replies). Speech is not recorded per call;
an estimate from the text and audio involved: the customer audio of all calls was
under 4 minutes of `gpt-transcribe`, and the agent spoke about 8,100 characters
through `gpt-4o-mini-tts`; together roughly $0.15. The utterances cost about $0.002
once. The provider's usage page has the exact speech figure.

2026-11-22 call: model $0.0840; speech estimated on the same basis at about $0.05
(the agent spoke about 2,400 characters, the customer about 32 s).
