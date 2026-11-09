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

No recorded runs yet.
