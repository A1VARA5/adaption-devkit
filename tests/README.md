# Tests

```bash
pip install -e ".[dev,sdk,parquet,verify]"
pytest
```

They don't need a key and don't spend anything. `fake_adaption.py` is a pretend Adaption server, and it answers the way the docs and the SDK say the real one does. If the real one does something else, these tests can't see it. [MAINTENANCE.md](../MAINTENANCE.md) says what was checked and what wasn't.
