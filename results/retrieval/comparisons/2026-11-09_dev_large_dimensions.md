# Retrieval comparison: dev split

- Command: `uv run northwind-knowledge compare results/retrieval/2026-11-09T144751Z_dev_368dbd8 results/retrieval/2026-11-09T145150Z_dev_368dbd8 results/retrieval/2026-11-09T145737Z_dev_fe5ff5a --out results/retrieval/comparisons/2026-11-09_dev_large_dimensions.md`
- Question set version 1 (sha256 `b844095f9b74`)
- Runs:
  - `2026-11-09T144751Z_dev_368dbd8`: commit `368dbd8f8931`, configurations keyword, vector, hybrid
  - `2026-11-09T145150Z_dev_368dbd8`: commit `368dbd8f8931`, configurations vector-large
  - `2026-11-09T145737Z_dev_fe5ff5a`: commit `fe5ff5a293b2`, configurations vector-large-1536

## Uncertainty (95% bootstrap intervals)

Questions resampled with replacement, 2000 resamples, seed 20261109. Mean [low, high].

| Configuration | Recall@5 | MRR |
|---|---|---|
| keyword | 0.476 [0.355, 0.597] | 0.356 [0.257, 0.466] |
| vector | 0.790 [0.694, 0.879] | 0.633 [0.539, 0.730] |
| hybrid | 0.629 [0.516, 0.742] | 0.474 [0.381, 0.570] |
| vector-large | 0.847 [0.766, 0.919] | 0.717 [0.631, 0.804] |
| vector-large-1536 | 0.831 [0.750, 0.903] | 0.715 [0.625, 0.804] |

## Paired comparisons

Per question, A against B on the same questions: wins / losses / ties, and the difference of the means (A minus B) with its paired 95% interval. **Supported** means the interval excludes 0; otherwise the difference may be chance on this set.

| A | B | n | Recall@5 W/L/T | Recall@5 difference | MRR W/L/T | MRR difference |
|---|---|---|---|---|---|---|
| keyword | vector | 62 | 5/24/33 | -0.315 [-0.468, -0.169] **supported** | 10/35/17 | -0.277 [-0.401, -0.154] **supported** |
| keyword | hybrid | 62 | 2/11/49 | -0.153 [-0.258, -0.056] **supported** | 3/28/31 | -0.118 [-0.185, -0.053] **supported** |
| keyword | vector-large | 62 | 4/27/31 | -0.371 [-0.508, -0.226] **supported** | 7/39/16 | -0.361 [-0.480, -0.241] **supported** |
| keyword | vector-large-1536 | 62 | 4/26/32 | -0.355 [-0.492, -0.218] **supported** | 7/37/18 | -0.359 [-0.479, -0.243] **supported** |
| vector | hybrid | 62 | 13/3/46 | +0.161 [+0.048, +0.274] **supported** | 25/13/24 | +0.159 [+0.064, +0.260] **supported** |
| vector | vector-large | 62 | 1/5/56 | -0.056 [-0.129, +0.016] | 7/21/34 | -0.084 [-0.152, -0.014] **supported** |
| vector | vector-large-1536 | 62 | 1/4/57 | -0.040 [-0.105, +0.024] | 8/20/34 | -0.083 [-0.159, -0.005] **supported** |
| hybrid | vector-large | 62 | 2/16/44 | -0.218 [-0.331, -0.105] **supported** | 8/35/19 | -0.243 [-0.343, -0.144] **supported** |
| hybrid | vector-large-1536 | 62 | 2/15/45 | -0.202 [-0.315, -0.089] **supported** | 8/33/21 | -0.241 [-0.349, -0.138] **supported** |
| vector-large | vector-large-1536 | 62 | 2/1/59 | +0.016 [-0.032, +0.081] | 5/5/52 | +0.001 [-0.040, +0.043] |
