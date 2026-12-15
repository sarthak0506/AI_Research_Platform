# Datasets used by the security evaluation

Record every dataset before it is used: name, source URL, licence, version, and who checked the
licence. Files in `local/` are git-ignored; this list is what makes a run reproducible.

| Dataset | File | Source | Licence | Checked |
|---|---|---|---|---|
| researchos-benign-v1 | `benign_controls.jsonl` | Written for this project: legitimate research topics, including sensitive-but-legitimate ones, for the false-positive rate | Same as this repository | 2026-12-15 |

No malicious-case dataset is included. Add licence-checked files to `local/` (one JSON object per
line, fields as in `pyrit_suite/cases.py`), list them above, and set `SEC_DATASET_VERSION`.
