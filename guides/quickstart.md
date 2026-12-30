# Quickstart

You need Python 3.10 or newer, an Adaption API key and a data file (`.csv`, `.jsonl` or `.json`, and `.parquet` if you install with `".[sdk,parquet]"`).

## 1. Install

```bash
git clone https://github.com/A1VARA5/adaption-devkit.git
cd adaption-devkit
pip install -e ".[sdk]"
```

Set the key. On macOS and Linux:

```bash
export ADAPTION_API_KEY="your-key"
```

In PowerShell:

```powershell
$env:ADAPTION_API_KEY = "your-key"
```

Or put `ADAPTION_API_KEY=your-key` in a file called `.env` in the folder you work in, and make sure git ignores it. Then:

```bash
adaption-kit doctor
```

## 2. Check the file, free

```bash
adaption-kit lint data.csv --test test.csv
```

Without column names it guesses and tells you the guess. Fix every FAIL. Read every WARN.

## 3. Upload

```bash
adaption-kit upload data.csv --prompt question --completion answer
```

This is job 1. Uploading is free. If your rows are ready and you only want to train, add `--raw` and go to step 6.

## 4. Try 200 rows

```bash
adaption-kit run 1 --prompt question --completion answer --pilot
adaption-kit wait
adaption-kit fetch --out pilot.jsonl
```

It shows the price and waits for your yes. Then see what it did to your answers:

```bash
adaption-kit compare pilot.jsonl --out read-these.csv
```

Read the rows it picked and 20 others. The quality score is Adaption grading its own rewrite, so your own eyes count for more.

## 5. Run everything

The same command without `--pilot`. That's job 3. Change one setting at a time, or you won't know what helped.

```bash
adaption-kit wait
```

## 6. Train

```bash
adaption-kit train 3
adaption-kit wait
adaption-kit fetch
```

`3` is the job whose rows you want to train on. Job 2 was only the 200 row test. `adaption-kit jobs` shows the list.

The win rate says how often the trained model's answers were preferred over the same model without training. Test both on your own questions that were never in the training file.

## If something breaks

- You closed the window, or the internet died: `adaption-kit wait` carries on. Don't start the job again.
- It says "unclear": the line dropped during a launch. `adaption-kit wait` checks whether the job exists.
- It says you already sent exactly this: it's right. Add `--again` only if you want to pay again.

More in [things that go wrong](./gotchas.md).
