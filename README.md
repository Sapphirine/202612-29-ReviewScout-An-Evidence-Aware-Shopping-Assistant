# ReviewScout

**Comparing Ranking Strategies in an LLM-Assisted Shopping System**  
Kexuan Liu, Weihao Lin, and Zihan Chen · Columbia University

## [Try ReviewScout online](https://reviewscout-kexuanl.streamlit.app/)

If the app is asleep, select **Yes, get this app back up!** and allow a few minutes for the catalog to load.

Enter these messages one at a time in the same conversation.

1. `I want to find a quiet keyboard under $100.`
2. `Lower my budget to $20.`

Check **Current search** to see how the budget changes while the preference for quiet typing stays in place. Product cards show historical prices.

## Reproducing the paper

This submission contains the application source, experiment code, saved rankings, AI judgments, and timing records used in the paper. You can reproduce the core evaluation metrics offline from saved predictions and judgments. Training models, generating new predictions and launching the application locally require external assets (Section 4).

## Repository at a glance

| Directory | Where to start |
| --- | --- |
| [app/](app/) | Final Streamlit application. The deployed ranking modules are kept together with the UI. |
| [src/](src/) | Data pipeline, collaborative filtering, hybrid ranking, review search and the local interface used for experiments. |
| [experiments/](experiments/) | Paper metrics, historical and application checks, shopping results and provenance. |
| [tests/](tests/) | Contract tests, fixtures and support modules. Component tests remain beside their implementation. |

The application and experimental implementations differ. Use the root runner for paper results. The [original audit](experiments/provenance/original_history_and_system_audit.json) records pre-migration hashes. Only path changes in common.py, history.py, models.py, offline.py, ui.py required new hashes in the active experiment audit. Archived result tables and judgments retain their original bytes. Historical reports can mention the original paths.

## 1. Check the reported results

Clone the repository or extract the ZIP. Open a terminal in the directory containing `run.py` and `requirements.txt`. Use Python 3.10–3.12. Keep the original directory names and file contents intact. On Windows, extract the archive to a short path such as `C:\ReviewScout` to avoid path length issues.

```bash
python -X utf8 run.py
```

This check uses only the Python standard library. It verifies 46 SHA-256 hashes, prints the saved historical metrics, and recomputes shopping hits and citation support from the archived rankings and judgments. It also counts distinct excerpt texts and identifies changes in request coverage.

### Recompute metrics from the saved outputs

Create a virtual environment with **one** of the following command sequences. The commands use the environment's Python directly, so activation is optional.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -X utf8 -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 run.py rescore
```

**macOS or Linux**

```bash
python3 -m venv .venv
.venv/bin/python -X utf8 -m pip install -r requirements.txt
.venv/bin/python -X utf8 run.py rescore
```

Use the Python executable on your PATH. On macOS or Linux, substitute python3 for python in the quick check if necessary. The root [requirements.txt](requirements.txt) lists the packages for rescoring. Once installed, the checks run offline without an API key, GPU, Spark installation, or model weights. Leave Python assertions enabled.

A successful run ends with:

```text
Recomputed core results agree with the archived reports.
```

[run.py](run.py) runs four scripts in a temporary directory to preserve the submitted evidence.

| Script | What it checks or recomputes |
| --- | --- |
| [verify.py](experiments/history_and_system/verify.py) | Historical recall and nDCG from saved top-ten lists and targets, user averages, fallback behavior, dialogue checks, feedback counts, and latency summaries |
| [score_shopping.py](src/review_search/score_shopping.py) | Shopping metrics, candidate coverage, paired bootstrap differences, popularity ties, and grading sensitivity |
| [model_fix_score.py](src/review_search/model_fix_score.py) | Before-and-after results for the model-token filter using the earlier joint assessment |
| [scene_score.py](src/review_search/scene_score.py) | Product hits, citation support, request coverage, and acceptance criteria for the two-aspect test |

The runner compares selected recomputed tables and report fields with their archived values. Temporary outputs are discarded. The check reuses the recorded predictions and AI judgments. It does not repeat training, generate new judgments, call a live LLM, or measure performance on your computer.

## 2. Compare the output with the paper

### Historical recommendation — Tables IV and V

The test set contains 1,363 users and 1,398 user–category pairs. Scores are averaged over categories within each user, then over users.

| Method | Recall@10 | nDCG@10 |
| --- | ---: | ---: |
| Popularity | 0.2408 | 0.1316 |
| Item-KNN | 0.2202 | 0.1161 |
| Explicit ALS | 0.1429 | 0.0716 |

Inspect [episodes.csv](experiments/history_and_system/episodes.csv) for target IDs and ranked lists. [history.csv](experiments/history_and_system/history.csv) contains the user averages by history length, and [activation.csv](experiments/history_and_system/activation.csv) records fallback counts.

### Anonymous shopping — Tables VI and VII

The main comparison uses 24 scenarios out of 48 requests. The other 16 named-product and eight infeasible requests test filtering and abstention. A hit requires at least one grade-2 result in the top three.

| Method | Hits / 24 | Precision@3 | Pooled nDCG@3 |
| --- | ---: | ---: | ---: |
| M0 · Constrained popularity | 8 | 0.1111 | 0.1977 |
| M1 · Product BM25 | 24 | 0.4722 | 0.8911 |
| M2 · Lexical fusion | 17 | 0.3194 | 0.5653 |
| M3 · Semantic fusion | 18 | 0.3333 | 0.5295 |

For a single request, match the codes in [rankings.csv](experiments/shopping/rankings.csv) to [labels.csv](experiments/shopping/labels.csv). Compare the resulting grades with [per_request.csv](experiments/shopping/per_request.csv). The [protocol](experiments/shopping/protocol.json) defines the methods and scoring rules.

For the matched comparison in Table VII, compare `positive_ge3` with `mapped_ge3` in [coverage.csv](experiments/shopping/coverage.csv). Both rows use the same 19 requests. Restricting the pool to products rated during training reduces M1 hits from 19 to 10. M0 retains six hits.

### Review evidence — Table IX

This separate test uses 12 requests about quiet typing and 12 about call microphones. The denominator for support is the number of displayed excerpts. The coverage column counts requests with at least one supporting excerpt.

| Method | Supportive / displayed | Distinct texts | Coverage / 24 |
| --- | ---: | ---: | ---: |
| Lexical | 23/72 | 19 | 19 |
| Semantic | 15/72 | 16 | 13 |
| Filtered semantic | 26/32 | 5 | 14 |

Filtering gave six requests supporting evidence and removed it from five. In the [evaluation records](src/review_search/blind/scene_acceptance/), `private.json` maps each method to anonymous card and citation IDs. The `batch*.json` files contain the texts, and `judge*.json` contains the judgments. Repeated displays count separately in the support rate.

### Other tables and figures

| Paper location | Files to inspect |
| --- | --- |
| Tables I–II and Fig. 1 · Data and concentration | [Data inventory](src/data/audit/summary.json), [joint coverage](src/data/supplement/audit/joint_coverage.csv), [training summary](experiments/history_and_system/training.json), [curve data](experiments/history_and_system/catalog_curve.csv) |
| Table III and Fig. 4 · Ranking methods and contrasts | [Ranking replay](src/review_search/shopping_benchmark.py), [paired differences](experiments/shopping/paired.csv) |
| Table VIII · Model-token ablation | [Filter report](src/review_search/blind/model_fix_run/report.json). This experiment uses earlier labels, separate from Table VI. |
| Table X · Development reranker | [Configuration summary](src/hybrid/results/query_summary.json), [per-query runs](src/hybrid/results/query_runs.json) |
| Table XI · Offline service and Streamlit latency | [Latency](experiments/history_and_system/latency.csv), [service trials](experiments/history_and_system/service_trials.csv), [AppTest trials](experiments/history_and_system/ui_trials.csv) |
| Dialogue and feedback | [Dialogue audit](experiments/history_and_system/dialogue_audit.csv), [model retention](experiments/history_and_system/model_turns.csv), [feedback](experiments/history_and_system/feedback_summary.csv) |

## 3. Project structure

Paths are relative to the repository root. Run `python -X utf8 run.py paths` for the component paths and dependency files.

| Directory | Contents |
| --- | --- |
| [src/data/pipeline](src/data/pipeline/) | Amazon Electronics data acquisition, PySpark preprocessing, validation, and tests |
| [src/collaborative](src/collaborative/) | Popularity and ALS implementation, historical evaluation, and tests |
| [src/hybrid](src/hybrid/) | Item-KNN, hybrid retrieval, product reranking, and development experiments |
| [src/review_search](src/review_search/) | Review retrieval, model-token filtering, evidence rules, and shopping benchmarks |
| [src/interface](src/interface/) | Local integration code and regression tests used by the evaluation pipeline |
| [app](app/) | Final Streamlit application and serving code used for the application checks |
| [experiments/history_and_system](experiments/history_and_system/) | Historical, dialogue, feedback, and timing scripts and outputs |
| [experiments/shopping](experiments/shopping/) | Frozen queries, ranked lists, labels, and shopping metrics |
| [Shared contracts](tests/support/shared/) and [tests](tests/) | Shared contracts, fixtures, and tests |

### Contract tests

Install the test dependency with python -m pip install -r requirements-dev.txt and run python -m pytest -q from the repository root. This checks the shared interface using synthetic fixtures. The component suites have separate dependencies and are outside this test target.

## 4. Running the application or generating new predictions

**These steps require assets outside this source submission.** The archive omits raw data, processed Parquet files, fitted factors, retrieval indexes, review vectors, and pretrained model weights. Installing Python packages alone will not launch the full application.

For a full rebuild, use separate environments for the components. The data pipeline uses Spark 3.5 and the ALS build uses Spark 4 with JDK 17. See the [data](src/data/pipeline/requirements-pipeline.txt), [ALS](src/collaborative/requirements-training.txt), [hybrid](src/hybrid/requirements-dev.txt), and [review retrieval](src/review_search/requirements.txt) dependency files. The [model list](src/hybrid/models/models.json) records the MiniLM repositories and revisions.

To launch the app, restore the matching cloud release under [app](app/), including the Electronics catalog, the `b-reviewed-20261210-v1` and `b-hybrid-20261210-v1` artifacts, local model directories, and review index. In a separate application environment, run the following from the submission root.

```bash
cd app
python -X utf8 -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

The optional OpenRouter integration reads `OPENROUTER_API_KEY` from the environment. The paper's evaluation used offline routing and fixed queries. The reported scores do not measure live LLM parsing or generation quality.

For GitHub submissions, include both hidden files at the repository root. The .gitattributes file preserves the exact bytes in the source and experiment directories across operating systems. The .gitignore file excludes local environments, credentials and large runtime files.

If a hash check fails, extract a fresh copy of the ZIP before retrying. Changing CSV line endings or saving files from a spreadsheet editor can change their hashes.
