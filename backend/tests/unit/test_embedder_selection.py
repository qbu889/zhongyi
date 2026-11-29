"""`indexer_default_embedder()` 的后端选择（M5 收口：真实 BGE-M3 接线）。

默认必须是 HashingEmbedder——单测/CI 不得下载模型；显式 `EMBED_BACKEND=bge-m3`
才走真实模型，且进程内只构造一次（索引与查询共用同一实例，避免逐请求冷启动）。
"""

from app.admin.reindex import indexer_default_embedder
from app.config import settings


def test_default_backend_is_hashing(monkeypatch):
    monkeypatch.setattr(settings, "embed_backend", "hashing")
    embedder = indexer_default_embedder()
    assert embedder.version == "hashing-2026.10"


def test_bge_backend_is_built_once_per_process(monkeypatch):
    import app.admin.reindex as reindex_mod
    import app.embed.embedder as embedder_mod

    class FakeBge:
        version = "bge-m3"

        def embed(self, texts):
            return [[0.0] * 1024 for _ in texts]

    built: list[str] = []

    def fake_constructor(model_name="BAAI/bge-m3"):
        built.append(model_name)
        return FakeBge()

    monkeypatch.setattr(embedder_mod, "BgeM3Embedder", fake_constructor)
    monkeypatch.setattr(settings, "embed_backend", "bge-m3")
    monkeypatch.setattr(settings, "embed_model", "BAAI/bge-m3")
    reindex_mod._bge_m3_embedder.cache_clear()
    try:
        first = reindex_mod.indexer_default_embedder()
        second = reindex_mod.indexer_default_embedder()
        assert first is second
        assert first.version == "bge-m3"
        assert built == ["BAAI/bge-m3"]
    finally:
        reindex_mod._bge_m3_embedder.cache_clear()
