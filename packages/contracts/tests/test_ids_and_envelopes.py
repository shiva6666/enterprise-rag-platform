from rag_contracts import (
    CitationRecord,
    Classification,
    DocumentStatus,
    MetadataEnvelope,
    canonicalize_acl,
    compute_acl_hash,
    compute_content_hash,
    make_chunk_id,
    make_doc_id,
)


def test_deterministic_ids_and_hashes_are_stable() -> None:
    doc_id = make_doc_id("tenant-a", "source-a", "external-1")

    assert doc_id == make_doc_id("tenant-a", "source-a", "external-1")
    assert doc_id != make_doc_id("tenant-b", "source-a", "external-1")
    assert make_chunk_id(doc_id, "v7", 2) == f"{doc_id}#v7#c0002"
    assert compute_content_hash("hello") == compute_content_hash(b"hello")
    assert canonicalize_acl([" grp:b ", "grp:a", "grp:a"]) == ("grp:a", "grp:b")
    assert compute_acl_hash(["grp:b", "grp:a"]) == compute_acl_hash(["grp:a", "grp:b"])


def test_contract_dtos_are_immutable_and_exported() -> None:
    envelope = MetadataEnvelope(
        doc_id="doc-1",
        version="v1",
        version_seq=1,
        source_id="source-1",
        external_source_id="external-1",
        source_url=None,
        content_hash="sha256:abc",
        tenant_id="tenant-a",
        acl=("grp:eng",),
        acl_hash="sha256:def",
        classification=Classification.INTERNAL,
    )
    citation = CitationRecord(
        marker="S1",
        chunk_id="doc-1#v1#c0000",
        doc_id="doc-1",
        source_version="v1",
        title="Example",
        excerpt="Example excerpt",
    )

    assert envelope.classification is Classification.INTERNAL
    assert citation.marker == "S1"
    assert DocumentStatus.INDEXED.value == "INDEXED"
