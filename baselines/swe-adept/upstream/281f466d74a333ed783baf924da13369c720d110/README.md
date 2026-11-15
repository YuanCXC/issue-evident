# SWE-Adept: An LLM-Based Agentic Framework for Deep Codebase Analysis and Structured Issue Resolution

[![AACL-IJCNLP-Accepted](https://img.shields.io/badge/AACL--IJCNLP-Accepted-green)](https://2026.aaclnlp.org/) [![arXiv](https://img.shields.io/badge/arXiv-2603.01327-red)](https://arxiv.org/abs/2603.01327) [![Python](https://img.shields.io/badge/Python-3.9%2B-blue)](https://www.python.org/downloads/)

This is the implementation of the paper **SWE-Adept: An LLM-Based Agentic Framework for Deep Codebase Analysis and Structured Issue Resolution**, accepted at AACL-IJCNLP 2026 Main Conference.

**SWE-Adept** is an LLM-based agentic framework for repository-level software issue resolution, built around agent-directed deep codebase exploration and structured, test-driven code modification.

**Main contributions:**

- Agent-directed depth-first search that selectively traverses code dependencies to keep the agent's context focused and improve issue localization accuracy.
- Adaptive planning and structured problem solving for iterative, test-driven issue resolution.
- Specialized tools for progress tracking and Git-based version control, backed by a shared working memory that stores code-state checkpoints indexed by execution steps for precise checkpoint retrieval, branching, and reverting.

Experiments on SWE-Bench Lite and SWE-Bench Pro show that SWE-Adept consistently outperforms prior approaches on both issue localization and resolution, improving the end-to-end resolve rate by up to 4.7%.

## Setup

1. Install the required packages:

```
pip install -r requirements.txt
```

2. Set your LLM provider API key(s) (e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) in a `.env` file at the repo root. Model calls are routed through [LiteLLM](https://github.com/BerriAI/litellm), so any provider it supports can be used by passing the corresponding model name.

3. Place your SWE-bench-style test data (e.g. `swe_bench_lite_test.json`, `swe_bench_pro_test_python.json`) under `code_location/`.

## Agentic Issue Localization

The agent takes a GitHub issue and a target repository, then performs entry-point-first deep search: it identifies candidate entry points from the issue, agentically explores relevant call chains, and applies two-stage filtering (location-based, then content-based) to output a ranked list of code locations.

Run the localization agent on a single instance:

```
python code_location/locate_code.py \
  --model claude-sonnet-4-5-20250929 \
  --test_data_path code_location/swe_bench_lite_test.json \
  --instance_id django__django-11001
```

This downloads the repository at the issue's base commit, builds a code tree of the repository, runs the agent's search-and-filter loop, and writes the results to `code_location/code_location_output/<dataset>/<model>/<instance_id>/`:

- `code_location.json` — ranked code locations (file paths, class/function names, line ranges)
- `code_location_log.txt` — full trace of tool calls, filtering steps, and token/cost usage

### Available tools

The agent explores the codebase through five tools, defined in [`code_location/tools/tool_definitions.yaml`](code_location/tools/tool_definitions.yaml):

| Tool | Purpose |
| --- | --- |
| `find_file` | Locate files by name pattern, extension, or path |
| `find_code_definition` | Locate class/function/method definitions with fuzzy and regex matching |
| `find_code_content` | Search for variables, code snippets, or error strings within the codebase |
| `find_child_function` | Recursively explore a specific child function's call hierarchy |
| `finish_search` | Signal that enough context has been gathered to proceed to filtering |

Each tool returns location metadata along with a code skeleton so the agent can decide which branches of the call graph are worth exploring further, following the prompting strategy in [`code_location/code_location_agent_config.yaml`](code_location/code_location_agent_config.yaml).

Repository downloading and chunking (via `tree-sitter`) live in [`code_location/build_code_tree`](code_location/build_code_tree).

## Citation

Please cite the paper and star this repo if you find SWE-Adept interesting/useful, thanks! Feel free to open an issue if you have any questions.

```
@article{he2026swe,
  title={SWE-Adept: An LLM-based agentic framework for deep codebase analysis and structured issue resolution},
  author={He, Kang and Roy, Kaushik},
  journal={arXiv preprint arXiv:2603.01327},
  year={2026}
}
```
