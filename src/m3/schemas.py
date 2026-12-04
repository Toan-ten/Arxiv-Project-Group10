"""Explicit Arrow schemas shared by input acceptance, export and release."""
import pyarrow as pa

TABLES = ("papers", "references", "elements", "hierarchy", "bibtex", "predictions")

PREDICTIONS_SCHEMA = pa.schema([
    pa.field("arxiv_id", pa.string(), False),
    pa.field("partition", pa.dictionary(pa.int32(), pa.string()), False),
    pa.field("citation_key", pa.string(), False),
    pa.field("groundtruth_arxiv_id", pa.string()),
    *[pa.field(f"cand_{i}", pa.string()) for i in range(1, 6)],
])


def canonical_schemas() -> dict[str, pa.Schema]:
    """Canonical schemas of the five input tables (M1 tables v3 and M2)."""
    string, dictionary = pa.string(), pa.dictionary(pa.int32(), pa.string())
    names = pa.list_(string)
    return {
        "papers": pa.schema([pa.field("arxiv_id", string, False), pa.field("title", string),
                             pa.field("authors", names), pa.field("submission_date", string),
                             pa.field("revised_dates", names), pa.field("venue", string)]),
        "references": pa.schema([pa.field("arxiv_id", string, False), pa.field("ref_arxiv_id", string, False),
                                 pa.field("ref_title", string), pa.field("ref_authors", names),
                                 pa.field("ref_submission_date", string), pa.field("ref_s2_id", string)]),
        "elements": pa.schema([pa.field("element_id", string, False), pa.field("arxiv_id", string, False),
                               pa.field("kind", dictionary, False), pa.field("content", string)]),
        "hierarchy": pa.schema([pa.field("arxiv_id", string, False), pa.field("version", pa.int64(), False),
                                pa.field("element_id", string, False), pa.field("parent_id", string, False)]),
        "bibtex": pa.schema([pa.field("arxiv_id", string, False), pa.field("citation_key", string, False),
                             pa.field("entry_type", dictionary, False), pa.field("title", string),
                             pa.field("authors", names), pa.field("year", pa.int64()), pa.field("doi", string),
                             pa.field("journal", string), pa.field("url", string)]),
    }

