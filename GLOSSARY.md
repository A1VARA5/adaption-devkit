# What the words mean

**Prompt** is the question or the task, and **completion** is the answer. Through the API you need a prompt. Only the web app can write prompts for answers that don't have one.

**Context** is extra text or a picture that goes with a row, like the page the answer comes from. You can have more than one column of it.

**Chat** is a column with a whole conversation in it. You use it alone, without prompt, completion or context.

**Adaptive Data** is the part of Adaption that rewrites your rows. **AutoScientist** is the part that trains a model on them.

**Recipe** is how the rows get rewritten, for example with other wording or with the steps written out. **Brand controls** are what the answers should be like: how long, what tone, what's not allowed. The **blueprint** is the one where you write it in your own words.

**Estimate** is the price before you start. **Pilot** is a small paid run, 200 rows here, so you can see what you get before you pay for all of it.

**Quality score**, also called `improvement_percent`, is Adaption comparing your data before and after its own rewrite. It doesn't tell you if the model got better.

**Win rate** is how often a judge liked the trained model's answers more than the same model without training. It doesn't mean the answers are right.
