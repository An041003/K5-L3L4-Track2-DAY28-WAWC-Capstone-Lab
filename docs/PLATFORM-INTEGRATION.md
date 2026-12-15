# Tích hợp Platform với Data và Agent

Xem [hướng dẫn chạy](../PLATFORM_README.md), [hợp đồng API](API-SPEC.md) và [10 case chấp nhận](../tests/ACCEPTANCE.md). Nhánh Platform giữ nguyên README, TEAM, rubric, pseudocode, đề kiểm thử và tài liệu gốc. Phân chia bên dưới theo gói tích hợp. Chưa có mã ứng dụng của hai nhánh còn lại tại thời điểm kiểm tra.

## Các dependency đang chờ

| Chủ sở hữu | Đường dẫn | Giao diện cần ghép |
|---|---|---|
| Data | `data/postgres/*.sql` | SQL theo thứ tự tên file trong DB `capstone`. Schema, seed xác định, publication, grant và định nghĩa doanh thu do Data quản lý. |
| Data | `data/cdc/register.sh` | Bash chạy trong image Connect. Nhận `CONNECT_URL`, `CDC_PASSWORD`. Đăng ký lại an toàn, thoát khác 0 nếu lỗi. |
| Data | `data/dags/**/*.py` | Hai DAG gọi `PIPELINE_URL` bằng `PIPELINE_TOKEN`. Cần chạy được lần đầu không cần bật thủ công. |
| Data | `data/pipeline/Dockerfile` | API 8000, đọc Kafka, ghi MinIO và serving, index Qdrant. `GET /publication` trả `gold_version` sau publish, kể cả giá trị 0. |
| Data | `services/mcp-data/Dockerfile` và `services/mcp-knowledge/Dockerfile` | `/mcp` streamable HTTP, kiểm JWT. Dùng pipeline và Postgres hoặc Qdrant kèm lọc vai trò. |
| Agent | `services/litellm/config.yaml` | Alias `llm` lấy model từ `LLM_MODEL` và key từ `.llm.env`. Alias `embed` dùng `http://vllm-embedding:8000/v1`, mode embedding, giá 0. Bật DB, virtual keys, MCP forwarding, Prometheus và Langfuse. |
| Agent | `services/mcp-actions/Dockerfile` | Kiểm vai trò, idempotency key và giới hạn giao dịch. |
| Agent | `services/research-agent/Dockerfile` | Agent card công khai, A2A JSON-RPC có bearer, trả artifact và trích dẫn. |
| Agent | `services/agent-api/Dockerfile` | API theo đặc tả, JWT, HITL, bộ nhớ Postgres, sandbox, A2A, Langfuse và metrics. |

Các API tự build lắng nghe `0.0.0.0:8000` trong container, có Python trên PATH cho healthcheck `/health`. Cho phép Prometheus truy cập `/metrics` qua mạng nội bộ. LiteLLM dùng `/metrics/`. Nếu yêu cầu xác thực scrape bổ sung, thống nhất với Platform trước khi ghép. Cổng host chỉ bind `127.0.0.1` theo [bảng cổng](SERVICES.md).

## Khởi động và quyền

1. `make up` kiểm tra file bắt buộc và cấu hình provider trước khi chạm volume nhóm. Tải model nếu thiếu, kiểm trọng số, chuẩn bị image sandbox, chạy core, tạo bucket `lake`, `artifacts`, `langfuse` và kiểm tra API Qdrant.
2. Postgres khởi tạo một lần với `wal_level=logical`, extension `vector` và các DB `capstone`, `airflow`, `litellm`, `langfuse`, `agent`. Ba DB ứng dụng trùng tên role tương ứng, DB `agent` thuộc `agent_state`. Các file SQL của Data chạy bằng postgres. Khi đổi schema trên volume cũ, cần migration riêng.
3. Data cấp `cdc` quyền SELECT trên nguồn ngoài quyền REPLICATION đã có. `ingest` ghi serving. `agent_app` đọc CRM, ERP và serving, chỉ INSERT vào `erp.credit_requests` cùng quyền sequence tối thiểu. Không tạo lại role hay cho phép UPDATE/DELETE. Pipeline dùng `DATABASE_URL` của ingest, MCP data/actions dùng agent_app và Agent API dùng agent_state.
4. MinIO dùng `http://minio:9000`, access ID `day28minio`, region `us-east-1`. Qdrant dùng `http://qdrant:6333` và header `api-key`. Chỉ LiteLLM cùng mạng `models` với vLLM. Các ứng dụng gọi alias qua `LITELLM_BASE_URL`. Mỗi ứng dụng có `LITELLM_API_KEY` riêng. Hạn mức tạo ban đầu là 1 USD cho Agent API, 0,5 USD cho Research và 0,5 USD mỗi key chỉ dùng embed của Pipeline và Knowledge.
5. Platform khởi tạo observability, gateway, virtual key, Airflow, Connect, sau đó chạy `register-cdc` một lần riêng khỏi nhóm `--wait`. Sau khi các service sẵn sàng, chờ tối đa 15 phút cho Gold và Qdrant `docs` có điểm. Kiểm tra log CDC và Airflow nếu quá hạn. Không tự xóa volume.
6. Agent API gọi `http://sandbox-runner:8000` với bearer `SANDBOX_TOKEN`. `POST /run` chỉ nhận trường `code` dài 1–8000 ký tự. `GET /probe` trả kernel và runtime. Chỉ chạy lab trên máy cá nhân tin cậy. Docker socket cho runner quyền lớn trên host. Container con dùng image cố định, UID 65534, mạng none, root FS chỉ đọc, bỏ capability, no-new-privileges, tmpfs noexec, 128 MiB, 0,5 CPU, 32 PID và timeout khoảng 10 giây. Mặc định `runc` trên Desktop. Chỉ chọn `runsc` khi đã cấu hình trên Linux.

## Metrics và trace

- Agent phát `day28_agent_chats_total{outcome}`, histogram `day28_agent_chat_seconds` và `day28_agent_tool_denied_total{tool,role}`. Các outcome thành công là `ok`, `success`, `done` hoặc `approval_required`. MCP phát `day28_mcp_tool_calls_total{tool}`, Research phát `day28_a2a_tasks_total{outcome}` và runner phát `day28_sandbox_runs_total{outcome}`.
- Data phát `day28_pipeline_steps_total{step,outcome}` với `bronze,ok` sau mỗi lượt đọc thành công kể cả không có thay đổi, cùng các gauge `day28_pipeline_gold_version`, `day28_pipeline_published_seconds` và `day28_pipeline_cdc_delay_seconds`. Alert đo heartbeat Bronze trong cửa sổ 15 phút, có thời gian chờ khi Prometheus mới chạy. Tuổi lần publish cuối chỉ dùng hiển thị.
- Khởi tạo series trước lần scrape đầu. Sau khi ghép cần đối chiếu [tên metric LiteLLM](https://docs.litellm.ai/docs/proxy/prometheus) với image thực tế và tạo lưu lượng để kiểm tra ít nhất 12 panel. Quy tắc availability chỉ cảnh báo từ 10 chat/giờ, p95 từ 5 chat/5 phút.
- Langfuse khởi tạo project `day28-project` từ env. Agent tạo trace `agent-chat` mỗi lượt với `sessionId=<sub>:<thread_id>`, span CHAT và từng TOOL. Dùng loại `TOOL` hoặc tên span chứa `tool`. LiteLLM gửi trace riêng. Không đưa mật khẩu, bearer, key hay system prompt vào log và trace.

## Kết quả độc lập ngày 15/12/2026

Máy Windows, Docker Engine 29.4.3, Compose 5.1.3, 16 CPU, Docker có 7,36 GiB RAM. Đã chia lượt để tránh chạy vLLM đồng thời với Airflow và Langfuse. [Snapshot 14 container](../evidence/platform-20261215T075614Z.json) ghi trạng thái khi thử thêm Airflow và scheduler trên DAG trống. [Đầu ra các lệnh độc lập](../evidence/platform-independent.txt) chứa thời điểm UTC, các dòng kết quả và exit code. Không dùng hai file này để kết luận CP1–CP7 đã đạt.

| Kiểm tra | Kết quả quan sát |
|---|---|
| Static và Compose | 14/14 test đạt. Cấu hình hợp lệ cho từng profile và toàn bộ 23 service, gồm 22 service dài hạn và một job. |
| Core | PostgreSQL logical WAL và vector, Kafka, Connect, MinIO và Qdrant hoạt động. Tạo lại ba bucket không lỗi. Qdrant từ chối truy cập ẩn danh. Chưa có connector CDC và dữ liệu nguồn. |
| Airflow | Migration và tạo admin chạy hai lượt. Webserver và scheduler healthy với DAG trống. |
| Sandbox | 17/17 probe đạt trên runc, có kiểm cấu hình container con, timeout và cleanup. Chưa thử gVisor. |
| Quan sát | `promtool` chấp nhận 7 rule. Prometheus có 3/10 UP gồm Prometheus, Qdrant, sandbox-runner. Grafana có 16 truy vấn hợp lệ, 3 có mẫu. Dừng runner làm `ScrapeDown` firing và bật lại thì hết. Langfuse web, worker, project và API trace hoạt động. |
| Embedding | vLLM CPU trả vector 384 chiều hữu hạn khác 0 cho đầu vào 11 và 252 token. RAM tại lần đo 3,376 GiB. Chưa đo qua LiteLLM. |
| Tích hợp nhóm | `make up` và `make test` dừng trước khi chạy nghiệp vụ vì thiếu các module ở bảng trên. `make verify` chưa đạt. Chưa có file `.llm.env`, giao dịch LLM, kiểm chứng spend, trace tool, hoặc kết quả 10 case. |

## Lỗi đã sửa và rủi ro còn lại

- Windows đọc file UTF-8 bằng cp1252 gây lỗi test. Đã chỉ định UTF-8 và buộc LF cho shell script. Đã sửa dependency profile để từng profile tự phân giải được.
- Docker Hub từ chối tag MinIO cũ, Quay trả 401. Dùng `bitnamilegacy/minio:2025.7.23-debian-12-r3` đã pull và thử với volume mới. Đây là image legacy cho lab. Không dùng volume chứa dữ liệu từ image khác nếu chưa kiểm tra migration.
- Langfuse web và worker từ chối loopback trong container dù cổng host web trả 200. Healthcheck hiện gọi tên service trong mạng Compose, worker dùng `/api/health`.
- MiniLM có cấu hình SentenceTransformer 128 token. Bảng vị trí BERT của [revision đã ghim](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42) có 512 vị trí. Chỉ cho phép cấu hình 512 sau kiểm tra kích thước bảng và SHA-256 trọng số. Engine cần 160 MiB shared memory, đã tăng `/dev/shm` riêng lên 512 MiB. Chưa đánh giá chất lượng truy hồi với tài liệu dài.
- Trước khi sửa, case policy có thể khớp nhầm số trong mã tài liệu, case research so với trần cố định. Runner hiện đối chiếu nội dung tài liệu, số kèm đơn vị và trần từng phân khúc. Case injection tìm tài liệu qua Qdrant, cho phép đặt `INJECTION_DOC_ID` khi cách diễn đạt khác. Cần kiểm lại parser với câu trả lời thật, đặc biệt số viết bằng chữ và cách gọi tên phân khúc.

Sau khi ghép, kiểm quyền ở cả API và MCP, chạy `make test` ba lượt, xem lỗi từng case và kiểm session, span tool, log secret. Chạy thử dừng và khôi phục pipeline để kiểm alert, xác minh 10/10 target, dashboard và trace LiteLLM. Nhóm còn cần hoàn thiện README, TEAM, bằng chứng CP, ảnh đã che bí mật và báo cáo theo [SUBMISSION.md](../SUBMISSION.md).
