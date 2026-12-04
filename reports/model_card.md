# Model card: iforest-v1 (anomaly review signal)

**SYNTHETIC data only. A score is a review signal, not a finding of fraud or misconduct.**

## Intended use
Rank invoices for extra human attention in WF1 (one invoice) and WF3 (a fund's invoices). The Risk
agent reports the score; it never changes a workflow outcome, and no decision is automated on it.

## Not for
Accusing a vendor or employee; blocking payment; any use on real UC or personal data.

## Data
`data/synthetic/transactions.csv` (2000 labelled synthetic
transactions, seed 42, about 5% injected anomalies of four types). Training file SHA-256
`ff7ca6a1fc262b419af9a8f70b8e827466a6806c86ddc118d6ddca36ac2b8b27`; dataset manifest SHA-256 `cc6c4aa0a0acd231d3d74b899bbedcde73ba5bdb21554f68bc4183b15ccfde3b`.
Stratified held-out split: 1400 train / 600 test
(30 anomalies in test), seed 42.

## Model
scikit-learn IsolationForest {'n_estimators': 200, 'contamination': 0.05, 'max_samples': 256, 'random_state': 42}, unsupervised (labels unused in training).
Features: amount_usd, days_since_vendor_onboarded, invoices_last_30d, po_match_ratio, is_duplicate. Flag threshold 0.514105 (from the
contamination setting). scikit-learn 1.9.1. Git commit `63af2349938096b29c48debfa3445f0aa22b03a1`.
Artifact SHA-256 `c603ff178e0b95415ec7238124116493b06fadeb74416ef7802fe7b60452a2a7` (checked before loading).

## Results (held-out split)

| Method | Precision | Recall | F1 | Average precision | Recall by anomaly type |
|---|---|---|---|---|---|
| isolation forest | 0.9375 | 1.0 | 0.9677 | 1.0 | duplicate 6/6, po_mismatch 5/5, unusual_amount 7/7, vendor_frequency 12/12 |
| rule baseline | 1.0 | 1.0 | 1.0 | 1.0 | duplicate 6/6, po_mismatch 5/5, unusual_amount 7/7, vendor_frequency 12/12 |

The rule baseline uses the project's illustrative thresholds (`anomaly_rules` and the high-value
review amount in `config/policy_thresholds.yaml`). The synthetic anomalies were injected with
rule-shaped patterns, so the rule baseline is expected to do well here; the comparison shows what
the unsupervised model adds or misses, not real-world performance. PR curve: `reports/pr_curve.svg`.

## Limits
Synthetic, rule-shaped anomalies; small sample; no real fraud labels; features are simple. Drift is
checked with PSI (`make drift`). Retrain only on a new versioned dataset, as a new model version.
