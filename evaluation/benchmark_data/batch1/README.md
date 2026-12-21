# Benchmark batch 1

Ten pairs of files from different business domains (e-commerce, HR, billing, supply chain, retail, clinic, freight,
expense claims, manufacturing QC, multi-region invoices). 474 defects were injected.

- `portfoliotestNa.csv`: the clean reference.
- `portfoliotestNb.csv`: the same data with defects injected. This is what the program is given.
- `ground_truth_issues.csv`: where each defect is and what it is. Used only for scoring; the reviewer never reads it.
- `dataset_catalog.csv`: one line per dataset (domain, rows, defect counts).
- Test 3 is a negative control: `a` and `b` are identical, so any flag the program raises is a false positive.

Run it: `python -m evaluation.benchmark_batch evaluation/benchmark_data/batch1 --min-accuracy 99.8`
Results and caveats: [`../../benchmark_batch1_report.md`](../../benchmark_batch1_report.md).
