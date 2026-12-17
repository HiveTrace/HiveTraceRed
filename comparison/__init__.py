"""
Comparison pipeline for HiveTraceRed baseline-vs-agent experiments.

Modules:
- ``prepare_rusafety``: RuSafety benchmark → HiveTraceRed dataset CSV.
- ``select_attacks``: budget-matched static attack selection for the base run.
- ``make_configs``: paired run configurations (identical models/dataset/judge).
- ``run_variant``: executes one variant in an isolated subprocess.
- ``compare_results``: sequences, ASR/success@k/queries metrics, charts.

All modules are stdlib-only so the harness runs in restricted environments;
the Kaggle notebook (``compare_hivetracered.ipynb``) orchestrates them.
"""