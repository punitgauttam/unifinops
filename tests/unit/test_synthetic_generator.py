from ml.generate_data import generate_rows


def test_synthetic_generator_is_deterministic() -> None:
    assert generate_rows(seed=42, count=30) == generate_rows(seed=42, count=30)


def test_synthetic_generator_marks_synthetic_ids_and_anomalies() -> None:
    rows = generate_rows(seed=42, count=100)
    assert len(rows) == 100
    assert all(str(row["transaction_id"]).startswith("SYN-TXN-") for row in rows)
    assert any(row["is_anomaly"] == "true" for row in rows)
