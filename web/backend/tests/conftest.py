"""Real-data checks opt into required roots; pure unit tests need no dataset."""

from pathlib import Path

import pytest

from CLPainter.web.backend.app._config.settings import settings


def required_directory(path: str, kind: str) -> Path:
    root = Path(path)
    if not root.is_dir():
        pytest.fail(f"Required {kind} test data directory is missing: {root}", pytrace=False)
    return root


@pytest.fixture(scope="session")
def require_curated_data() -> Path:
    return required_directory(settings.CACHE_DUMP_DIR, "curated")


@pytest.fixture(scope="session")
def require_raw_data() -> Path:
    return required_directory(settings.DATA_DIR, "raw")


@pytest.fixture
def replay_source(tmp_path):
    """Materialize a versioned raw window, never consulting a rolling service cache."""
    import json
    import pickle

    def load(code, frequency, as_of, *, start=None):
        fixture = Path(__file__).parent / "fixtures" / "segment_replay" / (code + ".jsonl")
        rows = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
        rows = [r for r in rows if (start is None or r[0] >= start) and r[0][:len(as_of)] <= as_of]
        assert rows and rows[-1][0][:len(as_of)] == as_of
        if start is not None:
            assert rows[0][0] == start
            rows[0][-1] = 0.0  # The rolling feed resets the first bar's percentage change.
        path = tmp_path / as_of.replace(':', '-') / f"freq={frequency}/market=cn/asset_class=stock/{code}.pkl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pickle.dumps(rows))
        return path

    return load
