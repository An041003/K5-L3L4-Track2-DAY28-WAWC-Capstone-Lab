"""Tạo cấu hình phát triển riêng trong .work, giữ nguyên bí mật hiện có."""
import os
import secrets
from pathlib import Path

KEYS = ("PG_ADMIN_PASSWORD CDC_PASSWORD INGEST_DB_PASSWORD APP_DB_PASSWORD DATA_READER_PASSWORD "
        "AIRFLOW_DB_PASSWORD AIRFLOW_UI_PASSWORD AIRFLOW_WEB_SECRET MINIO_ROOT_PASSWORD "
        "QDRANT_API_KEY JWT_SECRET PIPELINE_TOKEN").split()


def main():
    directory = Path(".work")
    directory.mkdir(exist_ok=True)
    path = directory/"data.env"
    if path.exists():
        print(f"Using existing {path}")
        return
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for name in KEYS:
            f.write(f"{name}={secrets.token_hex(24)}\n")
        f.write("EMBED_API_KEY=sk-"+secrets.token_hex(24)+"\n")
    print(f"Created {path}")


if __name__ == "__main__":
    main()
