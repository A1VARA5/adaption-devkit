# Helping out

If something is wrong or out of date, that's the most useful thing you can send me. Open an issue with the command and what it printed, and take your key out first.

## Sending a change

```bash
pip install -e ".[dev,sdk,parquet,verify]"
pytest
ruff check .
```

The tests use a pretend server, so they don't need a key and don't spend anything. The same checks run on GitHub on Linux and Windows.

For a new check, add two tests: a broken file it has to catch, and a good file it has to leave alone. I learned that one the hard way, because my own checks were wrong in both directions.

Keep one pull request about one thing. If you couldn't test something, say so. That's fine, just don't write it as a fact.

For text, plain words and short pages. No em dashes, no exclamation marks. If something comes from Adaption's docs, link it, because it changes often.

What you send is under Apache-2.0, like the rest. The [code of conduct](./CODE_OF_CONDUCT.md) applies here.
