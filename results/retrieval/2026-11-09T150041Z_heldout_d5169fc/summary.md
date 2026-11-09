# Retrieval evaluation: heldout split

- Run: 2026-11-09T15:00:41+00:00, commit `d5169fc4f820`
- Command: `uv run northwind-knowledge eval --split heldout --confirm-heldout --config keyword --config vector --config hybrid --config vector-large-1536`
- Question set: `evals/retrieval/questions.yaml` version 1 (sha256 `b844095f9b74`), reviewed by Mohammad Shamshiri on 2026-11-09
- **Authorship:** All questions and labels were AI-drafted and reviewed by Mohammad Shamshiri on 2026-11-09.
- How the questions were built: All questions and labels were AI-drafted, from the list of documents and sections; none were written by a person. Questions are phrased like customer chat messages (vague, wrong terms, typos, very short). The project author reviews and corrects every question and label; reviewed, reviewed_by and reviewed_on below record that review.
- Questions: 30 in this split; 26 scored, 4 unanswerable (excluded from the metrics)
- Knowledge base: 62 documents (sha256 `c5284abb33f4`)
- Query embeddings: text-embedding-3-large (1536 dimensions, OpenAIEmbeddings): 30 inputs in 1 call(s), 358 tokens reported
- Query embeddings: text-embedding-3-small (1536 dimensions, OpenAIEmbeddings): 30 inputs in 1 call(s), 358 tokens reported

## Overall

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.211 | 0.481 | 0.538 | 0.615 | 0.370 | 0.419 | 26 |
| vector | 0.596 | 0.769 | 0.846 | 0.904 | 0.753 | 0.770 | 26 |
| hybrid | 0.404 | 0.615 | 0.769 | 0.827 | 0.569 | 0.624 | 26 |
| vector-large-1536 | 0.462 | 0.692 | 0.827 | 0.865 | 0.640 | 0.679 | 26 |

## By category

### single_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.222 | 0.444 | 0.444 | 0.556 | 0.331 | 0.385 | 9 |
| vector | 0.778 | 0.889 | 0.889 | 1.000 | 0.852 | 0.887 | 9 |
| hybrid | 0.444 | 0.556 | 0.889 | 0.889 | 0.578 | 0.653 | 9 |
| vector-large-1536 | 0.667 | 0.778 | 1.000 | 1.000 | 0.778 | 0.833 | 9 |

### multi_document

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.125 | 0.375 | 0.500 | 0.500 | 0.417 | 0.373 | 4 |
| vector | 0.375 | 0.500 | 0.750 | 0.875 | 0.833 | 0.708 | 4 |
| hybrid | 0.125 | 0.250 | 0.500 | 0.875 | 0.479 | 0.520 | 4 |
| vector-large-1536 | 0.250 | 0.500 | 0.625 | 0.625 | 0.688 | 0.566 | 4 |

### identifier

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.600 | 0.800 | 0.800 | 1.000 | 0.687 | 0.758 | 5 |
| vector | 0.800 | 1.000 | 1.000 | 1.000 | 0.900 | 0.926 | 5 |
| hybrid | 0.800 | 1.000 | 1.000 | 1.000 | 0.867 | 0.900 | 5 |
| vector-large-1536 | 0.400 | 0.600 | 0.600 | 0.800 | 0.529 | 0.593 | 5 |

### paraphrase

| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |
|---|---|---|---|---|---|---|---|
| keyword | 0.000 | 0.375 | 0.500 | 0.500 | 0.192 | 0.269 | 8 |
| vector | 0.375 | 0.625 | 0.750 | 0.750 | 0.510 | 0.570 | 8 |
| hybrid | 0.250 | 0.625 | 0.625 | 0.625 | 0.417 | 0.470 | 8 |
| vector-large-1536 | 0.375 | 0.750 | 0.875 | 0.875 | 0.531 | 0.616 | 8 |

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| keyword | 0.538 [0.365, 0.731] | 0.370 [0.224, 0.521] |
| vector | 0.846 [0.712, 0.962] | 0.753 [0.615, 0.878] |
| hybrid | 0.769 [0.615, 0.904] | 0.569 [0.410, 0.721] |
| vector-large-1536 | 0.827 [0.692, 0.942] | 0.640 [0.489, 0.776] |

## Paired comparisons

Per question, A against B on the same questions: wins / losses / ties, and the difference of the means (A minus B) with its paired 95% interval. **Supported** means the interval excludes 0; otherwise the difference may be chance on this set.

| A | B | n | Recall@5 W/L/T | Recall@5 difference | MRR W/L/T | MRR difference |
|---|---|---|---|---|---|---|
| keyword | vector | 26 | 1/9/16 | -0.308 [-0.500, -0.115] **supported** | 2/16/8 | -0.384 [-0.547, -0.210] **supported** |
| keyword | hybrid | 26 | 0/6/20 | -0.231 [-0.385, -0.077] **supported** | 2/15/9 | -0.199 [-0.328, -0.064] **supported** |
| keyword | vector-large-1536 | 26 | 2/9/15 | -0.288 [-0.500, -0.058] **supported** | 6/15/5 | -0.271 [-0.448, -0.083] **supported** |
| vector | hybrid | 26 | 3/1/22 | +0.077 [-0.019, +0.192] | 12/1/13 | +0.185 [+0.067, +0.300] **supported** |
| vector | vector-large-1536 | 26 | 3/2/21 | +0.019 [-0.135, +0.173] | 7/4/15 | +0.113 [+0.014, +0.224] **supported** |
| hybrid | vector-large-1536 | 26 | 3/4/19 | -0.058 [-0.250, +0.135] | 6/10/10 | -0.072 [-0.230, +0.097] |

## Search latency (ms, excluding query embedding)

| Configuration | p50 | p95 | max |
|---|---|---|---|
| keyword | 4.1 | 6.0 | 21.8 |
| vector | 6.5 | 10.4 | 10.7 |
| hybrid | 7.4 | 11.4 | 12.0 |
| vector-large-1536 | 3.6 | 4.5 | 4.9 |

## Configurations

- name: keyword, method: keyword, profile: sections-2000-ctx, context_header: True, max_chars: 2000
- name: vector, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536
- name: hybrid, method: hybrid, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-small, dimensions: 1536, rrf_k: 60, candidates: 50
- name: vector-large-1536, method: vector, profile: sections-2000-ctx, context_header: True, max_chars: 2000, model: text-embedding-3-large, dimensions: 1536
