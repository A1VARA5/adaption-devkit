# Column mapping decision guide

Column mapping is the single most important choice in a run. Get it right first;
everything else builds on it. This guide gives you a decision tree and a worked
example for each case.

## The rule that governs everything

The API needs a **`prompt`** column (or `chat`). From there:

- `prompt` only: the platform **generates** completions for your prompts.
- `completion` only: the API refuses it. Only the web app can write prompts for bare answers.
- `prompt` + `completion`: the platform adapts both. Most common.
- `context` is a **list** of columns, passed at generation as grounding.
- `chat` is **mutually exclusive** with `prompt`, `completion`, and `context`.

Two facts that change your decision:

1. **Duplicates are always removed.** The docs say "exact duplicate rows" in one place and "duplicate prompts" in
   another, so prompts that only differ in `context` may collapse. Run a small pilot and count the rows.
2. `prompt` and `completion` cells accept plain text **or** JSON chat-turn arrays.

## Decision tree

```
Is your data multi turn conversations (a messages list per row)?
|
+-- YES -> map {"chat": "messages"}
|          (do NOT also map prompt/completion/context)
|
+-- NO
    |
    Do you have answers you trust as gold?
    |
    +-- YES, and you also have the matching questions
    |        -> map {"prompt": <question col>, "completion": <answer col>}
    |
    +-- YES, but you only have the answers (no questions)
    |        -> add a prompt column, or start in the web app
    |
    +-- NO, you only have prompts/questions
             -> map {"prompt": <prompt col>}       (completions get generated)

Then: is each answer grounded in source passages you want used?
    +-- YES -> add {"context": [<passage col>, <ref col>, ...]}
               (context is a list; it can include image columns)

Before you run, ask: are my prompts unique?
    +-- NO (templated, vary only in context) -> dedup will collapse them.
            Make the prompts unique, for example by putting the context in them.
```

## Case 1: instruction + answer pairs

You have a question column and a trusted answer column. This is the most common
shape.

Data:

| instruction                     | response                          |
|---------------------------------|-----------------------------------|
| Summarize this refund policy.   | Refunds are issued within 14 days |
| Write a tagline for an eco soap | Clean skin, cleaner planet        |

Mapping:

```python
column_mapping={"prompt": "instruction", "completion": "response"}
```

The platform adapts both sides. Make sure the instructions are not all identical,
or deduplication will collapse them.

## Case 2: prompt-only

You have prompts but no answers, and you want the platform to generate the
completions.

Data:

| query                                  |
|----------------------------------------|
| Draft a product description for X      |
| Explain compound interest to a teen    |

Mapping:

```python
column_mapping={"prompt": "query"}
```

The platform generates a completion for each prompt. Prompts must be distinct.

## Case 3: only answers

The API needs a prompt. Write one per answer yourself, or start in the web app, which can do it.

## Case 4: RAG / grounded with context

You have a query, the gold answer, and source passages that should ground the
generation. `context` is a list so you can tag several columns.

Data:

| query                       | passage                                 | citation        | gold                        |
|-----------------------------|-----------------------------------------|-----------------|-----------------------------|
| What is the warranty period | All units carry a 24-month warranty.    | policy_v3.pdf   | The warranty lasts 24 months|

Mapping:

```python
column_mapping={
    "prompt": "query",
    "context": ["passage", "citation"],
    "completion": "gold",
}
```

Context columns can carry images for multimodal grounding. If your
`query` text is the same in many rows and only the `passage` differs, run a small
pilot first and count what comes back.

## Case 5: chat (multi turn conversations)

You have full conversations, one messages list per row. The platform extracts
prompt and completion from the turns.

Data (the `messages` cell holds a JSON array of turns):

| messages                                                                                  |
|-------------------------------------------------------------------------------------------|
| `[{"role":"user","content":"Hi"},{"role":"assistant","content":"Hello, how can I help?"}]`|

Mapping:

```python
column_mapping={"chat": "messages"}
```

Do not also map `prompt`, `completion`, or `context`. `chat` stands alone.

## Quick reference

| Your data                       | Mapping                                                        |
|---------------------------------|---------------------------------------------------------------|
| Instruction + answer pairs      | `{"prompt": ..., "completion": ...}`                          |
| Prompts only                    | `{"prompt": ...}`                                              |
| Answers only                    | not possible through the API                                  |
| RAG / grounded                  | `{"prompt": ..., "context": [...], "completion": ...}`        |
| Multi turn conversations        | `{"chat": ...}`                                                |

## Before you run

- Run `adaption-kit lint data.csv` to catch duplicate prompts and encoding issues.
- Quote with `estimate=True` to confirm the mapping validates without spending
  credits.
- See [gotchas.md](gotchas.md) for deduplication collapse and the `chat`
  exclusivity rule.
