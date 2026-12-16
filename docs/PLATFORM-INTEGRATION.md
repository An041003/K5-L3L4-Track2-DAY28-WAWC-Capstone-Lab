# Tích hợp Platform, Data và Agent

Cấu hình tổng sử dụng mã nguồn Data của Lê Gia Hưng tại `data/`. Sinh Compose bằng `python infra/build_compose.py` sau khi sửa generator. Xem [hướng dẫn chạy](../PLATFORM_README.md), [API-SPEC.md](API-SPEC.md) và [thiết kế Data](DATA-ENGINEERING.md).

## Service và quyền

| Service | Cấu hình tổng |
|---|---|
| Pipeline | Build data/Dockerfile, pipeline:app trên 8000 |
| MCP Data | Chung image Data, python mcp_read.py data, tài khoản data_reader chỉ đọc |
| MCP Knowledge | Chung image Data, python mcp_read.py knowledge |
| CDC | PUT data/connector.json, Connect nhận CDC_PASSWORD qua EnvVarConfigProvider |
| Airflow | Platform migrate và tạo admin idempotent, scheduler tên airflow-scheduler |
| MinIO | Image Bitnami của Platform, volume mới tại /bitnami/minio/data |
| Embedding | vLLM CPU offline, chỉ LiteLLM cùng mạng models |
| Metrics | Pipeline và hai MCP nhận METRICS_TOKEN tại /metrics, token này không có quyền nghiệp vụ |

Platform tạo DB capstone, litellm, langfuse, agent và role cho ba DB sau. SQL Data tạo cdc, ingest, agent_app, data_reader, airflow cùng DB airflow, schema, seed, publication và grants. Init chỉ chạy trên volume mới. Volume cũ cần kiểm tra schema và migration riêng.

Seed được sinh nếu cả bốn file tại .work/data chưa có, DATA_SEED chọn seed khi sinh mới. Nếu thiếu một phần thì dừng để kiểm tra, tránh ghi đè seed hiện có. PostgreSQL và Pipeline mount /seed chỉ đọc.

| Service | Biến Data sử dụng |
|---|---|
| Pipeline | PGHOST, INGEST_DB_PASSWORD, KAFKA_BOOTSTRAP, S3_ENDPOINT, MINIO_ROOT_USER, MINIO_ROOT_PASSWORD, DOCUMENTS_FILE, PIPELINE_TOKEN |
| MCP Data | PGHOST, DATA_READER_PASSWORD, JWT_SECRET, PIPELINE_URL, PIPELINE_TOKEN |
| Pipeline và Knowledge | QDRANT_URL, QDRANT_API_KEY, LITELLM_URL, EMBED_API_KEY |
| Metrics | METRICS_TOKEN |

`make init-env` bổ sung secret còn thiếu, giữ nguyên giá trị hiện có. Pipeline nhận PIPELINE_LLM_KEY qua EMBED_API_KEY, Knowledge nhận KNOWLEDGE_LLM_KEY. Hai virtual key chỉ gọi alias embed. Chỉ gateway nhận master key và file provider. Grafana đọc metric Data `day28_mcp_calls_total{tool,role,outcome}`.

## Kiểm tra Data tích hợp

Dùng Python 3.12 và Docker Linux. Dừng stack đang giữ cổng 281xx trước khi chạy. `data-check` tạo project riêng day28-data-integration và volume riêng, kiểm Gold publication, auth metrics và 5 target UP.

```sh
make init-env
make test-platform
make data-check
make data-verify
```

Để kiểm CDC khi nguồn nhàn rỗi, đặt DAY28_DATA_CHECK=1 và dừng riêng airflow-scheduler của project test. Chạy `python tests/verify_data.py --env-file .env --integrated`. Script tạo, sửa và xóa khách thử, kiểm replay, contract, Gold và serving. Bật lại scheduler sau phép đo.

`python tests/verify_publish_recovery.py` tiêm lỗi sau transaction PostgreSQL, trước ghi manifest, đối chiếu version và publish lại. Phép đo cần scheduler dừng và DB lab riêng.

Máy Docker 7,36 GiB cần chia lượt. Sau CDC, dừng riêng Airflow, scheduler, Connect và Kafka của project test, rồi chạy `make data-embed`. Lệnh dùng gateway thử tests/platform/embed-gateway.yaml, vLLM thật và hai virtual key. Không cần API key provider.

- `python tests/verify_documents.py` kiểm thêm, xóa, replay JSON và chuyển alias Qdrant rồi phục hồi file gốc.
- `tests/verify_read_tools.py --env-file .env --seed-dir .work/data` kiểm bảy tool và phân quyền. Khi chạy trong container có thể đặt DAY28_MCP_INTERNAL=1 trên mạng agents-net của project test.
- `make data-stop` dừng project test, giữ volume.
- `make data-up` dùng project nhóm vin-day28 khi đã thống nhất chạy chung.
- compose.data.yaml phục vụ Data độc lập với project vin-day28-data-dev. Không ghép trực tiếp hai Compose bằng -f vì mount và entrypoint khác nhau. Volume cũ từ project vin-day28 được giữ nguyên, cần đối chiếu trước khi chuyển môi trường.

## Giới hạn đã kiểm tra

Publish PostgreSQL và manifest MinIO vẫn là hai lần ghi. Tiêm lỗi chứng minh serving có thể đi trước manifest một phiên bản. Chạy lại publish khôi phục đồng nhất. Thiết kế hiện tại chưa cung cấp snapshot nguyên tử xuyên hai hệ lưu trữ.

CDC từ chối topic nhiều partition trước khi đọc. Silver xếp thứ tự theo offset trong giả định một partition. Tăng partition đòi hỏi thay đổi cách xác định thứ tự sự kiện.

Qdrant chuyển alias sau khi ghi đủ snapshot rồi xóa collection cũ. Không giữ lịch sử rollback sau cleanup. Phục hồi phiên bản cũ cần chạy lại tài liệu nguồn tương ứng.

## Trạng thái trước khi ghép Agent (lịch sử ngày 15/12)

Tại thời điểm kiểm tra Data riêng, còn chờ services/litellm/config.yaml với alias llm và embed, MCP Actions, Research Agent và Agent API. Các thành phần này đã được ghép ở lượt 16/12 bên dưới. Gateway của data-embed chỉ phục vụ kiểm thử. Nghiệm thu còn cần 10/10 target, ít nhất 12 panel có lưu lượng, trace tool và ba lượt acceptance.


LiteLLM v1.111.0 yêu cầu quyền proxy admin cho metrics. Virtual key embed và key hạn chế model đều bị từ chối HTTP 401 khi scrape. Gateway thử dùng litellm_settings.require_auth_for_metrics_endpoint=false theo tài liệu LiteLLM, chỉ bỏ auth của đường metrics. API embedding vẫn cần virtual key. Agent cần áp dụng cấu hình tương ứng hoặc cung cấp endpoint metrics nội bộ riêng khi ghép gateway chính thức.


## Kết quả kiểm tra ngày 15/12/2026

[Evidence tích hợp](../evidence/data-platform-integration.json) ghi các lượt Data/Platform trước khi ghép Agent. Các lượt đó đạt ba test Data gốc, ba regression tích hợp và 14 test Platform. CDC đã kiểm replay, contract 422, sửa rồi publish, delete và bảy tool MCP. Qdrant đã kiểm thêm/xóa/replay 43 → 44 → 43 điểm.

Lượt embedding trước đó có 6/10 target UP và 7 panel có series. Đây là bằng chứng theo thời điểm 15/12, không đại diện cho nghiệm thu đầy đủ sau khi ghép Agent.

## Cấu hình chung sau khi ghép Agent ngày 16/12/2026

Gateway chính thức dùng LLM_MODEL, LLM_API_BASE và LLM_API_KEY trong .llm.env. Model và quản trị vẫn cần key. Endpoint metrics chỉ xuất telemetry trong mạng quan sát và cổng localhost, đã chọn require_auth_for_metrics_endpoint=false để Prometheus không cần giữ master key.

Langfuse web và worker bind HOSTNAME=0.0.0.0 trong container, cổng host vẫn chỉ localhost. Dashboard ghép metric Data và Actions.

Profile tùy chọn DAY28_LOW_MEMORY=1 ghép compose.low-memory.yaml, dùng TEI CPU 1.8 với cùng model MiniLM 384 chiều và alias embed. Lượt vLLM đầy đủ trước đó gặp Docker/WSL timeout và HTTP 502 trên VM 7,36 GiB. TEI được giới hạn 2 tokenization worker và batch token 2048, sau khi cấu hình mặc định 16 worker bị exit 137 trong giới hạn 1,5 GiB. Profile mới cho phép tối đa 2,5 GiB, không thay đổi các dịch vụ nghiệp vụ. Theo SERVICES.md, backend embedding OpenAI-compatible thay thế được phép nếu ghi rõ trong báo cáo. Mặc định Compose vẫn giữ vLLM.

Dùng COMPOSE_PROJECT_NAME để chạy thử trên volume riêng. Không ghép Compose dev của Data và Agent vào volume dùng cho Compose chung.
