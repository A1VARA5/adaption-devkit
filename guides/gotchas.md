# Things that go wrong

Checked 30 December 2026 against SDK 0.21.0 and Adaption's docs. Found something that changed? Open an issue.

## Paying

**You paid twice for one run.** The SDK resends a failed request up to two more times, and a launch can fail on your side after it worked on theirs. In your own code, use `client.with_options(max_retries=0)` for launches. For `adapt`, also put an `idempotency_key` inside `job_specification`: the same key returns the first run. `adaption-kit run` does both.

**You resent a training launch with the same key and got a second run.** For training, the docs say the key only matches while that run is in progress. After an unclear answer, look with `client.autoscientist.list(dataset_id=...)` first. `adaption-kit wait` does that.

**It cost more than you thought.** Ask for the price first. `adaption-kit run` and `train` always do. The Python SDK has no price option for training, so the tool gets it from Adaption's MCP server.

## Data

**The file is rejected because there is no prompt column.** The API needs a `prompt` column, or `chat`. Only the web app can write prompts for bare answers.

**Rows are missing afterwards.** Adaption always removes duplicates, and you can't turn that off. The docs say "exact duplicate rows" in one place and "duplicate prompts" in another. So if your prompt is the same in many rows and only the context changes, run a 200 row pilot and count what comes back.

**The model says "N/A".** So did your training data. `lint` counts filler answers.

**The test score looks too good.** Check for test questions in the training file: `adaption-kit lint train.csv --test test.csv`. If your rows come in groups, such as rewrites of one message, keep a whole group on one side. `lint` also warns when a mark or a word gives the label away.

**The score is fine but one language is bad.** Look at that language alone. If all its training rows have the same answer, the model learned the language. `lint` warns about it when there's a column for it.

**The first column isn't found, or text shows `â€™`.** The first is a hidden mark that Excel adds. This tool reads past it. The second is text that was opened with the wrong encoding. Export it again as UTF-8, because fixing it later is guesswork.

**`chat` is refused.** It can't be mixed with `prompt`, `completion` or `context`.

## Results

**It says succeeded but there is no score.** The score is a separate job and comes later. `adaption-kit wait` waits for both.

**The wait ended, but the job had failed.** `wait_for_completion` in the SDK returns on failure too. Check that the status is `succeeded`. `adaption-kit wait` prints the reason and returns an error code.

**The score went up and the data got worse.** The score is Adaption grading its own rewrite. Labels, codes and numbers can change on the way, and I found all three in public files. Run `adaption-kit compare` on what you downloaded, before you train.

**Win rate 72%, but your own test says no.** Win rate compares the trained model with the same model before training. It is not accuracy. You can't compare it between different base models.

**The model file won't open.** Models come packed with zstd, even when the name says `.tgz`. `adaption-kit fetch` unpacks them. On Python older than 3.14 it needs `pip install zstandard`.

**You changed five settings and don't know which one helped.** One at a time, on 200 rows.

## Publishing

**Nobody can see your Kaggle dataset.** New ones are private. Change it on Kaggle, then open the page in a private window.

**Kaggle refuses your tags.** It only takes tags from its own list.
