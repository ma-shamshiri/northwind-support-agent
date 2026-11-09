# Evaluation

How retrieval quality is measured, what the numbers mean and how to reproduce them. Answer-level and agent evaluation (LLM judge, scenario suites) follow in milestone 8.

## Retrieval evaluation set

`evals/retrieval/questions.yaml` holds the labelled questions.

**Authorship.** All questions and all labels were AI-drafted; none were written by a person. The project author reviews and corrects every question and label. The file records that review in `reviewed`, `reviewed_by` and `reviewed_on`, and every results summary repeats it. The knowledge base the questions are asked against is synthetic as well (see `knowledge_base/README.md`). Results on this set measure how well retrieval works on our own corpus. They are not a general benchmark.

**How it was built.**

- **Source:** questions were drafted from the list of documents and section headings, then labelled with the section that answers each one.
- **Phrasing:** they are written the way customers write in chat. Some are vague, some use the wrong terms or have typos, and some are only a few words long. Most avoid the documents' own wording.

**Categories.** Each question is tagged with one category:

| Category | What it tests |
|---|---|
| `single_document` | A direct question answered by one section |
| `paraphrase` | Customer wording that shares few words with the answer ("internet keeps cutting out" for a guide on disconnects) |
| `identifier` | A model number or error code (`NW-G5e`, `E-104`); exact matching matters |
| `multi_document` | Needs two sections in different documents; both are labels |
| `unanswerable` | Nothing in the knowledge base answers it; no labels |

**Labels.**

- **Format:** a label is a document id and a section heading slug, for example `{document: nw-g5-error-codes, section: e-104-gateway-not-activated}`.
- **Groups and alternatives:** each entry in a question's `relevant` list is one part of the answer. An entry is either one label, or `any_of` a list of labels when several sections would each fully answer that part. For example, "my internet keeps cutting out every night" is answered by any of three sections of the evening-disconnects guide. A part counts as found when any of its sections is retrieved. A question needs every part, so a multi-document question has two or more parts in different documents. Alternatives are added only for sections that answer the question on their own; a section that only points elsewhere is not an alternative.
- **Why not chunk ids:** labels name sections because chunk ids change whenever chunking changes.
- **Mapping:** at evaluation time a chunk covers a label when it belongs to that document and section. A label on a `## ` section also covers chunks of its `### ` subsections.
- **Validation:** the loader checks every label against the current documents, so a renamed heading fails the run instead of silently lowering recall.
- **Superseded documents** are never labels.

**Splits.**

- **Development (`dev`, about 70%):** used while building and tuning.
- **Held-out (`heldout`, about 30%):** run once, for the final comparison. Each question's split is fixed in the file, stratified by category.

Why the held-out set is used only once: every time results on a set influence a choice (a parameter, a chunk size, which configuration to keep), the set stops being independent of that choice. Numbers on it then overstate how well the choice works on questions it has not seen. Keeping one part untouched until the end gives one honest estimate. The `eval` command enforces this. A held-out run needs `--confirm-heldout` and a reviewed set, and it is refused if that question set version already has a held-out run. Changing the questions after a held-out run means a new version.

**Wording overlap.** How much a question shares the wording of its answer changes how hard it is, especially for keyword search: a question that repeats the document's words is easy, and a set full of such questions overstates how retrieval will do with real customers.

- **How it is measured** (`northwind_knowledge.evaluation.overlap`): a question's overlap is the share of its content words that also appear in its labelled sections. Words are lowercased, common function words are removed and a trailing plural `s` is ignored. The labelled text is the section's own text, including its heading, plus the document title. When a question has several labels or alternatives, all of them count together.
- **Command:** `uv run northwind-knowledge overlap`. It is local only and calls nothing.
- **Rewording:** the first draft of the set had single-document questions that largely restated their sections, such as "When are invoices issued?" (100%). On 2026-11-09, every question that was not an identifier question and had overlap above 60% (31 questions) was reworded into customer chat wording, with labels and splits unchanged. Two stay above 60% because that is how a customer would put it: "is it actually unlimited or do you cap me after a certain amount" (80%) and "what if i just keep the router after cancelling, do i get charged" (67%).
- **Identifier questions** stay high by design: the model number or error code is the overlap.

Measured with the same method on 2026-11-09, before the rewording (draft) and after (question set version 1):

| Category | Questions | Mean overlap before | Mean overlap after | Above 60% before | Above 60% after |
|---|---|---|---|---|---|
| identifier | 16 | 88% | 88% | 13 | 13 |
| multi_document | 15 | 53% | 45% | 3 | 0 |
| paraphrase | 26 | 35% | 31% | 3 | 1 |
| single_document | 31 | 82% | 29% | 25 | 1 |
| all labelled | 88 | 64% | 43% | 44 | 15 |

Reviewing the set may change these numbers; the command gives the current ones, and every reported result names the question set version and checksum it ran on.

**Unanswerable questions** are excluded from all retrieval metrics: with no correct section, there is nothing to find. They stay in the set for milestone 8, where the agent must say it does not know.

## Metrics

All metrics use the top 10 results and count answer parts (label groups). A part counts once, at the rank of the first chunk that covers any of its labels, so three chunks of the same section, or two alternative sections, are one answer, not several.

| Metric | Meaning on this set |
|---|---|
| Recall@k (k = 1, 3, 5, 10) | Share of a question's answer parts found in the top k. For a multi-document question with two parts, finding one gives 0.5. |
| MRR | Mean of 1 / (rank of the first relevant chunk), 0 if none is in the top 10. 1.0 means the answer is always first; 0.5 means typically second. |
| nDCG@10 | Rewards finding every answer part and finding it early: each found part adds 1 / log2(rank + 1), normalised by the best possible ordering. |

Every metric is reported overall and per category, as the mean over the scored questions. Unit tests check each metric against small examples computed by hand (`packages/knowledge/tests/unit/test_knowledge_metrics.py`).

## Uncertainty

With about 60 scored questions per split, a few questions going one way or the other move a metric by several points. Every summary therefore reports, for recall@5 and MRR:

- **95% bootstrap confidence intervals:** the questions are resampled with replacement 2,000 times with a fixed seed (20261109), the mean is recomputed each time, and the interval runs from the 2.5th to the 97.5th percentile of those means.
- **Paired comparisons** between every pair of configurations in a run:
  - Per-question wins, losses and ties.
  - The difference of the means with a paired bootstrap interval: each resample uses the same questions for both configurations.

A difference counts as **supported** only when its paired interval excludes 0. Otherwise it may be chance on this set, and it is not used to choose between configurations.

The statistics are computed from `per_question.jsonl` alone (`northwind_knowledge.evaluation.stats`), so they can be recomputed for a saved run without new searches or API calls:

```sh
uv run northwind-knowledge report results/retrieval/<run>
uv run northwind-knowledge compare results/retrieval/<run> results/retrieval/<run> --out results/retrieval/comparisons/<name>.md
```

`compare` pairs configurations from several runs on the same question set version and split; it refuses runs on different question sets.

## Decision rule for the default configuration

Fixed on 2026-11-09, before the held-out run.

**Candidates.** All candidates use vector search with the contextual header:

- `text-embedding-3-small` at 1536 dimensions (`vector`)
- `text-embedding-3-large` at 3072 dimensions (`vector-large`)
- `text-embedding-3-large` at 1536 dimensions (`vector-large-1536`)

The decision uses MRR on the development split, compared with the paired 95% bootstrap intervals described above.

1. **Does a large variant beat small?** A large variant beats small when the paired interval of (large variant minus small) lies entirely above 0. If neither large variant does, the default is `text-embedding-3-small` at 1536 dimensions.
2. **Which large variant?** Otherwise, the default is `text-embedding-3-large` at the smallest tested dimensions whose MRR is not worse than the large model at 3072. Not worse means the paired interval of (that variant minus large at 3072) does not lie entirely below 0. The 3072 variant itself always qualifies.

**The held-out run confirms; it does not choose.** It runs once, with keyword, vector, hybrid and the variant chosen above. Its results are reported whatever they show, and the default is not changed because of them. If the held-out results contradict the development results, ADR 0003 records that as an open question; it is not resolved by further runs on this question set version.

## Running an evaluation

Prerequisites:

- The knowledge base must be ingested for every chunking profile and embedding model a configuration uses. The runner checks this and stops if any chunk lacks a vector.
- The working tree must be committed, so the run names the exact code; `--allow-dirty` overrides this and is recorded in the results.

```sh
uv run northwind-knowledge eval --split dev --config keyword --config vector --config hybrid
```

Configurations are named presets in `packages/knowledge/src/northwind_knowledge/evaluation/runner.py`:

| Preset | Method | What it changes |
|---|---|---|
| `keyword` | keyword | |
| `vector`, `hybrid` | vector, hybrid | default: `text-embedding-3-small`, 1536 dimensions, contextual header on |
| `vector-plain`, `hybrid-plain` | vector, hybrid | contextual header off (profile `sections-2000-plain`) |
| `vector-large`, `hybrid-large` | vector, hybrid | `text-embedding-3-large`, 3072 dimensions |
| `vector-large-1536` | vector | `text-embedding-3-large` shortened to 1536 dimensions |
| `vector-small-512`, `hybrid-small-512` | vector, hybrid | `text-embedding-3-small` shortened to 512 dimensions |

Each run writes `results/retrieval/<UTC time>_<split>_<commit>/`:

- `run.json` holds the configurations, commit and dirty flag, question set version and SHA-256, split, a knowledge base fingerprint, query-embedding token counts, search latency and every metric.
- `per_question.jsonl` holds, per configuration and question, the top 10 chunks, the rank at which each answer part was found and the question's metrics.
- `summary.md` holds the tables, with the authorship and review statement.

These folders are committed. They are the source of every number in this document.

**Cost.** A run embeds each question once per embedding model it uses. Keyword-only runs call nothing. The token count reported by the API is in `run.json` and `summary.md`.

## Results

All runs: 2026-11-09, question set version 1 (sha256 `b844095f9b74`), reviewed by the project author on 2026-11-09. Each folder in `results/retrieval/` holds the configuration, commit, per-question results and summary. Statistics were added after runs 2 to 5 and recomputed from their saved per-question results, with no new searches or API calls (`uv run northwind-knowledge report ...`). Cross-run comparisons are in `results/retrieval/comparisons/`.

### Runs

Ingestion commands are written out in full. When they ran, a plain `ingest` meant `text-embedding-3-small`; the default changed after these runs.

| Run | Command | Inputs embedded | Tokens reported | Results |
|---|---|---|---|---|
| 1 | `ingest --model text-embedding-3-small` (1536 dimensions, contextual header) | 417 chunks | 49,119 | rerun: 0 calls |
| 2 | `eval --split dev --config keyword --config vector --config hybrid` | 73 questions | 806 | `2026-11-09T144751Z_dev_368dbd8` |
| 3 | `ingest --model text-embedding-3-small --profile sections-2000-plain`, then `eval --split dev --config vector-plain --config hybrid-plain` | 417 + 73 | 42,977 + 806 | `2026-11-09T145121Z_dev_368dbd8` |
| 4 | `ingest --model text-embedding-3-small --dimensions 512`, then `eval --split dev --config vector-small-512` | 417 + 73 | 49,119 + 806 | `2026-11-09T145134Z_dev_368dbd8` |
| 5 | `ingest --model text-embedding-3-large` (3072), then `eval --split dev --config vector-large` | 417 + 73 | 49,119 + 806 | `2026-11-09T145150Z_dev_368dbd8` |
| 6 | `ingest --model text-embedding-3-large --dimensions 1536`, then `eval --split dev --config vector-large-1536` | 417 + 73 | 49,119 + 806 | `2026-11-09T145737Z_dev_fe5ff5a` |
| 7 | `eval --split heldout --confirm-heldout --config keyword --config vector --config hybrid --config vector-large-1536` | 30 + 30 questions | 358 + 358 | `2026-11-09T150041Z_heldout_d5169fc` |

Every ingestion was followed by an identical rerun, which made 0 API calls.

**Cost.** Prices from https://developers.openai.com/api/docs/pricing, read on 2026-11-09 (Standard tier, per 1M input tokens): `text-embedding-3-small` $0.02, `text-embedding-3-large` $0.13.

| Model | Tokens | Cost |
|---|---|---|
| `text-embedding-3-small` | 143,991 | $0.0029 |
| `text-embedding-3-large` | 100,208 | $0.0130 |
| Total | | $0.0159 |

### Development split (62 scored questions)

Mean with its 95% bootstrap interval.

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|---|
| keyword | 0.210 | 0.331 | 0.476 [0.355, 0.597] | 0.556 | 0.356 [0.257, 0.466] | 0.386 |
| hybrid (small, 1536) | 0.242 | 0.524 | 0.629 [0.516, 0.742] | 0.806 | 0.474 [0.381, 0.570] | 0.529 |
| hybrid-plain (header off) | 0.266 | 0.508 | 0.685 [0.573, 0.798] | 0.782 | 0.480 [0.384, 0.579] | 0.534 |
| vector-plain (header off) | 0.315 | 0.581 | 0.677 [0.573, 0.790] | 0.863 | 0.522 [0.427, 0.621] | 0.587 |
| vector-small-512 | 0.395 | 0.621 | 0.750 [0.645, 0.847] | 0.895 | 0.598 [0.506, 0.695] | 0.645 |
| vector (small, 1536) | 0.435 | 0.653 | 0.790 [0.694, 0.879] | 0.911 | 0.633 [0.539, 0.730] | 0.676 |
| vector-large-1536 | 0.508 | 0.766 | 0.831 [0.750, 0.903] | 0.927 | 0.715 [0.625, 0.804] | 0.737 |
| vector-large (3072) | 0.508 | 0.766 | 0.847 [0.766, 0.919] | 0.927 | 0.717 [0.631, 0.804] | 0.741 |

Paired differences that decide the main questions (A minus B, 95% paired interval; W/L/T counts questions where A scored higher, lower or the same). They are computed in the order shown. The comparison files list some pairs the other way round, which flips the sign; with a percentile bootstrap, an interval end can then differ by 0.001.

| Question | A vs B | Recall@5 difference | MRR difference (W/L/T) |
|---|---|---|---|
| Keyword or vector? | vector vs keyword | +0.315 [+0.169, +0.468], supported | +0.277 [+0.156, +0.401] (35/10/17), supported |
| Does fusion help? | vector vs hybrid | +0.161 [+0.048, +0.274], supported | +0.159 [+0.064, +0.260] (25/13/24), supported |
| Does the contextual header help? | vector vs vector-plain | +0.113 [+0.024, +0.210], supported | +0.111 [+0.039, +0.185] (24/9/29), supported |
| 1536 or 512 dimensions? | vector vs vector-small-512 | +0.040 [−0.016, +0.113] | +0.034 [+0.003, +0.072] (12/5/45), supported |
| Large or small model? | vector-large vs vector | +0.056 [−0.016, +0.129] | +0.084 [+0.014, +0.153] (21/7/34), supported |
| Large or small model? | vector-large-1536 vs vector | +0.040 [−0.024, +0.105] | +0.083 [+0.005, +0.160] (20/8/34), supported |
| Large: 1536 or 3072? | vector-large-1536 vs vector-large | −0.016 [−0.081, +0.032] | −0.001 [−0.042, +0.040] (5/5/52) |

### Choosing the default

**Sequence.**

- The decision rule (above) was specified in the project author's instruction before run 6 executed.
- It was committed in `d5169fc` after run 6 had run, with its wording unchanged.
- The held-out run (run 7) followed, at commit `d5169fc`.

**Applying the rule to the development results.**

1. Both large variants beat small on MRR by a paired interval (+0.084 [+0.014, +0.153] and +0.083 [+0.005, +0.160]).
2. Large at 1536 is not worse than large at 3072 (−0.001 [−0.042, +0.040]), and 1536 is the smallest tested size.

**Default:** `text-embedding-3-large` at 1536 dimensions, vector search, contextual header on.

### Held-out split (26 scored questions, run once)

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|---|
| keyword | 0.211 | 0.481 | 0.538 [0.365, 0.731] | 0.615 | 0.370 [0.224, 0.521] | 0.419 |
| hybrid (small, 1536) | 0.404 | 0.615 | 0.769 [0.615, 0.904] | 0.827 | 0.569 [0.410, 0.721] | 0.624 |
| vector-large-1536 | 0.462 | 0.692 | 0.827 [0.692, 0.942] | 0.865 | 0.640 [0.489, 0.776] | 0.679 |
| vector (small, 1536) | 0.596 | 0.769 | 0.846 [0.712, 0.962] | 0.904 | 0.753 [0.615, 0.878] | 0.770 |

| A vs B | Recall@5 difference | MRR difference (W/L/T) |
|---|---|---|
| vector vs keyword | +0.308 [+0.115, +0.500], supported | +0.384 [+0.211, +0.547] (16/2/8), supported |
| vector vs hybrid | +0.077 [−0.019, +0.192] | +0.185 [+0.067, +0.300] (12/1/13), supported |
| vector vs vector-large-1536 | +0.019 [−0.135, +0.173] | +0.113 [+0.014, +0.224] (7/4/15), supported |

**What the held-out run confirms and what it does not.**

- **Confirmed:** vector search beats keyword search on both metrics and hybrid search on MRR. Hybrid fusion does not win.
- **Not confirmed:** the development advantage of the large model. On the held-out questions, `text-embedding-3-small` has the higher MRR (+0.113, interval excluding 0), with the same recall@5. Most of the gap comes from the 5 identifier questions (MRR 0.900 for small against 0.529 for large).
- **The default stays as the rule chose:** under the rule, the held-out run does not change it. The disagreement is recorded as an open question in [ADR 0003](adr/0003-retrieval-design.md). It is revisited only with a new, larger question-set version, planned with the M8 evaluation work, not by re-running version 1.
- **Post hoc, not used for any decision:** pooling the 88 scored questions of both splits, large-1536 minus small is +0.025 [−0.044, +0.090] on MRR and +0.023 [−0.040, +0.091] on recall@5. On all the evidence there is, the two models are not distinguishable on this set.

### Search latency

- **Per query:** exact search (no approximate index) took a median of 3.6 to 12.1 ms per query in every configuration, excluding the query embedding call.
- **Database time:** `EXPLAIN ANALYZE` of the vector query on the 417 `text-embedding-3-large` 1536-dimension vectors (local Postgres 18.6, pgvector, 2026-11-09) shows a sequential scan, a top-N sort and 4.3 to 7.4 ms execution time.
- **Index:** none is needed at this corpus size.

### Example: where keyword search still matters

q051, "the light on my modem is blinking orange" (development run 2):

- **Keyword search** ranks first the NW-G5e "The four lights" section, one of the question's accepted answers. It is the section that says the Internet light turns orange.
- **Vector search** (small) ranks first the fiber terminal's "PON flashing" section, a different device's blinking light, and finds the first accepted answer only at rank 10.
- **Why:** the embedding matches the meaning "a light is blinking" across several devices, while keyword search matches the one distinctive word, "orange".

Keyword search placed the first answer higher than vector search in 10 of 62 development questions, mostly short questions that use the document's own terms. It loses overall because most questions do not.
