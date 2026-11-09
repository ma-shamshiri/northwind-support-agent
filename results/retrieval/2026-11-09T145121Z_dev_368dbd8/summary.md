# Retrieval evaluation: dev split

- Run: 2026-11-09T14:51:21+00:00, commit `368dbd8f8931`
- Command: `uv run northwind-knowledge eval --split dev --config vector-plain --config hybrid-plain`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 73 in this split; 62 scored, 11 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-small (1536 dimensions, OpenAIEmbeddings): 73 inputs in 1 call(s), 806 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-plain | 0.315 | 0.581 | 0.677 | 0.863 | 0.522 | 0.587 | 62 |
| hybrid-plain | 0.266 | 0.508 | 0.685 | 0.782 | 0.480 | 0.534 | 62 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-plain | 0.318 | 0.727 | 0.818 | 0.955 | 0.529 | 0.633 | 22 |
| hybrid-plain | 0.273 | 0.409 | 0.500 | 0.727 | 0.381 | 0.460 | 22 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-plain | 0.182 | 0.364 | 0.455 | 0.682 | 0.538 | 0.485 | 11 |
| hybrid-plain | 0.273 | 0.455 | 0.545 | 0.591 | 0.624 | 0.525 | 11 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-plain | 0.500 | 0.636 | 0.727 | 0.909 | 0.637 | 0.693 | 11 |
| hybrid-plain | 0.500 | 0.773 | 0.955 | 1.000 | 0.727 | 0.780 | 11 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-plain | 0.278 | 0.500 | 0.611 | 0.833 | 0.432 | 0.528 | 18 |
| hybrid-plain | 0.111 | 0.500 | 0.833 | 0.833 | 0.362 | 0.478 | 18 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| vector-plain | 0.677 [0.573, 0.790] | 0.522 [0.427, 0.621] |
| hybrid-plain | 0.685 [0.573, 0.798] | 0.480 [0.384, 0.579] |

## Paired comparisons

Per question, A against B on the same questions: wins / losses / ties, and the difference of the means (A minus B) with its paired 95% interval. **Supported** means the interval excludes 0; otherwise the difference may be chance on this set.

| A | B | n | Recall@5 W/L/T | Recall@5 difference | MRR W/L/T | MRR difference |
|---|---|---|---|---|---|---|
| vector-plain | hybrid-plain | 62 | 9/10/43 | -0.008 [-0.129, +0.113] | 22/20/20 | +0.042 [-0.058, +0.148] |

Statistics recomputed from `per_question.jsonl` after the run, without new searches or API calls: `uv run northwind-knowledge report results/retrieval/2026-11-09T144751Z_dev_368dbd8 results/retrieval/2026-11-09T145121Z_dev_368dbd8 results/retrieval/2026-11-09T145134Z_dev_368dbd8 results/retrieval/2026-11-09T145150Z_dev_368dbd8`.

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| vector-plain | 11.5 | 15.5 | 22.6 |
| hybrid-plain | 10.8 | 18.5 | 20.6 |

## Configurations

- name: vector-plain, method: vector, profile: sections-2000-plain, context_header: False, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536
- name: hybrid-plain, method: hybrid, profile: sections-2000-plain, context_header: False, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536, rrf_k: 60, candidates: 50
