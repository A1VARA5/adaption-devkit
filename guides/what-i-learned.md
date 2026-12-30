# What I learned

Adaption takes your data, rewrites it to be better, and then trains a model on it. I've been building on it since June, and this is what I'd want somebody to tell me on day one. The numbers come from my own runs and from public projects, and I say which is which.

Checked on 30 December 2026. Adaption changes every week, so check the small stuff again.

## Read what comes back, because the rewrite changes facts too

I took 17 finished files that other teams have public on GitHub, 1,101 rewritten rows in total, and compared every old answer with the new one. Most rows were fine. But then you find things like these:

A lab safety set said to fill waste bottles only to the 75% mark, and after the rewrite it said to leave space at the top. In the same set a burn went under cold water for about 20 minutes before, and for at least ten minutes after. Nicer sentences, worse advice.

A set for sorting web addresses had 58 rows, and in 6 of them the answer flipped, so "phishing" became "legitimate" or the other way round. And in a set where the answer was JSON, a field that could only be a few fixed words got a new invented value in 29 of 30 rows, so any code that reads that field is broken.

I don't know what settings those teams used, and maybe some of them asked for shorter text. And some of the 59 answers that lost a number are fine without it. But you have to know which ones, so now there's a command for it:

```bash
adaption-kit compare better.jsonl --out read-these.csv
```

It's free and it runs on your computer. It finds lost labels, broken JSON, missing numbers and links that came from nowhere. It can't find a wrong fact that's written well, and it can be wrong itself, so still read 20 rows yourself.

If your answers are labels or codes, think twice before you let anything rewrite them. You can improve the prompts and train on your own answers.

## Your test score is probably too good

I made a small word counting model to check my scam data, and it had about 90% on the test. Then I took one source of messages out of the training and tested only on that source, one after another, and it fell to 64 to 67%. So it had learned how each source writes, and not only what a scam looks like.

If your data comes from a few places, keep one whole place for the test. That number is the one people will feel.

Copies are the other half of it. My check for exact copies found nothing, but when I looked for near copies, 40 of 1,000 test messages were in the training data with a word or a symbol changed. `adaption-kit lint train.csv --test test.csv` finds those.

## Small data for the right gap beats more data

The same checker called 43% of real UK messages a scam. Delivery texts, bank codes, the NHS, all of it. I added 122,000 messages and it only went to 40%. About 41,000 of them were real, and those were mostly from India, the UAE and Kenya.

Then I added 2,020 messages made for exactly that gap, and it went to 6.7%. To be sure, I also took out random rows instead, and that changed almost nothing. It's only 30 real messages in that test, and it catches fewer scams now, 82% and not 90%, so it isn't free. But I know where the gain came from.

Find what fails first, write it down, and only then make data for it.

## Generated rows need a check too

I had 8,880 rows generated for me, and 21% of the answers weren't valid JSON. I asked for safe examples and scams, and it made almost only scams: 43 safe ones in the whole QR code set. Make 50, count the labels, and then make the rest.

## Win rate isn't accuracy

A 72% win rate means a judge liked the trained model's answers more than the untrained one's 72% of the time. It doesn't say they're right. One team had exact answers to check against, and the one of their five adapters with the highest win rate came last, or shared last place, on accuracy.

So keep 50 questions of your own that you never train on, and run both models on them.

## Paying twice is easier than it looks

When a request fails, the Adaption SDK sends it again, up to two more times. That's fine for reading. For starting a paid job it's a gamble, because the first one may have worked and only the answer got lost. I looked at 24 public projects that start paid jobs and 16 of them send no key of their own that would stop a second run.

My own tool did the same until this version, so I'm not pointing fingers. Turn it off with `client.with_options(max_retries=0)`, save the ID before you wait, and after a dropped line look first and don't start again. Or use `adaption-kit run` and `train`, which do that.

## A finished wait isn't a finished job

The SDK's wait also ends when the job failed. About 14 of 29 public projects that wait go on without checking, and then they download whatever is there. Check for `succeeded`.

## Look at your errors before you look at your score

I tested an untrained model at home and it looked terrible. Then I saw that 194 of its 1,869 answers were errors from my own local server, and I had counted them as wrong answers. Without them it was much better than I wrote down. Count the errors on their own line.

## What this tool got wrong

`verify` said 100% correct on a file full of wrong maths, because it compared the answers with themselves. `lint` said PASS for a file where every answer was "N/A". The README told people to upload answers without prompts, and Adaption's API refuses that.

Then I fixed that and made it too strict, so it called good code wrong and threw out clean rows. All of it is fixed and has a test now. If you build a check, feed it something broken and something good, because it can be wrong both ways.

## What I still don't know

- If Adaption removes rows by the whole row or only by the prompt. The docs say both. Run 200 rows and count.
- How often a rewrite breaks something in general. 17 files is a start, not a statistic.
- What a paid run looks like from start to finish with this tool. I tested it with the real SDK against a pretend server, and I haven't done a paid run with it yet.

If you have a finished file, run `compare` on it and tell me what it found, or what it got wrong. [Open an issue](https://github.com/A1VARA5/adaption-devkit/issues), and leave your data out if it's private.
