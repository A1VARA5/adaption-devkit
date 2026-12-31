# What I learned

Adaption takes your data, rewrites it to be better, and then trains a model on it. I've been building on it since June, and this is what I'd want somebody to tell me on day one. The numbers come from my own runs and from public projects, and I say which is which.

Checked on 31 December 2026. Adaption changes every week, so check the small stuff again.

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

Copies are the other half of it. My check for exact copies found nothing, but when I looked for near copies, 40 of 1,000 test messages were in the training data with a word or a symbol changed. `adaption-kit lint train.csv --test test.csv` finds those, but not all of them. I planted 300 copies with the numbers changed and a word taken out, and it found 135. The short ones slip through.

## Try a good prompt before you pay for training

I trained a small model at home (Qwen3.5-2B, 8,000 messages, scam or safe) and tested it on 1,252 messages from sources I had kept out. The trained one got 88%. The same model untrained, with the best prompt I had, got 84%.

First I thought the lead was 8 points, because I had compared it with a weaker prompt. And one of my kept out sources turned out to share messages with the training data, so the real lead may be smaller still. Training did halve the false alarms, 12% and not 23%, so for me it was worth it. But write three good prompts first, it's free.

## If the score jumps, look for a leak

Then I broke the data on purpose and trained the same model again, with 1,200 rows and three runs for each. The first score is the test you'd look at, the second is messages from other places.

| What I did to the data | Test | Other places |
|---|---|---|
| nothing | 85% | 84% |
| put near copies of test rows in the training | 98% | 85% |
| put `--` at the end of every scam, in both files | 100% | 46% |
| made 5% of the labels wrong | 84% | 84% |
| made 20% of the labels wrong | 82% | 78% |
| only gave it Turkish messages that were scams | 84% | 86% |

The two best scores came from the two broken files. And look at the last row, because nothing looks wrong there. But it called only 51% of safe Turkish messages safe, and with clean data it was 90%. The total didn't move, so you only see it if you score each language on its own.

`lint` warns about both now, the mark and the group with only one answer. It needs short labels as answers and at least 30 rows, and for the group it needs a column like `lang` or `source` in your file. It can't find the Turkish problem if nothing in the file says which rows are Turkish.

## Small data for the right gap beats more data

The same checker called 43% of real UK messages a scam. Delivery texts, bank codes, the NHS, all of it. I added 122,000 messages and it only went to 40%. About 41,000 of them were real, and those were mostly from India, the UAE and Kenya.

Then I added 2,020 messages made for exactly that gap, and it went to 6.7%. To be sure, I also took out random rows instead, and that changed almost nothing. It's only 30 real messages in that test, and it catches fewer scams now, 82% and not 90%, so it isn't free. But I know where the gain came from.

Find what fails first, write it down, and only then make data for it.

## Generated rows need a check too

I had 8,880 rows generated for me, and 21% of the answers weren't valid JSON. I asked for safe examples and scams, and it made almost only scams: 43 safe ones in the whole QR code set. Make 50, count the labels, and then make the rest.

## Win rate isn't accuracy

A 72% win rate means a judge liked the trained model's answers more than the untrained one's 72% of the time. It doesn't say they're right. One team had exact answers to check against, and the one of their five adapters with the highest win rate came last, or shared last place, on accuracy.

And a judge can like the wrong things. I gave a local one (gpt-oss-20b) the same answer twice and didn't let it say "tie", and it picked the first one 40 times out of 40. When both answers were right and I asked which is more helpful, the one with headings and lists won 95% of the time. It picked a wrong answer only 1 to 6 times in 100, but my questions were easy. When I told it that facts come first and a tie is fine, the bonus for lists was gone. That's one model on my computer. I don't know if Adaption's judge does any of this.

So keep 50 questions of your own that you never train on, and run both models on them.

## Paying twice is easier than it looks

When a request fails, the Adaption SDK sends it again, up to two more times. That's fine for reading. For starting a paid job it's a gamble, because the first one may have worked and only the answer got lost. I looked at 24 public projects that start paid jobs and 16 of them send no key of their own that would stop a second run.

My own tool did the same until this version, so I'm not pointing fingers. Turn it off with `client.with_options(max_retries=0)`, save the ID before you wait, and after a dropped line look first and don't start again. Or use `adaption-kit run` and `train`, which do that.

## A finished wait isn't a finished job

The SDK's wait also ends when the job failed. About 14 of 29 public projects that wait go on without checking, and then they download whatever is there. Check for `succeeded`.

## Look at your errors before you look at your score

I tested an untrained model at home and it looked terrible. Then I saw that 194 of its 1,869 answers were errors from my own local server, and I had counted them as wrong answers. Without them it was much better than I wrote down. Count the errors on their own line.

## My first paid run

I sent the 20 rows of `examples/sample.csv` with no extra settings. The price was 1 credit. The estimate said 11 minutes and it took about an hour and a half.

Adaption's score went from 7.0 to 7.5. Then I read the rows:

- One answer started with the AI's own notes, a "Step 1" that compared "Response 0" to "Response 3". The real answer came after that.
- 12 of 20 became a list of options to choose from. I asked for one post and got four.
- The new answers were about 18 times as long.
- All 10 product names I looked for were gone, and 14 rows had blanks like `[Name]` to fill in.
- Some had claims nobody gave it, like "Trusted by 10,000+ Creatives".

I gave it no rules about length or style, so part of this is on me. And `compare` said PASS to all of it. It catches these now, but only names written like LedgerLoop, and only the usual kinds of claims. It's one run with 20 short marketing texts, so don't expect the same numbers on yours.

## What this tool got wrong

`verify` said 100% correct on a file full of wrong maths, because it compared the answers with themselves. `lint` said PASS for a file where every answer was "N/A". The README told people to upload answers without prompts, and Adaption's API refuses that.

Then I fixed that and made it too strict, so it called good code wrong and threw out clean rows. All of it is fixed and has a test now. If you build a check, feed it something broken and something good, because it can be wrong both ways.

## What I still don't know

- If Adaption removes rows by the whole row or only by the prompt. The docs say both. Run 200 rows and count.
- How often a rewrite breaks something in general. 17 files is a start, not a statistic.
- What a paid training run looks like from start to finish with this tool. I've done one paid rewrite and no training.

If you have a finished file, run `compare` on it and tell me what it found, or what it got wrong. [Open an issue](https://github.com/A1VARA5/adaption-devkit/issues), and leave your data out if it's private.
