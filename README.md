# adaption-devkit

[![CI](https://github.com/A1VARA5/adaption-devkit/actions/workflows/ci.yml/badge.svg)](https://github.com/A1VARA5/adaption-devkit/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](./LICENSE)

A command line tool for [Adaption](https://docs.adaptionlabs.ai/). It shows you the price before you pay, starts a job once, and tells you what the rewrite did to your data before you train on it.

It's a community project, so it's not official and not connected to Adaption Labs.

## Why I made it

I kept finding the same problems, in my own scripts and then in other people's public projects. A script can start a paid job twice if the line drops. It waits for hours and only then saves the ID, so if you close the window the ID is gone. It downloads a failed job as if it worked. So I put the checks in one place.

The newest one is the one I'd use first. It compares your old answers with the rewritten ones:

```
$ adaption-kit compare better.jsonl --out read-these.csv
[PASS] compared 'original_completion' with 'enhanced_completion' in 160 of 160 rows
[PASS] the new answer is 0.7 times as long as the old one (middle row)
[WARN] 6 of 160 answers lost a number. First one: row 16: lost 75
[PASS] 6 of 160 rows are worth reading, saved in read-these.csv
```

That's a real lab safety file from a public project. Row 16 said to fill waste bottles only to the 75% mark, and the rewrite made it "leave space at the top". The rest of what I found is in [what I learned](./guides/what-i-learned.md).

## What else it does

It asks before it spends. You see the price, and before training also your balance and how many rows can be used. Nothing starts until you say yes.

It sends a paid launch once. The Adaption SDK tries again when a request fails, up to two more times, and for a paid job that's a gamble. If the line drops, `adaption-kit wait` finds out what happened, and it never pays more than you agreed to.

It remembers your jobs. Each one is saved in `.adaption/jobs` before the request leaves your computer, so you can close the laptop and type `adaption-kit wait` tomorrow.

It tells you why something failed and returns an error code, so a script stops there.

And it checks your file before you upload it. On my own data `lint` found 40 of 1,000 test messages that were almost the same as training messages, and my first check had missed them. If your answers are labels, it also warns when something gives the label away, like a mark at the end of every scam, or a language that only ever has one answer. I [tried both on purpose](./guides/what-i-learned.md#if-the-score-jumps-look-for-a-leak): one model got 100% on the test and 46% on new messages.

## Install

It isn't on PyPI, so install it from here. You need Python 3.10 or newer.

```bash
git clone https://github.com/A1VARA5/adaption-devkit.git
cd adaption-devkit
pip install -e ".[sdk]"
```

Put your key in the environment as `ADAPTION_API_KEY`, or in a `.env` file in the folder you work in. Then run `adaption-kit doctor`.

No key yet? The [examples](./examples/README.md) are free and don't need one.

## From a file to a model

```bash
adaption-kit lint data.csv --test test.csv      # free, stays on your computer
adaption-kit upload data.csv --prompt question --completion answer   # job 1
adaption-kit run 1 --prompt question --completion answer --pilot     # job 2, 200 rows, asks first
adaption-kit wait 2
adaption-kit fetch 2 --out better.jsonl
adaption-kit compare better.jsonl               # what changed, then read 20 rows yourself
adaption-kit train 2                            # job 3, asks first
adaption-kit wait 3
adaption-kit fetch 3
```

In a script, use `--max-credits 50` instead of answering the question. It stops if the price is higher or there is no price.

## Commands

| Command | What it does | Costs credits |
|---|---|---|
| `lint` | checks a data file | no |
| `suggest` | guesses which column is the prompt and which is the answer | no |
| `upload` | sends a file and remembers its ID | no |
| `estimate` | asks for the price of a data run | no |
| `run` | improves the data | yes, asks first |
| `compare` | shows what a finished run did to your answers | no |
| `train` | trains a model | yes, asks first |
| `jobs` | lists what you started from this folder | no |
| `wait` | follows a job, also after a crash | only if the launch never arrived. Then it starts it, for the price you agreed to |
| `fetch` | downloads the rows or the model | no |
| `verify` | checks maths answers against a column of right answers, or runs code against its tests | no |
| `decontaminate` | removes training rows that are also in a benchmark | no |
| `convert` | CSV, JSONL and Parquet | no |
| `card`, `cover`, `publish` | make a dataset card and push a folder to Hugging Face or Kaggle | no |
| `doctor` | checks your setup | no |

`verify --kind code` runs the code from your dataset on your computer. Only use it on data you trust.

## What it can't do

- It doesn't know if your data is good. It finds the mistakes I taught it.
- It finds copies with the same words, but not the same question asked in new words. And `compare` can't see a wrong fact that's written well.
- I did one small paid run with it: `upload`, `run`, `wait`, `fetch` and `compare` on 20 rows. `train` I only tested with the real SDK against a pretend server. [MAINTENANCE.md](./MAINTENANCE.md) says what was checked and how.

## More

[What I learned](./guides/what-i-learned.md), [quickstart](./guides/quickstart.md), [things that go wrong](./guides/gotchas.md), [which column is what](./guides/column-mapping.md), [settings](./guides/recipes-and-controls.md), [what the words mean](./GLOSSARY.md), [releasing a dataset](./guides/release-checklist.md), [changes](./CHANGELOG.md).

If a coding agent does the typing for you, point it at [AGENTS.md](./AGENTS.md), so it asks you before it spends.

Found something wrong? Open an issue with the command and what it printed. Take your key out first.

Apache-2.0. Made by Aivaras Navardauskas ([A1VARA5](https://github.com/A1VARA5)).
