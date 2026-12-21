# 04 — Online Query Pipeline, ACL Pre-Filtering & Hybrid Retrieval

> **Diagrams Covered**: Diagram 2/3 (Sections A, B, C, D, E).
>
> **Core Engineering Problem**: Between a user clicking "Send" and the LLM seeing its first token, you have ~250–350ms to verify identity, resolve conversational intent, enforce strict tenant + document ACLs inside *two heterogeneous indices*, run dense + sparse retrieval in parallel, and fuse mathematically incomparable score scales into one high-recall candidate pool.

---

## 1. User Query Entry & RAG API Gateway

Clients include the enterprise web app, multi-turn chat interface, embedded internal apps, and service-to-service API clients. A client request may contain:

```json
{
  "user_id": "u_17",
  "tenant_id": "t_acme",
  "conversation_id": "conv_91a",
  "query": "what about the previous document?"
}
```
*(Treat any identity fields supplied by a client as untrusted. In production, derive `user_id` and `tenant_id` from the verified SSO session/token, never from the request body.)*

### Strict Gateway Sequence (Fail-Closed Before Touching Any Data)

```mermaid
flowchart LR
    REQ["Incoming Request"] -->     A1["1. Authentication<br/>Verify SSO JWT / mTLS"]
    A1 --> A5["2. Tenant Resolution<br/>Verified identity → tenant config"]
    A5 --> A2["3. Authorization<br/>May this identity use the app?"]
    A2 --> A3["4. Rate Limiting<br/>Per user + per tenant"]
    A3 --> A4["5. Request Validation<br/>Size · schema · encoding"]
    A5 --> OK["Proceed to Query Pipeline"]

    A1 -. "401" .-> DENY["STOP — Nothing Retrieved"]
    A2 -. "403" .-> DENY
    A3 -. "429" .-> DENY
    A4 -. "400" .-> DENY
```

**Invariant**: Identity, tenant, and permissions are fully established **before** any enterprise store, embedding call, or cache lookup runs.

---

## 2. Query Understanding & Transformation

```text
raw query ──▶ Normalization ──▶ Intent Detection ──▶ Query Understanding ──▶ [Optional LLM Transform]
              (trim, NFC,       (lookup / reasoning   (entities, dates,      (rewrite, expand,
               whitespace)       / chit-chat)          explicit filters)      multi-query, HyDE)
```

### Multi-Turn Follow-Up Resolution (Mandatory for Chat UX)
Naive retrieval embeds `"what about the previous document?"` verbatim — which matches *nothing useful* in the corpus!

**Worked Example**:
```text
Turn 1 User:      "What is the hotel limit in the Expense Policy?"
Turn 1 Assistant: "...300 EUR/night in EMEA..."  (cited: Expense Policy v7)
Turn 2 User:      "what about the previous document?"

Resolution step uses conversation history (not the knowledge base) only when the reference is unambiguous:
  ──▶ If history clearly identifies v6 as the previous version, resolve to "hotel limit in Expense Policy v6".
  ──▶ If "previous document" could refer to multiple sources or versions, ask a clarifying question instead of guessing.
```

### Optional Query Transformations (Every LLM Call Costs Latency + Dollars!)

| Technique | What It Does | When It Helps | Cost / Risk |
| --- | --- | --- | --- |
| **Conversational Rewrite** | Turn follow-up into standalone query using recent chat history | Multi-turn chat (essential!) | +150–300ms (use fast/small model; skip on Turn 1!) |
| **Query Expansion** | Add domain synonyms & acronyms (`"EMEA"` → `"Europe Middle East Africa"`) | Jargon-heavy orgs | Can drift intent & hurt precision; prefer curated synonym maps first |
| **Multi-Query Generation** | Generate 3–4 paraphrases, run retrieval for each, fuse with RRF | Complex, ambiguous questions | 3–4× retrieval load + LLM latency |
| **HyDE** | Prompt LLM to write a *hypothetical answer*; embed that answer instead of the question | Huge vocabulary gap between short questions and formal prose | High latency (+400–800ms); hallucinated specifics can mislead retrieval! |

> **Staff Rule**: Put every LLM-based query transform behind a feature flag and **keep it only if your golden eval suite shows statistically significant `Recall@20` / `MRR` lift** worth the latency budget.

---

## 3. Permission-Aware Retrieval Preparation (Pre-Filtering)

### Compiling the Permission Context
From the Identity + Access Control Service (Diagram 3/3, Section B), build a normalized `PermissionContext`:

```json
{
  "user": "u_17",
  "tenant": "t_acme",
  "groups": ["grp:finance", "grp:emea-staff"],
  "roles": ["analyst"],
  "max_classification": "CONFIDENTIAL"
}
```

Compile this **once** into a vendor-neutral filter AST, then translate it into **both** the Vector DB filter and the Keyword Index filter:

```sql
tenant_id = 't_acme'
AND acl && ARRAY['u_17', 'grp:finance', 'grp:emea-staff']   -- set intersection ≠ ∅
AND classification_rank <= 2                                -- e.g. PUBLIC(0), INTERNAL(1), CONFIDENTIAL(2)
AND is_active = true
AND (optional: source_system IN (...), modified_at >= ...)
```

### Why Pre-Filtering Beats Post-Filtering (Visual Proof)

```text
Index holds 100,000 chunks. Only 200 belong to u_17 (0.2%).

BAD — Post-Filtering (fetch global top-10, THEN filter ACL):
  Global top-10: [🔒 🔒 🔒 🔒 🔒 🔒 🔒 🔒 🔒 ✅]  ──▶ Filter ──▶ Only 1 chunk returned!
  (Worst case: 0 chunks returned, recall collapses, AND total latency/cache leaks info!)

GOOD — Pre-Filtering (filter INSIDE both indices BEFORE top-K scoring):
  Authorized set (200 chunks) ──▶ Rank top-50 ──▶ [✅ ✅ ✅ ✅ ... 50 authorized chunks!]
  Unauthorized sources NEVER leave the index, NEVER reach reranker, prompt, cache, or logs!
```

**Defense in Depth**: Even with pre-filtering, Step G (`Context Assembly`) performs a final synchronous ACL re-check against the Metadata DB on the selected top-8 chunks to catch rare index-propagation lag races.

---

## 4. Parallel Hybrid Retrieval (Two Branches)

Run both branches **concurrently** (`asyncio.gather` / `Promise.all`) so total retrieval latency is `max(dense_ms, sparse_ms)` instead of `dense_ms + sparse_ms`.

```mermaid
flowchart LR
    Q["Standalone Query<br/>+ Compiled ACL Filter"]

    subgraph B1["Branch 1: Dense Vector Retrieval"]
        direction LR
        QE["Query Embedding<br/>(SAME model + version!)"] --> VDB["Vector DB<br/>(ANN HNSW + filter)"]
        VDB --> SIM["Cosine / Dot / L2"]
        SIM --> DK["Top-K Candidates<br/>(e.g. K = 50)"]
    end

    subgraph B2["Branch 2: Sparse / Keyword Retrieval"]
        direction LR
        QA["Query Analysis<br/>(tokenize, stem, synonyms)"] --> FT["Full-Text Index<br/>(Inverted + filter)"]
        FT --> BM["BM25 Scoring<br/>(field weights)"]
        BM --> SK["Top-K Candidates<br/>(e.g. K = 50)"]
    end

    Q --> QE
    Q --> QA
    DK --> FUS["Retrieval Fusion<br/>(Dedupe → Top-N, e.g. 40)"]
    SK --> FUS
```

### Why Neither Branch Works Alone

| Query Example | Dense Vector Strength | Sparse BM25 Strength | Winner |
| --- | --- | --- | --- |
| *"How much can I spend on lodging in Berlin?"* | Matches `"EMEA hotel reimbursement cap 200 EUR"` (paraphrase!) | Misses if `"lodging"` & `"Berlin"` aren't literally in the chunk | **Dense** |
| *"What does error code `EXP-2026-409` mean?"* | Often blurs codes together (`EXP-2026-409` ≈ `EXP-2026-401`) | Exact inverted-index hit on `EXP-2026-409`! | **Sparse** |
| *"SLA for Tier-1 customer `Acme-Fin` P1 outage"* | Captures `"high-severity outage response time"` | Pins exact product/tier/customer name | **Both together** |

**Critical Coupling Warning**: The query embedding **must** use the exact same `embedding_model` + `version` + `dimensions` as the active vector index. Verify this via config assertion at API startup!

---

## 5. Retrieval Fusion (Combining Incomparable Score Scales)

### Why You Cannot Just Add Raw Scores
- **Cosine similarity** lives in `[-1, 1]` (real text hits usually cluster tightly in `[0.55, 0.88]`).
- **BM25** is unbounded `[0, ∞)` and depends heavily on corpus size, term rarity, and query length (`4.2` for a common query vs `38.7` for a rare product code!).
- Adding `0.78 + 38.7 = 39.48` lets BM25 **completely obliterate** the dense branch.

### Alternative 1: Reciprocal Rank Fusion (RRF) — **Recommended Default**
Ignores raw scores entirely and fuses strictly by **rank position** (`1` = best):

$$\text{RRF}(d) = \sum_{b \in \{\text{dense}, \text{sparse}\}} \frac{1}{k + \text{rank}_b(d)} \qquad (k = 60 \text{ standard constant})$$

*(If a document does not appear in a branch's top-K, that branch contributes `0`.)*

#### Worked Numerical Example (`k = 60`)
Suppose Dense returns `[cA, cB, cC]` and Sparse returns `[cC, cD, cA]`:

| Chunk | Dense Rank (Score) | Sparse Rank (BM25) | RRF Computation | Final RRF Score | Fused Rank |
| --- | --- | --- | --- | --- | --- |
| **`cA`** | 1 (`0.86`) | 3 (`11.2`) | $\frac{1}{61} + \frac{1}{63} = 0.01639 + 0.01587$ | **0.03226** | **#1** |
| **`cC`** | 3 (`0.79`) | 1 (`29.4`) | $\frac{1}{63} + \frac{1}{61} = 0.01587 + 0.01639$ | **0.03226** | **#1 (tie)** |
| **`cB`** | 2 (`0.84`) | absent | $\frac{1}{62} + 0 = 0.01613$ | **0.01613** | **#3** |
| **`cD`** | absent | 2 (`19.8`) | $0 + \frac{1}{62} = 0.01613$ | **0.01613** | **#3 (tie)** |

**Notice the magic of RRF**: Chunks that show up strongly in **both** branches (`cA`, `cC`) shoot dramatically ahead of single-branch outliers (`cB`, `cD`), and zero calibration is required!

### Why Does `k = 60` Work?
- Small `k` (e.g., `1` or `10`): heavily rewards `#1` hits over `#5` hits (spikier, favors exact-match spikes).
- Large `k` (e.g., `60`): smooths rank differences so consensus across branches dominates. Tune `k` only on your golden eval set!

### Alternative 2: Weighted Score Fusion (Min-Max Normalized)
Normalize each branch's candidate scores into `[0, 1]`, then linearly combine:

$$s_{\text{norm}}(d) = \frac{s(d) - s_{\min}}{s_{\max} - s_{\min} + \epsilon}, \qquad \text{Score}(d) = \alpha \cdot s^{\text{dense}}_{\text{norm}}(d) + (1 - \alpha) \cdot s^{\text{sparse}}_{\text{norm}}(d)$$

#### Worked Example (`α = 0.6`)
- Dense raw scores: `cA=0.86`, `cB=0.84`, `cC=0.79` → min-max: `cA=1.00`, `cB=0.71`, `cC=0.00`
- Sparse raw scores: `cC=29.4`, `cD=19.8`, `cA=11.2` → min-max: `cC=1.00`, `cD=0.47`, `cA=0.00`
- Weighted (`0.6·dense + 0.4·sparse`):
  - `cA`: `0.6(1.00) + 0.4(0.00) = 0.600`
  - `cB`: `0.6(0.71) + 0.4(0.00) = 0.426`
  - `cC`: `0.6(0.00) + 0.4(1.00) = 0.400`
  - `cD`: `0.6(0.00) + 0.4(0.47) = 0.188`

**Pitfall of Min-Max**: If *all* sparse scores are garbage (e.g., `[0.2, 0.19, 0.18]`), min-max artificially stretches `0.2` up to `1.0`! (Mitigate with z-score or theoretical/DBSF normalization.) That's why **RRF is the safest default**, and weighted fusion is worth testing only once your eval harness is live.
