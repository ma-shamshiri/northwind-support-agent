# ADR 0003: Retrieval design for the knowledge base

- Status: Accepted
- Date: 2026-11-09
- Decisions: 9 (embedding provider and model), 30 (retrieval method and default configuration) in [implementation-plan.md](../implementation-plan.md)
- Evidence: [evaluation.md](../evaluation.md), results in `results/retrieval/`

## Context

From milestone 5 the agent answers customers from the knowledge base and cites it. Retrieval decides what the agent can see. A wrong section means a confident answer with a wrong citation.

The corpus is 62 synthetic support documents (417 chunks). Customers ask in chat language ("my internet keeps cutting out at night", "what day does my bill come out"), which often shares few words with the documents ("intermittent connectivity", "invoices are issued"). Some questions hinge on exact identifiers such as `NW-G5e` or `E-104`, and two gateways have similar names and different procedures.

The milestone brief recommended hybrid search (keyword plus vector, fused). This ADR records what the measurements showed instead.

## Options considered

**Retrieval method**

1. **Keyword:** Postgres full-text search, query words combined with OR, ranked with `ts_rank_cd`. Identifiers are indexed and queried in compact form (`e104`, `nwg5e`), because the default parser splits them.
2. **Vector:** cosine distance over pgvector embeddings, exact search.
3. **Hybrid:** reciprocal rank fusion of the top 50 of each, with k = 60.
4. **A reranker:** a second model that re-scores the top results. Not built in this milestone.

**Embeddings**

- `text-embedding-3-small` at 1536 and 512 dimensions
- `text-embedding-3-large` at 3072 and 1536 dimensions

**Chunking**

- Markdown sections of at most 2,000 characters, embedded with a contextual header (document title and section path) or without one.

All options were compared on a labelled set of 103 questions (88 answerable), split into development (62 scored) and held-out (26 scored) questions. The questions and labels were AI-drafted and reviewed by the project author. Metrics come with 95% paired bootstrap intervals, and a difference counts only when its interval excludes 0.

## Decision

- **Method:** vector search only. Keyword and hybrid stay implemented, for the search command, for evaluation, and as candidates, but are not the default.
- **Embeddings:** `text-embedding-3-large` at 1536 dimensions, through the official `openai` SDK. This was chosen by the decision rule fixed before the held-out run (evaluation.md, "Decision rule for the default configuration").
- **Chunking:** section-based, at most 2,000 characters, with the contextual header in the embedded text and the original text stored for citations.
- **Index:** none. Exact search is fast enough at this size.
- **Storage:** content-addressed embeddings keyed by model, dimensions and a hash of the input text. Several models live side by side, and ingestion re-embeds only changed text.

## Evidence

Development split, paired differences (A minus B):

| Comparison | Recall@5 | MRR |
|---|---|---|
| vector vs keyword | +0.315 [+0.169, +0.468] | +0.277 [+0.156, +0.401] |
| vector vs hybrid | +0.161 [+0.048, +0.274] | +0.159 [+0.064, +0.260] |
| header on vs off (vector) | +0.113 [+0.024, +0.210] | +0.111 [+0.039, +0.185] |
| large-1536 vs small-1536 | +0.040 [−0.024, +0.105] | +0.083 [+0.005, +0.160] |
| large-1536 vs large-3072 | −0.016 [−0.081, +0.032] | −0.001 [−0.042, +0.040] |

**Why hybrid loses.** Keyword search is weak on this question set (development MRR 0.356). Customers use different words from the documents ("bill" against "invoice"), and changing the ranking formula did not help: four other `ts_rank` variants scored the same or worse in an offline check. Rank fusion gives the weak list equal weight. A chunk that is middling in both lists then outranks one that vector search put first. In 13 development questions, vector search had the answer in its top 5 and hybrid search lost it.

**Why fusion uses ranks.** Ranks are fused rather than raw scores because a `ts_rank_cd` value and a cosine similarity are on unrelated scales, and their spread changes per query. That reasoning still holds; on this data, the problem is the keyword list itself, not the fusion arithmetic.

**Held-out split** (run once, 26 scored questions):

- **Confirmed:** vector search beats keyword search on both metrics (MRR +0.384 [+0.211, +0.547]) and hybrid search on MRR (+0.185 [+0.067, +0.300]).
- **Not confirmed:** the large model's advantage. On these questions, `text-embedding-3-small` had the higher MRR (+0.113 [+0.014, +0.224]) and the same recall@5.

**Latency:** exact search took a median of 3.6 to 12.1 ms per query across configurations. `EXPLAIN ANALYZE` on the 417 large-1536 vectors shows 4.3 to 7.4 ms in the database.

## Consequences

- **Cost:**
  - Ingesting the whole corpus with the large model reported 49,119 tokens: $0.0064 at $0.13 per 1M tokens (OpenAI pricing page, read 2026-11-09).
  - A query is about 11 tokens.
  - Re-running ingestion on an unchanged corpus makes no calls.
  - All M4 runs together cost $0.0159.
- **The agent (M5) must embed queries with the same model and dimensions** (`RetrievalConfig` defaults). A search only compares vectors of its configured model and dimensions: a query vector of the wrong size is rejected, and a model with no stored vectors returns no results. Vectors of different models are never compared.
- **Index headroom:** if the corpus grows enough to need an approximate index, pgvector's HNSW index supports `vector` columns up to 2,000 dimensions (4,000 as `halfvec`), per the pgvector README. 1536 fits; 3072 would need `halfvec` or a shorter vector. The index would be a partial expression index for the one model in use.
- **Recorded results stay valid:** the evaluation presets keep their names and meanings (`vector` is `text-embedding-3-small` at 1536), so the recorded results keep meaning what they say after the default changed.

## Open questions

- **Large or small model: not distinguishable on this question set.**
  - The evidence points both ways. Development favours large: MRR +0.083 [+0.005, +0.160]. Held-out favours small: MRR +0.113 [+0.014, +0.224]. Pooled post hoc over all 88 scored questions, there is no difference: large minus small, MRR +0.025 [−0.044, +0.090].
  - The default is `text-embedding-3-large` at 1536 dimensions because the pre-registered rule chose it on the development results. The held-out run confirms; it does not choose.
  - **When to revisit:** only with a new question-set version (version 2). Version 1 is not re-run to settle this. Any configuration chosen on version 2 gets its own held-out run.
  - **Status after milestone C (2026-11-12):** version 2 is drafted (`evals/retrieval/questions_v2.yaml`: 60 questions, 40 development and 20 held-out, 15 identifier) and its rule is pre-registered (`evals/agent/decision-rules.md`, section 4), but the author deferred the review, so it has not been run. The question stays open and the default unchanged.
- **Identifier questions:** held-out identifier questions went much better with the small model (MRR 0.900 against 0.529 over 5 questions). Five questions are too few to conclude anything; worth a dedicated identifier set.
- **Candidate improvements, not evaluated:**
  - a reranker over the top vector results
  - weighted fusion, evaluated only on a new question set version, since tuning weights on the development set would fit it
  - keyword synonyms for customer vocabulary ("bill" for "invoice")

## References

- Results: `results/retrieval/2026-11-09T*`; comparisons in `results/retrieval/comparisons/`
- [evaluation.md](../evaluation.md): question set, metrics, intervals, decision rule, sequence of runs
- [architecture.md](../architecture.md): knowledge component, ingestion and retrieval flow
