"""Cross-import comparison must never change the frozen release checks."""
import hashlib
import json

import pytest

from experiments.snapshot_replay import compare_results, snapshot_digest


def test_import_requires_opt_in(tmp_path):
    db = tmp_path / "test.db"
    db.write_bytes(b"new import")
    actual = hashlib.sha256(db.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="Snapshot changed"):
        snapshot_digest(db, "archived", False)
    assert snapshot_digest(db, actual, False) == actual
    assert snapshot_digest(db, "archived", True) == actual


@pytest.mark.parametrize("field", ["snapshot", "snapshot_sha256"])
def test_compare_import_only_excludes_snapshot(tmp_path, field):
    archive = tmp_path / "frozen.json"
    doc = {field: "archived", "pairs": [{"sample": "a", "result": "b"}]}
    original = json.dumps(doc).encode()
    archive.write_bytes(original)
    doc[field] = "local"
    compare_results(json.dumps(doc).encode(), archive, field, "archived")
    with pytest.raises(ValueError, match="reference"):
        compare_results(json.dumps(doc).encode(), archive, field, "wrong")
    doc["pairs"][0]["result"] = "changed"
    with pytest.raises(ValueError, match=r"pairs\[0\]"):
        compare_results(json.dumps(doc).encode(), archive, field, "archived")
    assert archive.read_bytes() == original
