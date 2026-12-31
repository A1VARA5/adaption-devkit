# Example files

A few rows each, only to show the shape. The CSV and the JSONL hold the same thing, so pick the one you like.

| File | Columns to send |
|---|---|
| `marketing` | `{"prompt": "prompt", "completion": "completion", "context": ["context"]}` |
| `math-and-code` | `{"prompt": "prompt", "completion": "completion"}` |
| `finance` | `{"prompt": "prompt", "completion": "completion", "context": ["context"]}` |
| `qa` | `{"prompt": "prompt", "completion": "completion", "context": ["context"]}` |

Make every prompt different, because Adaption removes duplicates. Then run `adaption-kit lint` on your file.

More about the columns is in [which column is what](../../guides/column-mapping.md), and the settings are in [which settings to turn on](../../guides/recipes-and-controls.md).
