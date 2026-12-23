from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = (
        "postgresql+psycopg://linziwang@localhost:5432/zhongyi_test"
    )
    repo_dir: Path = Path(__file__).resolve().parents[2]
    embed_model: str = "BAAI/bge-m3"
    # D2 阈值与 embedding 模型的分数分布绑定，不能一个数走到底：
    # `hashing` 词袋的拒答 top1 最高约 0.28（E3 基线），0.30 是当时占位；
    # 真实 BGE-M3 的 E3 实测是「拒答 top1 max=0.528 / 语义类 top1 min=0.584」，
    # 取 0.55 作分界——下沿留 0.022、上沿留 0.034。换模型必须重测，不得沿用。
    refusal_threshold: float = 0.30
    refusal_threshold_bge_m3: float = 0.55
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    admin_token: str = ""          # 管理端共享口令；空或过短即 fail-closed
    admin_session_ttl: int = 1800  # 登录 cookie 有效期（秒）
    # E2 安全项（2026-12-22）：TLS 部署时 ADMIN_COOKIE_SECURE=1（本地明文 http 必须保持 False，
    # 否则浏览器不回传 cookie）；ADMIN_ALLOWED_ORIGINS 是管理端允许的浏览器 Origin（逗号分隔完整
    # origin，如 https://zhongyi.example.com）。留空时：写请求若带 Origin 头则要求与 Host 同源。
    admin_cookie_secure: bool = False
    admin_allowed_origins: str = ""
    # E2-②（2026-12-24）：问答原文保留期（天）。到期后清空 qa_log.query /
    # answer_log.query 与 reason，保留意图/拒答/命中/投票等统计字段。0 表示关闭清理。
    query_retention_days: int = 30
    # 索引与查询共用同一个 embedder：`hashing`（默认，确定性词袋，无语义）或
    # `bge-m3`（真实模型，需已安装 sentence-transformers）。两者切一必须重建索引，
    # 四元组里的 embedding_model_version 会随之变成 `bge-m3`，查询侧版本不符即 503。
    embed_backend: str = "hashing"
    llm_api_key: str = ""

    @property
    def distilled_dir(self) -> Path:
        return self.repo_dir / "distilled"


settings = Settings()
