FROM python:3.11-slim
WORKDIR /app

# git：run_reindex 用 `git -C /repo log -- distilled` 取语料 commit（NFR-6）
# safe.directory：容器内 root 读宿主机 uid 挂在 /repo 的 .git（只读）
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory /repo

COPY requirements.txt .
# BGE-M3 可选（1GB+ torch）：compose build 时传 INSTALL_BGE_M3=1
ARG INSTALL_BGE_M3=0
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_BGE_M3" = "1" ]; then \
         pip install --no-cache-dir "sentence-transformers>=3" "torch>=2.4"; \
       fi

COPY . .
ENV PYTHONUNBUFFERED=1
EXPOSE 8000

# 幂等建库/升级（不删数据）→ 起服务；REPO_DIR 由 compose 指向挂载的 /repo
# app.main 只导出 create_app() 工厂（没有模块级 app），必须用 --factory（同 scripts/start_e2e.sh）
CMD ["sh", "-c", "python scripts/init_db.py && exec uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000"]