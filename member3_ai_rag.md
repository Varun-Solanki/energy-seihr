# Member 3 — AI, Hybrid RAG & Knowledge Graph Lead

## 1. What Was Your Role? (In Simple Words)
An ODE model is useless without numbers (`beta_base`, `kappa`, `lambda_rate`, etc.). Instead of training a black-box neural network, you built an **interpretable AI reasoning pipeline** that reads real documents, web snippets, and a knowledge graph, and estimates simulation parameters by analogy — **citing its sources**.

Specifically, you built:
1. **Evidence Store & Hybrid RAG** (`rag/`): Indexes local policy/health documents (`hosted-data/`), web search results (`data/retrieval_cache/`), and ChromaDB vector embeddings (`data/chroma/`).
2. **Knowledge Graph** (`knowledge_graph/`): Connects regions, historical energy events (like Drax coal closure), and `DOWNWIND_OF` relationships.
3. **LLM Parameter Estimator & Validator** (`llm/`, `core/parameter_estimator.py`): Prompts an LLM (via OpenRouter) with retrieved evidence to propose parameters, validates them against schema bounds, and falls back deterministically if offline.
4. **Feedback Weight Adjuster** (`validation/weight_adjuster.py`): Up-weights historical precedents that led to accurate predictions and down-weights poor ones — learning without retraining any model.

---

## 2. Hybrid RAG + LLM Estimation Pipeline

```mermaid
flowchart LR
    Q["Region + Scenario Query\n(e.g. 'UK_Yorkshire coal closure')"] --> R1["hosted-data/*.html\nLocal WHO / DEFRA docs"]
    Q --> R2["data/chroma/\nChromaDB Vector Store"]
    Q --> R3["data/retrieval_cache/\nTavily Web Snippets"]
    Q --> KG["knowledge_graph/\nRegional & DOWNWIND_OF nodes"]
    R1 & R2 & R3 & KG --> RET["rag/retriever.py\nHybrid Context Builder"]
    RET --> LLM["llm/llama_client.py\nOpenRouter LLM (or Offline Fallback)"]
    LLM --> VAL["llm/validator.py\nSchema Bounds & Type Check"]
    VAL --> MP["core/parameters.py\nModelParameters"]
    BT["Member 4: Backtester"] -.->|"Accuracy feedback"| WA["validation/weight_adjuster.py\nAdjusts precedent weights"]
```

---

## 3. Files You Own & What Each Does

| File | Purpose in Simple Words |
| :--- | :--- |
| `rag/evidence_store.py` | Loads, chunks, and tracks metadata/provenance for evidence documents. |
| `rag/vector_store.py` | Wraps ChromaDB (`data/chroma/`) for semantic similarity search over evidence chunks. |
| `rag/retriever.py` | `Retriever` / `HybridRetriever` — combines keyword matching on `hosted-data/`, cached Tavily web snippets, vector search, and knowledge graph context. |
| `knowledge_graph/node_types.py` | Defines node and edge schemas (regions, energy events, health outcomes, `DOWNWIND_OF`). |
| `knowledge_graph/builder.py` | Builds the NetworkX knowledge graph from normalized records and domain links. |
| `knowledge_graph/querier.py` | Queries regional subgraphs and causal/transport neighbors for retrieval context. |
| `llm/llama_client.py` | Calls OpenRouter chat completions to estimate parameters as strict JSON, with a deterministic keyword-based `_fallback_parameters()` when no API key is present. |
| `llm/estimator.py` & `llm/validator.py` | Formats prompts and validates LLM JSON outputs against `contracts/parameter_schema.json` defaults and bounds. |
| `core/parameter_estimator.py` | `ParameterEstimator.estimate_for_scenario()` — orchestrates retrieval -> LLM -> validation -> `ModelParameters`. |
| `validation/weight_adjuster.py` | Adjusts retrieval weights of historical precedents based on backtest accuracy. |
| `hosted-data/*.html` | Curated local evidence pages (WHO Air Quality Guidelines, PM2.5 mortality, Clean Air Strategy 2019, Germany coal burden, Influenza SEIR). |
| `scripts/build_evidence_store.py`, `index_chroma.py`, `query_chroma.py`, `build_knowledge_graph.py`, `phase4_parameter_estimation.py` | CLI scripts to build and test the RAG + KG pipeline. |

---

## 4. Concrete Example

When `ParameterEstimator.estimate_for_scenario("UK_Yorkshire", "Coal plant closure", "2023-04-01", "2024-04-01")` runs:
1. `Retriever` pulls policy & health snippets from `hosted-data/clean-air-strategy-2019.html`, `who-air-quality-guidelines.html`, and `data/retrieval_cache/*UK_Yorkshire*.json`.
2. `KnowledgeGraph` adds the `DOWNWIND_OF` link (`UK_Yorkshire -> UK_SouthEast`) and Drax coal-closure node.
3. `LlamaClient` proposes JSON parameters (e.g., higher `kappa` due to closure evidence, higher `beta_sensitivity` due to PM2.5 evidence).
4. `ParameterValidator` ensures all 30 fields exist and fall inside `parameter_schema.json` bounds, returning a ready-to-simulate `ModelParameters` object with `source_metadata` trace.

---

## 5. 10 Hard Questions & Answers (Viva / Interview Prep)

**Q1. Why use RAG + Knowledge Graph instead of fine-tuning an LLM on epidemiological data?**
**A:** Fine-tuning is opaque, expensive to update when new policies or pollution events happen, and cannot cite which document drove a parameter. Hybrid RAG is zero-training, updatable in seconds by adding documents, and fully interpretable with explicit citations.

**Q2. What happens if OpenRouter is down or `OPENROUTER_API_KEY` is missing?**
**A:** `LlamaClient._fallback_parameters()` deterministically inspects the retrieved text for domain signals (`coal`, `gas`, `closure`, `pollution`, `hospital`) and adjusts default parameters cleanly so the pipeline never crashes offline.

**Q3. How do you prevent LLM hallucinations from breaking the RK4 ODE solver?**
**A:** `llm/validator.py` parses the raw LLM output and validates every key against `contracts/parameter_schema.json` (types, required fields, min/max bounds), substituting safe defaults from `math/initial_values.json` if any field is missing or out of range.

**Q4. What is the "future-data leakage" risk in `data/retrieval_cache/` and how should it be handled?**
**A:** Web search snippets cached in 2026 can contain outcomes from after a 2023–2024 historical backtest cutoff. For strict backtesting, retrieval must filter documents by publication/observation timestamp `< start_date` so the LLM cannot peek at the future.

**Q5. What is the difference between vector search (`vector_store.py`) and the Knowledge Graph (`knowledge_graph/`)?**
**A:** Vector search finds semantically similar text paragraphs (e.g., *"PM2.5 respiratory mortality"*). The Knowledge Graph captures explicit structured relationships (e.g., `UK_SouthEast` is `DOWNWIND_OF` `UK_Yorkshire`) that text similarity alone might miss.

**Q6. Why does `Retriever` use `hosted-data/` local HTML pages alongside Tavily web search?**
**A:** Local `hosted-data/` pages provide stable, peer-reviewed anchor baselines (WHO guidelines, Clean Air Strategy) that don't change or disappear when external URLs go down.

**Q7. How does `validation/weight_adjuster.py` improve predictions over time without retraining?**
**A:** It implements a lightweight feedback loop: historical cases whose retrieved precedents led to low backtest error get higher retrieval weights in future runs, while misleading precedents are down-weighted.

**Q8. Why did `PolicyAutopilot` run much faster with `--no-estimator` for `India_UttarPradesh`?**
**A:** `India_UttarPradesh` was not pre-cached in `data/retrieval_cache/`, so `ParameterEstimator` triggered live Tavily web searches + LLM calls, whereas `India_Delhi` and `India_Maharashtra` already had cached retrieval files.

**Q9. What does the Faithfulness Score metric test in your LLM pipeline?**
**A:** It checks whether the LLM's parameter rationale actually references concepts/keywords present in the retrieved evidence documents (e.g., matching 5/8 key terms = `0.625` faithfulness), rather than inventing unsupported claims.

**Q10. How could `OpenAQ` data from Member 4 further improve `ParameterEstimator`?**
**A:** Passing live OpenAQ `PM2.5`/`SO2`/`NO2` summaries directly into the retrieval context gives the LLM dated, numeric air-quality evidence for the target region instead of relying solely on qualitative web snippets.
