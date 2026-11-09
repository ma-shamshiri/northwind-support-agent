# Retrieval evaluation: dev split

- Run: 2026-11-09T14:57:37+00:00, commit `fe5ff5a293b2`
- Command: `uv run northwind-knowledge eval --split dev --config vector-large-1536`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 73 in this split; 62 scored, 11 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-large (1536 dimensions, OpenAIEmbeddings): 73 inputs in 1 call(s), 806 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large-1536 | 0.508 | 0.766 | 0.831 | 0.927 | 0.715 | 0.737 | 62 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large-1536 | 0.591 | 0.909 | 0.955 | 1.000 | 0.744 | 0.808 | 22 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large-1536 | 0.364 | 0.545 | 0.636 | 0.773 | 0.836 | 0.671 | 11 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large-1536 | 0.773 | 0.773 | 0.864 | 1.000 | 0.851 | 0.866 | 11 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| vector-large-1536 | 0.333 | 0.722 | 0.778 | 0.889 | 0.523 | 0.613 | 18 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| vector-large-1536 | 0.831 [0.750, 0.903] | 0.715 [0.625, 0.804] |

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| vector-large-1536 | 5.6 | 12.5 | 22.1 |

## Configurations

- name: vector-large-1536, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-large, dimensions: 1536
