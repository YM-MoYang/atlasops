from __future__ import annotations

from pathlib import Path

import pytest
from qdrant_client import QdrantClient
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.bootstrap import bootstrap_seed_data
from atlasops.config import load_dotenv, load_project_dotenv, parse_dotenv_lines
from atlasops.conversation import ConversationalRetrievalService
from atlasops.db.models import Base
from atlasops.db.session import clear_engine_cache, get_engine
from atlasops.dense_index import QdrantDenseIndex
from atlasops.embedding import FeatureHashEmbedder
from atlasops.hybrid import HybridRetrievalService
from atlasops.multihop import MultiHopRetrievalService
from atlasops.reranking import LexicalCrossEncoderReranker, RerankRetrievalService
from atlasops.retrieval import DenseRetrievalService
from atlasops.runtime import (
    clear_runtime_caches,
    get_cached_embedding_provider,
    get_cached_reranker_provider,
    get_shared_qdrant_client,
)
from atlasops.sparse import SparseRetrievalService


def test_dotenv_parser_and_loader_respect_existing_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# comment\n'
        'ATLASOPS_TEST_A=hello\n'
        'ATLASOPS_TEST_B="quoted value"\n'
        'export ATLASOPS_TEST_C=three\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("ATLASOPS_TEST_A", "preset")
    monkeypatch.delenv("ATLASOPS_TEST_B", raising=False)
    monkeypatch.delenv("ATLASOPS_TEST_C", raising=False)

    parsed = parse_dotenv_lines(env_file.read_text(encoding="utf-8"))
    assert parsed == {
        "ATLASOPS_TEST_A": "hello",
        "ATLASOPS_TEST_B": "quoted value",
        "ATLASOPS_TEST_C": "three",
    }

    loaded = load_dotenv(env_file, override=False)
    assert "ATLASOPS_TEST_A" not in loaded
    assert loaded["ATLASOPS_TEST_B"] == "quoted value"
    assert loaded["ATLASOPS_TEST_C"] == "three"
    assert load_project_dotenv() == {}


def test_runtime_caches_reuse_providers_and_qdrant_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_runtime_caches()
    monkeypatch.setenv("ATLASOPS_EMBEDDING_MODE", "feature_hash")
    monkeypatch.setenv("ATLASOPS_RERANKER_MODE", "lexical")
    monkeypatch.delenv("ATLASOPS_QDRANT_URL", raising=False)
    monkeypatch.setenv("ATLASOPS_QDRANT_PATH", str(tmp_path / "qdrant"))

    try:
        emb_1 = get_cached_embedding_provider()
        emb_2 = get_cached_embedding_provider()
        rerank_1 = get_cached_reranker_provider()
        rerank_2 = get_cached_reranker_provider()
        client_1 = get_shared_qdrant_client()
        client_2 = get_shared_qdrant_client()

        assert emb_1 is emb_2
        assert rerank_1 is rerank_2
        assert client_1 is client_2
    finally:
        clear_runtime_caches()


def test_bootstrap_seed_data_is_idempotent_and_searchable(tmp_path: Path) -> None:
    clear_engine_cache()
    db_path = tmp_path / "nested" / "atlasops.db"
    database_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = get_engine(database_url)
    Base.metadata.create_all(engine)
    client = QdrantClient(":memory:")
    embedder = FeatureHashEmbedder(dimension=256)

    try:
        with Session(engine) as session:
            first = bootstrap_seed_data(
                session=session,
                qdrant_client=client,
                embedder=embedder,
                collection_name="test_bootstrap",
                database_url=database_url,
            )
            second = bootstrap_seed_data(
                session=session,
                qdrant_client=client,
                embedder=embedder,
                collection_name="test_bootstrap",
                database_url=database_url,
            )

            assert first.tenants == 2
            assert first.users == 6
            assert first.revisions == 10
            assert first.indexed_chunks > 0
            assert second == first

            index = QdrantDenseIndex(
                client,
                collection_name="test_bootstrap",
                vector_size=embedder.dimension,
            )
            dense = DenseRetrievalService(session, index, embedder, min_score=0.1)
            sparse = SparseRetrievalService.from_session(session, minimum_score=1.0)
            hybrid = HybridRetrievalService(session, dense, sparse)
            rerank = RerankRetrievalService(hybrid, LexicalCrossEncoderReranker())
            conv = ConversationalRetrievalService(
                MultiHopRetrievalService(rerank, session=session)
            )
            result = conv.search_with_trace(
                UserContext(
                    tenant_id="tenant-acme",
                    user_id="acme-ops-1",
                    groups=frozenset({"all", "ops", "payments"}),
                ),
                "How long are Acme production backups retained?",
                top_k=5,
            )
            assert result.retrieval.status == "ok"
            assert any(
                hit.logical_document_id == "acme-backup-policy"
                for hit in result.retrieval.hits
            )
    finally:
        client.close()
        engine.dispose()
        clear_engine_cache()
