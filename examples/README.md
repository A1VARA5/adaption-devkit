# Try it on these files first

Everything here is free, works without an API key and stays on your computer. There used to be three long walkthroughs in this folder. They told you to do things Adaption's API refuses now, so I deleted them and kept small files you can run.

Go to the main folder of the repo and start with this one, 20 short marketing texts:

```bash
adaption-kit lint examples/sample.csv
```

It passes. Now change every prompt in that file to "Write a marketing text." and run it again, and you'll see a FAIL, because Adaption removes duplicates and you could be left with one row out of 20. It's an easy mistake to make when you build your data from a template, and it's better to see it before you pay.

## If your answers can be checked

Rewriting a wrong answer still costs you credits, so take the wrong ones out first. `maths.jsonl` has four sums, and I made one of them wrong.

```bash
adaption-kit verify examples/maths.jsonl --kind math --completion answer --gold right --out right-only.jsonl
```

It keeps three and drops the one that says 15% of 80 is 14. It also knows that 0.75 and 3/4 are the same number. For algebra install the extra part with `pip install -e ".[verify]"`, or some right answers will look wrong.

Code works the same way, but it needs tests in the file. One of these two functions is broken:

```bash
adaption-kit verify examples/code.jsonl --kind code --completion solution --tests tests --out working-only.jsonl
```

This one really runs the code on your computer, so only use it on files you trust.

When your own file passes, go to the [quickstart](../guides/quickstart.md).
