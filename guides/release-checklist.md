# Releasing a dataset

Adaption's API docs still say its own publish call returns 501. Its newer tool list has a `publish_dataset` tool. I haven't tried that one, so these are the manual steps. (Checked 30 December 2026.)

## 1. Get the rows and read them

```bash
adaption-kit fetch 2 --out release/data.jsonl
adaption-kit lint release/data.jsonl --prompt question --completion answer
```

Use the column names in the downloaded file. They can differ from the ones you uploaded.

## 2. Write the card

```bash
adaption-kit card dataset --title "My dataset" --license cc-by-4.0 --summary "What it is" --out release
adaption-kit card kaggle --title "My dataset" --license "CC-BY-4.0" --kaggle-slug you/my-dataset --out release
```

The licence is the licence of your source data, not of this tool. If you don't know it, find out first.

If you give a quality score, say who measured it. Adaption's score compares the data before and after its own rewrite. It is not a test on unseen data.

## 3. Push

```bash
adaption-kit publish release --hf-repo you/my-dataset --kaggle-slug you/my-dataset
```

Both stay private until you change that on their sites. `publish` stops if it sees a file that usually holds a key, like `.env`. It can't see a key pasted inside your data.

## 4. Before you make it public

- [ ] You read 50 random rows. No names, emails, phone numbers or keys.
- [ ] You're allowed to share the source data.
- [ ] The card says where the data came from and what it's bad at.
- [ ] No test rows inside the training rows: `lint --test`.
- [ ] The page opens in a private browser window.
