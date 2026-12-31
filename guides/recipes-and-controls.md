# Which settings to turn on

Start with as few as you can. Run 200 rows, read them, then change one setting and run it again. If you change four at once and it gets better, you won't know why.

What each setting does comes from Adaption's docs. I haven't tested them against each other, so take the tips as a place to start.

## How the rows get rewritten

`prompt_rephrase` writes your questions in other words. It's useful when they all sound the same. Turn it off if the wording matters, because it will change it.

`reasoning_traces` adds the steps to the answer. It fits maths, code, science and anything where somebody has to follow how you got there. For short facts and labels it only makes the answers longer.

Removing duplicates is always on. If you try to turn it off, the API refuses.

## What the answers should be like

`length` is `minimal`, `concise`, `detailed` or `extensive`. Pick what you want the model to sound like later, because it learns that too.

`blueprint` is where you explain the tone, the language or a rule in your own words.

`hallucination_mitigation` checks facts on the web. Try it when a wrong fact would hurt, like health, law or money.

`safety_categories` marks rows that break a rule you picked. It only marks them, so you have to take them out yourself.

## Where I'd start

| Your data | Turn on |
|---|---|
| Maths or code | `reasoning_traces`, `length: detailed` |
| Marketing and other writing | `prompt_rephrase`, and your tone in `blueprint` |
| Health, law, money, science | `hallucination_mitigation`, `reasoning_traces` |
| Labels, codes or JSON | nothing on the answers. Think about training on them as they are |
| Not sure | nothing, then add one |

That labels row is there for a reason. In one public file a "phishing" label became "legitimate" after the rewrite, and [it wasn't the only one](./what-i-learned.md).

## How to set them

The first two have flags:

```bash
adaption-kit run 1 --prompt question --completion answer --pilot --prompt-rephrase
```

The rest you set in Python. This only asks for the price and doesn't start anything:

```python
from adaption_kit.run import estimate

price = estimate(
    "your-dataset-id",
    prompt="question",
    completion="answer",
    prompt_rephrase=True,
    brand_controls={"length": "concise", "blueprint": "Warm and direct. UK English. Never promise too much."},
)
print(price.estimated_credits_consumed)
```

`pilot` takes the same settings and does cost credits. From Python it won't ask you first.
