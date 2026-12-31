"""Compare a local import against a frozen replay without replacing its provenance."""
import hashlib
import json


def snapshot_digest(path, expected, compare_local):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected and not compare_local:
        raise ValueError("Snapshot changed. Use --compare-local to compare replay results separately.")
    return actual


def compare_results(payload, archive, field, expected):
    local = json.loads(payload)
    frozen = json.loads(archive.read_bytes())
    actual = local.pop(field)
    if frozen.pop(field) != expected:
        raise ValueError("Archive snapshot does not match the reference")
    if local != frozen:
        for key in sorted(local.keys() | frozen.keys()):
            if key not in local or key not in frozen or local[key] != frozen[key]:
                if isinstance(local.get(key), list) and isinstance(frozen.get(key), list):
                    for i, (a, b) in enumerate(zip(local[key], frozen[key])):
                        if a != b:
                            raise ValueError(f"Replay differs at {key}[{i}]")
                raise ValueError(f"Replay differs at {key}")
    print(f"Replay matched except snapshot identity: local={actual}, reference={expected}")
