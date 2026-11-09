# Retrieval evaluation: dev split

- Run: 2026-11-09T14:47:51+00:00, commit `368dbd8f8931`
- Command: `uv run northwind-knowledge eval --split dev --config keyword --config vector --config hybrid`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 73 in this split; 62 scored, 11 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-small (1536 dimensions, OpenAIEmbeddings): 73 inputs in 1 call(s), 806 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.210 | 0.331 | 0.476 | 0.556 | 0.356 | 0.386 | 62 |
| vector | 0.435 | 0.653 | 0.790 | 0.911 | 0.633 | 0.676 | 62 |
| hybrid | 0.242 | 0.524 | 0.629 | 0.806 | 0.474 | 0.529 | 62 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.227 | 0.273 | 0.364 | 0.409 | 0.276 | 0.307 | 22 |
| vector | 0.409 | 0.727 | 0.864 | 0.955 | 0.585 | 0.675 | 22 |
| hybrid | 0.227 | 0.455 | 0.545 | 0.773 | 0.374 | 0.468 | 22 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.227 | 0.455 | 0.545 | 0.636 | 0.571 | 0.513 | 11 |
| vector | 0.318 | 0.545 | 0.591 | 0.773 | 0.752 | 0.643 | 11 |
| hybrid | 0.318 | 0.455 | 0.500 | 0.636 | 0.708 | 0.574 | 11 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.318 | 0.500 | 0.864 | 0.864 | 0.532 | 0.588 | 11 |
| vector | 0.682 | 0.773 | 0.864 | 1.000 | 0.790 | 0.822 | 11 |
| hybrid | 0.409 | 0.864 | 0.864 | 1.000 | 0.682 | 0.743 | 11 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.111 | 0.222 | 0.333 | 0.500 | 0.214 | 0.281 | 18 |
| vector | 0.389 | 0.556 | 0.778 | 0.889 | 0.521 | 0.609 | 18 |
| hybrid | 0.111 | 0.444 | 0.667 | 0.833 | 0.325 | 0.447 | 18 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| keyword | 0.476 [0.355, 0.597] | 0.356 [0.257, 0.466] |
| vector | 0.790 [0.694, 0.879] | 0.633 [0.539, 0.730] |
| hybrid | 0.629 [0.516, 0.742] | 0.474 [0.381, 0.570] |

## Paired comparisons

Per question, A against B on the same questions: wins / losses / ties, and the difference of the means (A minus B) with its paired 95% interval. **Supported** means the interval excludes 0; otherwise the difference may be chance on this set.

| A | B | n | Recall@5 W/L/T | Recall@5 difference | MRR W/L/T | MRR difference |
|---|---|---|---|---|---|---|
| keyword | vector | 62 | 5/24/33 | -0.315 [-0.468, -0.169] **supported** | 10/35/17 | -0.277 [-0.401, -0.154] **supported** |
| keyword | hybrid | 62 | 2/11/49 | -0.153 [-0.258, -0.056] **supported** | 3/28/31 | -0.118 [-0.185, -0.053] **supported** |
| vector | hybrid | 62 | 13/3/46 | +0.161 [+0.048, +0.274] **supported** | 25/13/24 | +0.159 [+0.064, +0.260] **supported** |

Statistics recomputed from `per_question.jsonl` after the run, without new searches or API calls: `uv run northwind-knowledge report results/retrieval/2026-11-09T144751Z_dev_368dbd8 results/retrieval/2026-11-09T145121Z_dev_368dbd8 results/retrieval/2026-11-09T145134Z_dev_368dbd8 results/retrieval/2026-11-09T145150Z_dev_368dbd8`.

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| keyword | 3.9 | 8.7 | 20.2 |
| vector | 5.4 | 8.1 | 9.1 |
| hybrid | 5.9 | 9.0 | 10.4 |

## Configurations

- name: keyword, method: keyword, profile: sections-2000-ctx, context_header: True, max_chars: 2000
- name: vector, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536
- name: hybrid, method: hybrid, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536, rrf_k: 60, candidates: 50
