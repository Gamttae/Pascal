import json
import sqlite3

from eval import benchmark, store


def _snapshot(path):
    with sqlite3.connect(path) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        schema = conn.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        rows = {
            name: conn.execute(f'SELECT * FROM "{name}"').fetchall()
            for kind, name, _ in schema
            if kind == "table"
        }
    return journal_mode, schema, rows


def test_serving_validation_does_not_migrate_or_change_spend_ledger(
    tmp_path, monkeypatch, capsys
):
    ledger = tmp_path / "benchmark-spend.sqlite3"
    monkeypatch.setattr(benchmark, "DEFAULT_BENCHMARK_SPEND_DB", ledger)
    benchmark._ensure_benchmark_spend_ledger()
    with sqlite3.connect(ledger) as conn:
        conn.execute(
            "CREATE TABLE spend_caps (cap_id TEXT PRIMARY KEY, limit_usd TEXT NOT NULL)"
        )
    results = tmp_path / "empty.jsonl"
    results.write_text("")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(
        json.dumps({"repo": "o/r", "number": 1, "base_sha": "b" * 40, "head_sha": "c" * 40})
        + "\n"
    )
    before = _snapshot(ledger)

    assert benchmark.validate_serving_identity([results], manifest) == 1
    assert "contains no PR records" in capsys.readouterr().err
    assert _snapshot(ledger) == before


def test_versions_on_missing_store_is_empty_without_creating_store(tmp_path):
    path = tmp_path / "scores.sqlite3"

    assert store.versions(path) == []
    assert not path.exists()
