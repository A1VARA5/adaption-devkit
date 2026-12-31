# Which column is what

Before Adaption can do anything, you tell it which column is the question and which one is the answer. If you get this wrong, everything after it is wrong too, and you still pay.

Not sure? This looks at your file and guesses, for free:

```bash
adaption-kit suggest data.csv
```

| What you have | What to send |
|---|---|
| Questions and answers | `{"prompt": "question", "completion": "answer"}` |
| Only questions | `{"prompt": "question"}`, and Adaption writes the answers |
| Questions, answers and the text they come from | `{"prompt": "question", "completion": "answer", "context": ["page", "source"]}` |
| Whole conversations, one per row | `{"chat": "messages"}` and nothing else |
| Only answers | the API refuses this one |

If you only have answers, write a question for each one, or start in the web app, which can write them for you.

`context` is always a list, even with one column in it. It can hold pictures too.

A `chat` cell looks like this:

```json
[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello, how can I help?"}]
```

## The one that catches people

Say you have 1,000 rows, the prompt is always "Summarise this text", and the text is in a context column. Adaption removes duplicates, and its docs say "exact duplicate rows" in one place and "duplicate prompts" in another. So maybe you keep all 1,000, or maybe you keep one. I don't know yet.

Put the text inside the prompt and you don't have to find out. Or run 200 rows and count what comes back. `adaption-kit lint` warns you about it.

There's also `universal_prompt`, one shared prompt for the whole file, together with a context or image column. This tool can't send it yet, so use Adaption's SDK for that. Their page about it is [here](https://docs.adaptionlabs.ai/adaptive-data/select-columns/).
