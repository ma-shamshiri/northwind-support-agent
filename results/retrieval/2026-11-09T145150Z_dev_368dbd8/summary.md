# Retrieval evaluation: dev split

- Run: 2026-11-09T14:51:50+00:00, commit `368dbd8f8931`
- Command: `uv run northwind-knowledge eval --split dev --config vector-large`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 73 in this split; 62 scored, 11 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-large (3072 dimensions, OpenAIEmbeddings): 73 inputs in 1 call(s), 806 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large | 0.508 | 0.766 | 0.847 | 0.927 | 0.717 | 0.741 | 62 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large | 0.500 | 0.909 | 0.909 | 1.000 | 0.697 | 0.773 | 22 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large | 0.364 | 0.545 | 0.636 | 0.773 | 0.836 | 0.686 | 11 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large | 0.864 | 0.864 | 0.864 | 1.000 | 0.919 | 0.918 | 11 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large | 0.389 | 0.667 | 0.889 | 0.889 | 0.543 | 0.628 | 18 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| vector-large | 0.847 [0.766, 0.919] | 0.717 [0.631, 0.804] |

Statistics recomputed from `per_question.jsonl` after the run, without new searches or API calls: `uv run northwind-knowledge report results/retrieval/2026-11-09T144751Z_dev_368dbd8 results/retrieval/2026-11-09T145121Z_dev_368dbd8 results/retrieval/2026-11-09T145134Z_dev_368dbd8 results/retrieval/2026-11-09T145150Z_dev_368dbd8`.

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| vector-large | 12.1 | 19.1 | 21.3 |

## Configurations

- name: vector-large, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-large, dimensions: 3072
