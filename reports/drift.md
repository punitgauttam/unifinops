# Feature drift check (PSI, SYNTHETIC batches)

Method: PSI, 10 training-decile bins, alert above 0.2. Shifted batch: 60% new vendors (onboarded 1-60 days ago), amounts x1.8.

| Feature | Control PSI | Shifted PSI |
|---|---|---|
| amount_usd | 0.015 | 0.8155 |
| days_since_vendor_onboarded | 0.0169 | 1.4999 |
| invoices_last_30d | 0.0136 | 0.0076 |
| po_match_ratio | 0.0049 | 0.0454 |
| is_duplicate | 0.001 | 0.0003 |

Control alert: False. Shifted alert: True (amount_usd, days_since_vendor_onboarded).
Detector check: PASS.
