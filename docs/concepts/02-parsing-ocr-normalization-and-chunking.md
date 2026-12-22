# 02 — Document Parsing, OCR, Normalization & Chunking Architecture

> **Diagrams Covered**: Diagram 1/3 (Sections C, D).
>
> **Core Engineering Problem**: Garbage in, garbage out. Most "LLM hallucination" bugs in enterprise RAG actually originate here — mangled PDF tables, invisible scanned text, boilerplate footer noise injected into every chunk, or chunks sliced straight through the middle of a policy exception.

---

## 1. The Document Processing Pipeline

Runs on stateless ingestion workers. Notice the **immutable metadata envelope** travels alongside every transformation step so provenance is never lost.

```mermaid
flowchart LR
    RAW["Raw File Bytes<br/>(from Object Store / Connector)"] --> S1["1. File Validation<br/>• Magic bytes vs ext<br/>• MIME & size limit<br/>• Malware scan<br/>• Content hash dedupe"]
    S1 -- "Reject" --> Q["FAILED / Quarantine"]
    S1 -- "Pass" --> S2{"Has usable<br/>text layer?"}
    S2 -- "Yes" --> P["2. Document Parsing<br/>• Layout & headings<br/>• Page boundaries<br/>• Table extraction<br/>• File metadata"]
    S2 -- "No (scanned/image)" --> O["3. OCR + Multimodal<br/>• Tesseract / Docling / VLM<br/>• Table recognition<br/>• Image descriptions"]
    P --> S4["4. Normalization<br/>• Unicode NFC<br/>• Header/footer strip<br/>• Whitespace cleanup<br/>• Preserve structure"]
    O --> S4
    S4 --> S5["5. Metadata Enrichment<br/>• Title, author, dates<br/>• Dept, classification<br/>• tenant_id & ACL"]
    S5 --> OUT["Parsed Document<br/>(Clean text + Structure tree<br/>+ Metadata Envelope)"]
```

### Stage-by-Stage Engineering Details

#### Stage 1 — File Validation (Security + Cost Gate)
- **Magic bytes vs extension**: Never trust `.pdf` or `.docx` extensions. Inspect leading bytes (`%PDF-`, `PK\x03\x04`, etc.) via `libmagic` to prevent parser exploits and disguised executables.
- **Size & decompression limits**: Guard against zip bombs (`.docx`/`.xlsx`/`.pptx` are ZIP archives — enforce max uncompressed ratio and entry count).
- **Malware scanning**: Stream through ClamAV or cloud scanning before touching heavy parsers.
- **Parser isolation**: Run complex document parsers with resource limits and least privilege; file validation and malware scanning do not eliminate parser vulnerabilities.
- **Content-hash deduplication**: Check `sha256(raw_bytes)`. If identical bytes already exist in the tenant for another source copy, avoid duplicate OCR/embedding work while preserving distinct `doc_id`/ACL references if needed.

#### Stage 2 — Layout-Aware Document Parsing
Plain `pdf.extract_text()` destroys enterprise documents:
- Multi-column PDFs get read horizontally across columns (nonsensical sentence splicing).
- Tables collapse into unaligned number soup (`200 300 450 EMEA APAC NA`).
- Headings lose hierarchy (`§2.1 Limits` becomes plain text indistinguishable from body prose).

**What to extract into your Parsed Document AST/JSON**:
- Exact **page numbers** (`page_number`) — critical for clickable UI citations that jump to page 4.
- **Structural tree** (`section_heading`, breadcrumb path like `Expense Policy > §2 Refunds > §2.1 Limits`).
- **Tables as structured Markdown or HTML** preserving row + column headers (LLMs reason *far* better over Markdown tables than space-padded text).
- **Native file metadata**: title, author, `created_at`, `modified_at`, language.
- **Tooling options**: Docling, Unstructured, Apache Tika, PyMuPDF (`fitz`) + `pdfplumber`, Marker, or cloud layout APIs (Azure Document Intelligence, Google Document AI).

#### Stage 3 — OCR + Multimodal Routing (Only When Needed)
OCR is 10–50× slower and costlier than native parsing. **Route selectively**:
- Check text density per page: e.g., if `chars_on_page < 50` AND page contains raster images → route *that specific page* (not the whole PDF!) to OCR.
- Also catch **corrupt font encodings** (common in legacy PDFs): text exists, but has a high ratio of replacement characters (`\uFFFD`), glyph placeholders such as `cid:123`, or non-printable characters → fallback to OCR.
- **Table & chart understanding**: For complex charts/diagrams inside slides (PPTX) or PDFs, optionally pass cropped figures to a Vision-Language Model (VLM) to generate a concise textual description (cost-gated by tenant config!).

#### Stage 4 — Normalization (Noise Removal Without Flattening)
- Enterprise PDFs repeat boilerplate on every single page. If left in, *every* chunk contains `"CONFIDENTIAL — Acme Corp — Page 4 of 22 — Legal Disclaimer"`, polluting BM25 term statistics and embedding vectors.
- **Unicode normalization**: NFC canonicalizes decomposed accents (`e` + combining acute → `é`) so equivalent text matches reliably. NFC does not expand compatibility ligatures such as `ﬁ`; apply targeted, documented substitutions or a policy-approved compatibility normalization when needed.
- **Repeated header/footer stripping**: Detect lines appearing at the top/bottom of `> 60%` of pages (normalizing away page digits) and strip them.
- **Whitespace & hyphenation repair**: Join line-break hyphens (`re-\nimbursement` → `reimbursement`), collapse erratic blank lines.
- **Preserve structural markers**: Keep Markdown headings (`#`, `##`), list markers (`-`, `1.`), code fences (```` ``` ````), and table delimiters (`|`) intact for the chunker.

#### Stage 5 — Metadata Enrichment
Attach the authoritative **metadata envelope** (which travels unchanged through chunking, embedding, indexing, and auditing):

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ METADATA ENVELOPE (propagated through every pipeline stage)                │
│ doc_id · version · source_ref · content_hash · tenant_id · acl · classif.  │
│ title · author · created_at · modified_at · department · language          │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Chunking Architecture (The Highest-Leverage Quality Lever)

Why chunk at all?
1. **Embedding dilution**: A 40-page PDF compressed into one 1024-d vector averages together travel policy, laptop stipends, and visa rules — it matches nothing sharply.
2. **LLM context economy**: You want 6–10 focused passages (~3.5k tokens), not 3 entire manuals.
3. **Precise citations & ACL granularity**: Citations jump to exact `page 4 · §2.1 Limits`.

### From Document → Structure → Chunks → Chunk Record

```text
Original Document          Sections            Paragraphs / Blocks      Chunks (with overlap)
┌─────────────────┐      ┌───────────┐        ┌─────────────────┐      ┌───────────────┐
│ Expense Policy  │      │ §1 Travel │        │ [§1 intro para] │      │ chunk 0       │
│ v7 · 22 pages   │ ───▶ ├───────────┤  ───▶  ├─────────────────┤ ───▶ ├───────────────┤◄─ overlap
│                 │      │ §2 Refunds│        │ [§2.1 table]    │      │ chunk 1       │   (e.g. 10-15%)
│                 │      ├───────────┤        ├─────────────────┤      ├───────────────┤◄─ overlap
│                 │      │ §3 Excep. │        │ [§2.1 bullets]  │      │ chunk 2       │
└─────────────────┘      └───────────┘        ├─────────────────┤      └───────────────┘
                                              │ [§3 exceptions] │      ┌───────────────┐
                                              └─────────────────┘      │ chunk 3       │
                                                                       └───────────────┘
```

### Canonical Chunk Record (`chunk 2`)
```json
{
  "chunk_id": "doc_8812#v7#c0002",
  "parent_doc_id": "doc_8812",
  "doc_version": "v7",
  "chunk_index": 2,
  "section_heading": "§2 Refunds > §2.1 Limits",
  "page_number": 4,
  "char_offsets": [10233, 11910],
  "token_count": 412,
  "text": "Document: Expense Policy (v7) | Section: §2 Refunds > §2.1 Limits\n\nHotel reimbursement in EMEA is capped at 200 EUR per night...",
  "tenant_id": "t_acme",
  "acl": ["grp:finance", "grp:emea-staff"],
  "classification": "CONFIDENTIAL"
}
```

> **Pro Tip — Contextual Header Prefixing**: Notice the first line of `text`: prepending `Document: <title> | Section: <breadcrumb>` *before* embedding and BM25 indexing solves the #1 chunking failure mode — orphan sentences like *"It applies only to managers."* suddenly know *which policy* and *which section* "it" refers to!

---

## 3. All 6 Chunking Strategies Compared

No single strategy wins everywhere. Choose **per document type**, then benchmark on your golden eval set (`Recall@20` & `NDCG@10`).

| Strategy | How It Works | Visual | Best For | Pitfalls |
| --- | --- | --- | --- | --- |
| **1. Fixed-Size (N tokens)** | Slice blindly every `N` tokens (e.g., 512) with overlap `O` (e.g., 64) | `[====][====][====]` | Quick baseline; homogeneous plain prose | Cuts sentences, tables, and code blocks in half |
| **2. Recursive Character** | Try splitting by `\n\n` → `\n` → sentence → word until `<= max_tokens` | `[Para 1][Para 2+3][Para 4]` | Strong general default for wikis, emails, articles | Still ignores semantic shifts across long paragraphs |
| **3. Heading / Structure-Aware** | Split on AST boundaries (`H1`/`H2`/`H3`), keeping tables, lists & code blocks atomic | `[H2: Intro][H2: Table][H2: Code]` | Policy manuals, runbooks, RFCs, API docs, legal contracts | Huge sections need secondary recursive split; tiny sections need merging |
| **4. Semantic Chunking** | Embed sentences, compute adjacent cosine similarity; break where similarity dips sharply | `[sim .89 .85] │ [sim .31] │ [sim .88]` | Unstructured transcripts, essays, scraped web pages without headings | Slow/costly at ingest; sensitive to threshold tuning; marginal lift over good structure-aware splitting |
| **5. Overlapping Windows** | Repeat tail tokens (typically 10–15%) of chunk `i` at start of chunk `i+1` | `[AAAA_BB][BB_CCCC][CC_DD]` | Preserves boundary conditions & cross-sentence references | Inflates storage/embedding cost by 10–20%; can surface duplicate adjacent chunks (mitigate with dedupe) |
| **6. Parent-Child (Hierarchical)** | Embed small **child** chunks (128–256 tok) for sharp retrieval; send enclosing **parent** chunk (800–1200 tok) to LLM | Child match → Parent context | Complex technical docs, contracts, policies with exceptions | Requires storing `parent_id` + fetching parent text in Context Assembly |

### Visualizing Parent-Child Retrieval

```text
Parent Chunk P1 (900 tokens — stored in Metadata DB, NOT embedded)
┌────────────────────────────────────────────────────────────────────┐
│ §2.1 Hotel Reimbursement Policy                                    │
│ ┌─────────────────┐ ┌─────────────────┐ ┌────────────────────────┐ │
│ │ Child c01 (180t)│ │ Child c02 (210t)│ │ Child c03 (195t)       │ │
│ │ "EMEA cap is    │ │ "Exceptions req │ │ "Receipts > 25 EUR     │ │
│ │ 200 EUR/night"  │ │ VP approval..." │ │ must be attached..."   │ │
│ └────────▲────────┘ └─────────────────┘ └────────────────────────┘ │
└──────────┼─────────────────────────────────────────────────────────┘
           │
  1. Vector/BM25 matches Child c01 sharply (no dilution!)
  2. Context Builder fetches full Parent P1 → LLM sees the VP exception too!
```

---

## 4. Handling Tricky Enterprise Artifacts

### Tables (Don't Destroy the Grid)
- Keep small/medium tables (`< 600` tokens) **intact inside one chunk**, converted to Markdown.
- For large tables (`> 600` tokens, e.g., 200-row pricing sheets): split by row groups **AND repeat the header row** at the top of every split chunk! Otherwise chunk 3 contains `| Enterprise | 4500 | 99.99% |` with no column names.
- Never split mid-row.

### Legal & Policy Documents ("Exceptions" Problem)
A policy rule in §2.1 often has its exception in §2.4 (*"Except for EMEA executives..."*).
- Mitigation: **Parent-child chunking** OR **neighbor expansion** (`chunk_index ± 1`) during Context Assembly (Diagram 2/3, step G).

### Code Blocks & Configs
- Keep fenced code blocks atomic where possible; include enclosing heading + language tag.
- Use unstemmed keyword indexing (Diagram 1/3, step F) so symbols like `ERR_CONN_REFUSED` or `EXP-2026` match verbatim.

---

## 5. Practical Chunk Sizing Rules of Thumb

| Document Type | Recommended Strategy | Target Child Size | Overlap | Notes |
| --- | --- | --- | --- | --- |
| Policies / Contracts / RFCs | Heading-aware + Parent-Child | 200–350 tok (parent 800–1200) | 10% | Always prepend section breadcrumb |
| Technical Runbooks / Docs | Structure-aware (code/table atomic) | 300–512 tok | 10–15% | Preserve CLI flags & error codes verbatim |
| FAQs / Knowledge Articles | 1 Q+A pair = 1 chunk | 100–400 tok | 0% | Zero overlap prevents cross-FAQ contamination |
| Slack / Email Threads | Thread-windowed | 250–600 tok | 1–2 msgs | Include sender, date, channel metadata |
| Spreadsheets / CSV | Row-group + repeated header | 250–500 tok | 0% (header repeated) | Better yet: answer aggregations via SQL/tool, not RAG! |

> **Golden Rule**: Measure `chunk_size` in **tokens** (using your embedding model's tokenizer, e.g., `tiktoken`), **not characters**. Dense code or non-English scripts have vastly different char-to-token ratios.
