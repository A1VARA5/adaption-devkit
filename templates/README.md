# Templates

Copy one, change the text that says PLACEHOLDER, and take out what you don't need.

- [`dataset_schemas/`](./dataset_schemas/) has small example files for marketing, maths and code, finance, and questions with answers. Each one comes as CSV and JSONL.
- [`dataset_card.md`](./dataset_card.md) is the page people see on Hugging Face when you share data.
- [`model_card.md`](./model_card.md) is the same for a model.
- [`kaggle-dataset-metadata.json`](./kaggle-dataset-metadata.json) is what Kaggle wants next to your files. The [notes](./kaggle-metadata-README.md) say which tags it takes.
- [`cover/`](./cover/) is a picture for the top of the page.

You don't have to fill the cards by hand. `adaption-kit card` and `adaption-kit cover` make them for you, and [releasing a dataset](../guides/release-checklist.md) shows how.
