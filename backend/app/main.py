from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.etl import scripts_loader  # noqa: F401  导入即完成 scripts/ 复用层装载


@asynccontextmanager
async def _lifespan(_app):
    """真实 BGE-M3 在进程启动时预热：模型约 2GB，冷加载是十几秒；
    放到首个请求里会把第一次问答拖成「看起来挂了」。默认 embedding 不触发。"""
    from app.config import settings

    if settings.embed_backend == "bge-m3":
        from app.admin.reindex import indexer_default_embedder

        indexer_default_embedder()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="中医经方 RAG · M1", lifespan=_lifespan)

    from app.api import acupoints as acupoints_api
    from app.api import admin as admin_api
    from app.api import cases as cases_api
    from app.api import chat as chat_api
    from app.api import evidence as evidence_api
    from app.api import formulas as formulas_api
    from app.api import herbs as herbs_api
    from app.api import raw_search as raw_search_api
    from app.api import search as search_api
    from app.api import tools as tools_api

    app.include_router(search_api.router)
    app.include_router(formulas_api.router)
    app.include_router(herbs_api.router)
    app.include_router(acupoints_api.router)
    app.include_router(cases_api.router)
    app.include_router(chat_api.router)
    app.include_router(evidence_api.router)
    app.include_router(tools_api.router)
    app.include_router(raw_search_api.router)     # FR-14 原文兜底检索（只进抽屉，不进生成）
    # §10 E2 落地：管理端在 app/api/admin/ 包（issue #10 按数据面分文件），public_router 管登录与探针，
    # router 整体受 require_admin 登录门保护（M5-A Task 2）。
    app.include_router(admin_api.public_router)
    app.include_router(admin_api.router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
