# What has been checked, and how

Last checked: 31 December 2026, with `adaption` 0.21.0.

| Part | How it was checked | Not checked |
|---|---|---|
| `lint`, `suggest`, `verify`, `decontaminate`, `convert`, `card`, `doctor` | tests, `lint` also on 28,391 real rows with 50 planted copies, CSV reading on 157 real files | `verify` on a big real set |
| `compare` | tests, and 24 finished files from public projects, and the flagged labels were read one by one | more files made with settings we know. So far it's one, with 20 rows |
| `upload`, `estimate`, `run`, `jobs`, `wait`, `fetch` | real SDK against a pretend server in `tests/fake_adaption.py`: dropped lines, wrong keys, no credits, failed runs, crashes. And one paid run on the real service, 20 rows for 1 credit | a big paid run, and one that fails on the real service |
| `train` | the same pretend server | a paid training run on the real service |
| `publish`, `cover` | the code around them, with the upload replaced | a real push to Hugging Face or Kaggle |

The pretend server answers the way the docs and SDK say Adaption does. If Adaption behaves differently, these tests can't see it.

CI also runs the tests every Monday with the newest SDK, so a breaking change shows up there first.

## Known gaps

- `verify` can't run tests that need pytest itself, such as fixtures. It says it could not check them. Text after the answer can also make it unsure.
- `verify --kind code` is not a sandbox, and code that wants to cheat can.
- `compare` finds changed numbers, labels, JSON and links, and answers that turned into something else, such as a list of options. Not changed facts.

## Not known

- Whether Adaption removes rows with the same prompt and different context. Its docs say two different things.
- Whether three identical launches without a key are charged three times.
- Whether the `publish_dataset` tool works. The API docs still say publishing returns 501.
