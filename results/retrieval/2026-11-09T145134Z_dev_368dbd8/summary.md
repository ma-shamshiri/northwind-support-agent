# Retrieval evaluation: dev split

- Run: 2026-11-09T14:51:34+00:00, commit `368dbd8f8931`
- Command: `uv run northwind-knowledge eval --split dev --config vector-small-512`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 73 in this split; 62 scored, 11 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-small (512 dimensions, OpenAIEmbeddings): 73 inputs in 1 call(s), 806 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-small-512 | 0.395 | 0.621 | 0.750 | 0.895 | 0.598 | 0.645 | 62 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-small-512 | 0.409 | 0.773 | 0.864 | 0.955 | 0.600 | 0.687 | 22 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-small-512 | 0.273 | 0.455 | 0.545 | 0.773 | 0.684 | 0.585 | 11 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-small-512 | 0.682 | 0.682 | 0.773 | 1.000 | 0.765 | 0.798 | 11 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-small-512 | 0.278 | 0.500 | 0.722 | 0.833 | 0.442 | 0.536 | 18 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| vector-small-512 | 0.750 [0.645, 0.847] | 0.598 [0.506, 0.695] |

Statistics recomputed from `per_question.jsonl` after the run, without new searches or API calls: `uv run northwind-knowledge report results/retrieval/2026-11-09T144751Z_dev_368dbd8 results/retrieval/2026-11-09T145121Z_dev_368dbd8 results/retrieval/2026-11-09T145134Z_dev_368dbd8 results/retrieval/2026-11-09T145150Z_dev_368dbd8`.

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| vector-small-512 | 8.0 | 11.8 | 27.5 |

## Configurations

- name: vector-small-512, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-small, dimensions: 512
