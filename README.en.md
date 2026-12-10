# Mental Model Collaboration Engine

> A multi-LLM collaborative decision engine powered by a mental model knowledge base

**[简体中文](README.md)** | **English**

A multi-agent LLM orchestration engine that routes user questions through a knowledge base of mental models, activates relevant frameworks via LLM scoring, runs parallel expert agents (each representing a mental model), and aggregates their proposals into a synthesized answer with cross-model references.

## Architecture

```
User Question
    │
    ▼
┌──────────┐    ┌──────────────┐    ┌───────────────┐    ┌──────────────┐
│  Router   │───▶│  Nominator   │───▶│   Experts     │───▶│  Aggregator  │
│ Meta card │    │ App card     │    │  Parallel     │    │  Synthesize  │
│ scoring   │    │ nomination   │    │  multi-model  │    │  + attribute │
│ (0-10)    │    │ (LLM match)  │    │  (peer_cards) │    │              │
└──────────┘    └──────────────┘    └───────────────┘    └──────────────┘
                                          │
                                    ┌─────┴─────┐
                                    │  Baseline  │  (single-model comparison)
                                    │  RAG direct│
                                    └───────────┘
```

**Four-stage pipeline**:

1. **Router** — An LLM scores every meta framework card (0-10) and keeps the ones highly relevant to the question
2. **Nominator** — An LLM semantically nominates supplementary models from the application layer, widening perspective coverage
3. **Experts** — Each activated card gets an LLM expert whose prompt injects summaries of the other activated models (the `peer_cards` mechanism), triggering cross-model collaboration
4. **Aggregator** — Deduplicates, integrates, and attributes all expert proposals into a structured answer

## Features

- **Dual-layer knowledge base routing** — Meta Cards (frameworks) + App Cards (tools), activated in layers
- **peer_cards cross-model collaboration** — Every expert prompt injects one-line summaries of the other models, exploiting the LLM collaborativity effect
- **Multi-provider heterogeneous model rotation** — Runs 5+ LLM models in parallel to avoid single-model blind spots
- **Provider-level `max_tokens` clamping** — Adapts automatically to each provider's limits, avoiding wasted truncation
- **Truncation recovery** — Extracts completed objects via regex plus a JSON repair fallback when output gets cut off
- **Preamble stripping** — Two-stage regex plus a structured-marker fallback removes confirmation phrases from LLM output
- **Baseline comparison** — Runs a single-model RAG answer on the same question for side-by-side evaluation
- **SSE streaming** — The frontend receives per-stage progress in real time
- **Mock mode** — Falls back to deterministic mock responses when no API key is set, so the full flow can be verified

## Quick Start

### Requirements

- Python 3.10+ (standard library only, no dependencies to install)
- An OpenAI-compatible LLM API (DeepSeek / SiliconFlow / OpenAI / etc.)

### Run

```bash
# 1. Copy the config template
cp config.example.json config.json

# 2. Edit config.json and fill in your API key
#    providers -> your-provider -> api_key

# 3. Start the server
python3 scripts/server.py 8850

# 4. Open the browser
open http://localhost:8850
```

Or use the launcher script:

```bash
bash run.sh 8850
```

### Mock Mode

Leaving the API key empty switches the engine into Mock mode, where every stage returns deterministic mock data for flow verification:

```bash
python3 scripts/server.py 8850
# Open http://localhost:8850 and ask a question
```

## Configuration

Edit `config.json`:

```jsonc
{
  "providers": {
    "your-provider": {
      "base_url": "https://api.example.com/v1",  // OpenAI-compatible endpoint
      "api_key": "sk-...",                        // empty = Mock mode
      "models": ["model-a", "model-b", "model-c"] // available models
    }
  },
  "roles": {
    "router":     "your-provider/model-a",  // scoring model
    "nominator":  "your-provider/model-a",  // nomination model
    "expert":     "your-provider/model-a",  // default expert model (overridden by expertModels rotation)
    "aggregator": "your-provider/model-b",  // aggregation model
    "baseline":   "your-provider/model-a"   // baseline comparison model
  },
  "expertModels": [                         // expert model pool (heterogeneous)
    "your-provider/model-a",
    "your-provider/model-b",
    "your-provider/model-c"
  ],
  "threshold": 6,                           // meta card activation threshold (0-10)
  "maxActivated": 8,                        // max activated cards (meta + app)
  "maxAppCards": 5,                         // max nominated app cards
  "maxExperts": 10,                         // hard cap on expert count
  "providerMaxTokens": {                    // provider-level max_tokens clamp
    "your-provider/model-a": 4000,
    "your-provider/model-b": 2000
  }
}
```

## Knowledge Base Format

The knowledge base consists of two JSON files.

### `data/models.json` (compact, used for router scoring)

```json
[
  {
    "id": "M001",
    "num": 1,
    "name": "System 1 and System 2 (Dual-Process Model)",
    "source": "Thinking, Fast and Slow",
    "weight": 5,
    "tags": ["cognitive bias", "decision"],
    "oneliner": "The brain has two thinking systems...",
    "isMeta": true          // true = meta card, false = app card
  }
]
```

### `data/models_full.json` (full, used for expert prompts)

```json
{
  "M001": {
    "id": "M001",
    "name": "System 1 and System 2 (Dual-Process Model)",
    "oneliner": "The brain has two thinking systems...",
    "framework": "Core framework content...",
    "insights": "Key insights...",
    "cases": "Real-world cases...",
    "checklist": "Checklist items...",
    "relations": ["M031", "M007"],
    "relationsResolved": [
      {"id": "M031", "name": "Bias vs Noise"}
    ]
  }
}
```

### Build Your Own Knowledge Base

1. Write one Markdown file per card following the format above
2. Run `python3 scripts/extract_models.py` to parse them into JSON
3. Or author the JSON files directly

The bundled `data/models.json` and `data/models_full.json` contain **5 sample cards** that only demonstrate the data format. You need to build your own knowledge base to get meaningful analysis quality.

## Benchmarks

Based on three real test runs (career transition / team management / investment decision):

| Metric | Value |
|--------|-------|
| Token usage | 31K-47K per query |
| Response time | 125-160 s |
| Expert count | 6-8 (controllable) |
| API calls | 10-15 |
| Concurrency | 8 workers |

Compared against a single-model RAG baseline:

| Dimension | Collaboration Engine | Baseline RAG |
|-----------|---------------------|--------------|
| Tokens | ~35K | ~4K (10x) |
| Latency | ~140 s | ~20 s (7x) |
| Problem reframing depth | Significant | Partial |
| Cross-model integration | 8+ models cross-referencing | Single perspective |
| Risk structure analysis | Quantified (convexity / ergodicity) | Concept citation |

## Documentation

- [Architecture](docs/architecture.md) — detailed four-stage pipeline (Chinese)
- [Optimization Report](docs/optimization-report.md) — 6 optimizations with test data (Chinese)

## Project Structure

```
├── scripts/
│   ├── orchestrate.py    # core orchestration engine (four-stage pipeline)
│   ├── llm_client.py     # provider-agnostic LLM client
│   ├── server.py         # HTTP server + SSE streaming
│   └── extract_models.py # Markdown → JSON knowledge base parser
├── web/
│   ├── index.html        # verification page
│   ├── app.js            # frontend logic (config / streaming / rendering)
│   └── style.css         # Apple-style UI
├── data/
│   ├── models.json       # compact knowledge base (5 sample cards)
│   └── models_full.json  # full knowledge base (5 sample cards)
├── config.example.json   # config template
├── run.sh                # launcher script
└── test-questions.md     # test question set
```

## Acknowledgments

The multi-model collaboration architecture is inspired by [Mixture-of-Agents (MoA)](https://arxiv.org/abs/2406.04692), published by the Together AI team at ICLR 2025, which proposed a layered architecture of parallel LLM agents plus an aggregator.

This project extends the general MoA architecture with:

- Dual-layer routing over a mental model knowledge base
- `peer_cards` cross-model context injection
- Provider-level adaptive `max_tokens` clamping
- Truncation recovery and preamble stripping

## License

[MIT](LICENSE)
