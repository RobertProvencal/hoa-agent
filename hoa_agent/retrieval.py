"""Retrieval over the HOA governing documents.

Each document is split on its "## [ID] Title" headings, so every chunk is one
citable section. Retrieval is BM25 (keyword ranking): no embedding model or
extra API key is needed, and results are deterministic, which keeps evals
repeatable. The trade-off: BM25 misses paraphrases that share no words with
the section (see README, "Things I'm unsure about").
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
SECTION_RE = re.compile(r"^## \[(?P<id>[A-Z]+-\d+)\] (?P<title>.+)$", re.MULTILINE)


def load_sections(docs_dir: Path = DOCS_DIR) -> list[Document]:
    """Split every markdown file into one Document per "## [ID]" section."""
    sections: list[Document] = []
    for path in sorted(docs_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        doc_title = text.splitlines()[0].lstrip("# ").strip()
        matches = list(SECTION_RE.finditer(text))
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[match.end():end].strip()
            section_id = match.group("id")
            title = match.group("title").strip()
            sections.append(
                Document(
                    # Title is included in the indexed text so headings help ranking.
                    page_content=f"{title}\n{body}",
                    metadata={"id": section_id, "title": title, "document": doc_title},
                )
            )
    return sections


@lru_cache(maxsize=4)
def get_retriever(k: int = 4) -> BM25Retriever:
    retriever = BM25Retriever.from_documents(load_sections())
    retriever.k = k
    return retriever


def search(query: str, k: int = 4) -> list[Document]:
    return get_retriever(k).invoke(query)


def format_results(docs: list[Document]) -> str:
    if not docs:
        return "No matching sections found."
    parts = []
    for d in docs:
        parts.append(f"[{d.metadata['id']}] {d.metadata['title']} ({d.metadata['document']})\n{d.page_content}")
    return "\n\n---\n\n".join(parts)
