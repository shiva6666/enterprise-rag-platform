"use client";

import React, { FormEvent, useCallback, useEffect, useState } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

interface Citation {
  marker: string;
  chunk_id: string;
  doc_id: string;
  source_version: string;
  title: string;
  excerpt: string;
  section_heading?: string | null;
  page_number?: number | null;
  updated_at?: string | null;
  source_url?: string | null;
}

interface DocSummary {
  doc_id: string;
  title: string;
  status: string;
  active_version?: string | null;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  traceId?: string;
}

interface Persona {
  label: string;
  userId: string;
  tenantId: string;
  groups: string[];
  maxClassification: "PUBLIC" | "INTERNAL" | "CONFIDENTIAL" | "RESTRICTED";
}

const PERSONAS: Persona[] = [
  {
    label: "Engineering (grp:eng)",
    userId: "u_eng",
    tenantId: "t_dev",
    groups: ["grp:eng"],
    maxClassification: "CONFIDENTIAL",
  },
  {
    label: "Finance (grp:finance)",
    userId: "u_finance",
    tenantId: "t_dev",
    groups: ["grp:finance"],
    maxClassification: "CONFIDENTIAL",
  },
];

export default function HomePage() {
  const [personaIdx, setPersonaIdx] = useState(0);
  const [token, setToken] = useState<string>("");
  const [docs, setDocs] = useState<DocSummary[]>([]);
  const [uploadStatus, setUploadStatus] = useState<string>("");
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [aclGroups, setAclGroups] = useState<string[]>(["grp:eng"]);
  const [classification, setClassification] = useState("INTERNAL");

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [query, setQuery] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);

  const persona = PERSONAS[personaIdx];

  const fetchTokenAndDocs = useCallback(async (p: Persona) => {
    try {
      const tokRes = await fetch(`${API_BASE}/v1/auth/dev-token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tenant_id: p.tenantId,
          user_id: p.userId,
          groups: p.groups,
          roles: ["reader"],
          max_classification: p.maxClassification,
        }),
      });
      if (!tokRes.ok) {
        setUploadStatus(`Auth failed (${tokRes.status}). Is rag-api running on ${API_BASE}?`);
        return;
      }
      const tokJson = (await tokRes.json()) as { access_token: string };
      setToken(tokJson.access_token);

      const docRes = await fetch(`${API_BASE}/v1/documents`, {
        headers: { Authorization: `Bearer ${tokJson.access_token}` },
      });
      if (docRes.ok) {
        const docJson = (await docRes.json()) as { documents: DocSummary[] };
        setDocs(docJson.documents);
      }
    } catch {
      setUploadStatus(`Cannot reach API at ${API_BASE}.`);
    }
  }, []);

  useEffect(() => {
    void fetchTokenAndDocs(persona);
    setActiveCitation(null);
  }, [persona, fetchTokenAndDocs]);

  const toggleAclGroup = (grp: string) => {
    setAclGroups((prev) =>
      prev.includes(grp) ? prev.filter((g) => g !== grp) : [...prev, grp]
    );
  };

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || !token) return;
    setUploadStatus("Uploading...");
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    form.append("acl", aclGroups.join(","));
    form.append("classification", classification);

    const res = await fetch(`${API_BASE}/v1/documents/upload`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    });
    const body = await res.json();
    if (!res.ok) {
      setUploadStatus(`Upload rejected: ${body.detail ?? res.statusText}`);
      return;
    }
    setUploadStatus(`Queued ${body.doc_id} (${body.version}). Run worker to index.`);
    setFile(null);
    setTitle("");
    await fetchTokenAndDocs(persona);
  };

  const handleAsk = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (!trimmed || !token || streaming) return;
    setQuery("");
    setStreaming(true);

    const userMsg: ChatMessage = {
      id: `u_${Date.now()}`,
      role: "user",
      content: trimmed,
      citations: [],
    };
    const botId = `a_${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      userMsg,
      { id: botId, role: "assistant", content: "", citations: [] },
    ]);

    try {
      const res = await fetch(`${API_BASE}/v1/chat/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ query: trimmed, top_k: 8 }),
      });
      if (!res.ok || !res.body) {
        const errText = await res.text();
        setMessages((prev) =>
          prev.map((m) => (m.id === botId ? { ...m, content: `Error: ${errText}` } : m))
        );
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() ?? "";

        for (const raw of events) {
          let eventName = "";
          let dataStr = "";
          for (const line of raw.split("\n")) {
            if (line.startsWith("event: ")) eventName = line.slice(7).trim();
            if (line.startsWith("data: ")) dataStr += line.slice(6);
          }
          if (!dataStr) continue;
          const payload = JSON.parse(dataStr);

          if (eventName === "meta") {
            setMessages((prev) =>
              prev.map((m) => (m.id === botId ? { ...m, traceId: payload.trace_id } : m))
            );
          } else if (eventName === "token") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === botId ? { ...m, content: m.content + payload.delta } : m
              )
            );
          } else if (eventName === "citations") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === botId
                  ? {
                      ...m,
                      citations: payload.citations ?? [],
                      content: payload.validated_answer ?? m.content,
                    }
                  : m
              )
            );
          }
        }
      }
    } finally {
      setStreaming(false);
    }
  };

  const renderWithCitations = (text: string, citations: Citation[]) => {
    const byMarker = new Map(citations.map((c) => [c.marker, c]));
    const parts = text.split(/(\[S\d+\])/g);
    return parts.map((part, idx) => {
      const match = part.match(/^\[(S\d+)\]$/);
      if (match) {
        const citation = byMarker.get(match[1]);
        if (citation) {
          return (
            <button
              key={idx}
              type="button"
              className="cite-pill"
              onClick={() => setActiveCitation(citation)}
              title={`${citation.title} (p.${citation.page_number ?? "?"})`}
            >
              {match[1]}
            </button>
          );
        }
      }
      return <span key={idx}>{part}</span>;
    });
  };

  return (
    <div className={`shell ${activeCitation ? "" : "no-drawer"}`}>
      <aside className="sidebar">
        <div>
          <h2>Enterprise RAG</h2>
          <div className="muted">Phase 1 · ACL-aware vertical slice</div>
        </div>

        <div className="card">
          <div className="muted" style={{ marginBottom: 6 }}>
            Active Dev Identity (HS256 JWT)
          </div>
          <select
            value={personaIdx}
            onChange={(e) => setPersonaIdx(Number(e.target.value))}
          >
            {PERSONAS.map((p, i) => (
              <option key={p.userId} value={i}>
                {p.label}
              </option>
            ))}
          </select>
          <div className="row" style={{ marginTop: 8 }}>
            <span className="badge">{persona.tenantId}</span>
            <span className="badge">{persona.userId}</span>
            <span className="badge">{persona.maxClassification}</span>
          </div>
        </div>

        <form className="card" onSubmit={handleUpload} style={{ display: "grid", gap: 8 }}>
          <strong>Upload Document</strong>
          <div className="muted">PDF, DOCX, Markdown, HTML, TXT</div>
          <input
            type="file"
            accept=".pdf,.docx,.md,.markdown,.html,.htm,.txt"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <input
            type="text"
            placeholder="Optional title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <select
            value={classification}
            onChange={(e) => setClassification(e.target.value)}
          >
            <option value="PUBLIC">PUBLIC</option>
            <option value="INTERNAL">INTERNAL</option>
            <option value="CONFIDENTIAL">CONFIDENTIAL</option>
            <option value="RESTRICTED">RESTRICTED</option>
          </select>
          <div className="row">
            {["grp:eng", "grp:finance"].map((grp) => (
              <label key={grp} className="muted" style={{ display: "flex", gap: 4 }}>
                <input
                  type="checkbox"
                  checked={aclGroups.includes(grp)}
                  onChange={() => toggleAclGroup(grp)}
                />
                {grp}
              </label>
            ))}
          </div>
          <button className="primary" type="submit" disabled={!file || !token}>
            Upload &amp; Queue
          </button>
          {uploadStatus && <div className="muted">{uploadStatus}</div>}
        </form>

        <div className="card" style={{ overflowY: "auto", flex: 1 }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
            <strong>Visible Documents ({docs.length})</strong>
            <button type="button" onClick={() => void fetchTokenAndDocs(persona)}>
              Refresh
            </button>
          </div>
          {docs.length === 0 ? (
            <div className="muted">No documents visible to {persona.userId}.</div>
          ) : (
            docs.map((doc) => (
              <div key={doc.doc_id} className="doc-item">
                <div>{doc.title}</div>
                <div className="muted">
                  {doc.doc_id} · {doc.status}
                  {doc.active_version ? ` · ${doc.active_version}` : ""}
                </div>
              </div>
            ))
          )}
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <strong>Grounded Chat</strong>
            <div className="muted">
              Pre-filtered by tenant, ACL &amp; classification before LLM sees evidence
            </div>
          </div>
          <span className="badge">SSE streaming</span>
        </header>

        <section className="messages">
          {messages.length === 0 && (
            <div className="muted">
              Ask a question against documents accessible to <strong>{persona.label}</strong>.
              Click any inline <code>[S1]</code> pill to inspect exact page provenance.
            </div>
          )}
          {messages.map((m) => (
            <div key={m.id} className={`msg ${m.role}`}>
              <div>{renderWithCitations(m.content, m.citations)}</div>
              {m.citations.length > 0 && (
                <div className="row" style={{ marginTop: 10 }}>
                  {m.citations.map((c) => (
                    <button
                      key={c.marker}
                      type="button"
                      className="cite-pill"
                      onClick={() => setActiveCitation(c)}
                    >
                      [{c.marker}] {c.title}
                      {c.page_number ? ` · p.${c.page_number}` : ""}
                    </button>
                  ))}
                </div>
              )}
              {m.traceId && (
                <div className="muted" style={{ marginTop: 6 }}>
                  trace_id: {m.traceId}
                </div>
              )}
            </div>
          ))}
        </section>

        <form className="composer" onSubmit={handleAsk}>
          <input
            type="text"
            placeholder="Ask a question..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            disabled={streaming}
          />
          <button className="primary" type="submit" disabled={streaming || !query.trim()}>
            {streaming ? "Streaming..." : "Ask"}
          </button>
        </form>
      </main>

      {activeCitation && (
        <aside className="drawer">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h3>Source [{activeCitation.marker}]</h3>
            <button type="button" onClick={() => setActiveCitation(null)}>
              Close
            </button>
          </div>
          <div className="card">
            <div style={{ fontWeight: 600 }}>{activeCitation.title}</div>
            <div className="muted" style={{ marginTop: 4 }}>
              doc_id: {activeCitation.doc_id}
              <br />
              chunk_id: {activeCitation.chunk_id}
              <br />
              version: {activeCitation.source_version}
              {activeCitation.page_number ? (
                <>
                  <br />
                  page: {activeCitation.page_number}
                </>
              ) : null}
              {activeCitation.section_heading ? (
                <>
                  <br />
                  section: {activeCitation.section_heading}
                </>
              ) : null}
            </div>
          </div>
          <div className="card">
            <div className="muted" style={{ marginBottom: 6 }}>
              Retrieved Excerpt
            </div>
            <div style={{ whiteSpace: "pre-wrap" }}>{activeCitation.excerpt}</div>
          </div>
        </aside>
      )}
    </div>
  );
}
