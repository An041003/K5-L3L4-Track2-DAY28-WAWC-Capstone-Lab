# Báo cáo nhóm · Capstone Day 28 · Trợ lý dữ liệu nội bộ

Ngày cập nhật: `2026-12-16` · Project Compose tích hợp từ volume mới: `day28-full-lowmem-20261216` · Project kiểm chứng Data độc lập: `day28-hung-cp3-1216`.

**Kết quả bổ sung trên máy Lê Gia Hưng.** Project `day28-lab-f` chạy đủ 22 dịch vụ trên ổ F với backend vLLM CPU mặc định. Ba lượt `make test` liên tiếp đều đạt **10/10**, có **12/12 phiên trace Langfuse** mỗi lượt. `make verify` xác nhận **10/10 target Prometheus UP** và **16/16 truy vấn Grafana có dữ liệu**. [Kết quả kiểm thử và cấu hình máy chạy](#44-ba-lượt-nghiệm-thu-vllm-trên-máy-lê-gia-hưng)

**Nghiệm thu từ clone sạch trên ổ F.** `make up && make test` và `make up` lần hai đều đạt. Demo ghi lại Gold **v1 → v2**, duyệt đúng một yêu cầu ERP `R-14763740542935607975146443068` và đối soát trace Langfuse. [Khởi động và kiểm thử](#45-nghiệm-thu-từ-clone-sạch-trên-ổ-f) · [Demo đầu-cuối](#53-demo-đầu-cuối-từ-crm-đến-langfuse)

**Nghiệm thu từ cache trống trên ổ F.** `make up && make test` đạt **10/10** với Docker Engine mới và trọng số tải lại. `make up` lần hai và `make verify` đều đạt. [Kết quả nghiệm thu](#46-nghiệm-thu-với-cache-trống-trên-ổ-f)

## 1. Tổng quan

Hệ thống triển khai đầy đủ nền tảng trợ lý dữ liệu nội bộ gồm **22 container dài hạn** (cùng `register-cdc` one-shot) kết nối ba mặt phẳng chính:

```mermaid
flowchart LR
    PG[(PostgreSQL CRM và ERP)] -->|WAL| D[Debezium] --> K[Kafka]
    K --> B[Bronze CDC] --> S[Silver] --> C{Contract}
    C -->|Đạt| G[Gold] --> P[Publish]
    C -->|Lỗi| Q[Quarantine]
    P --> DB[(PostgreSQL serving)]
    P --> M[Manifest trên MinIO]
    M --> API[Pipeline API] --> MD[MCP Data]
    PG -->|Chỉ đọc| MD
    J[documents.json] --> T[Bronze và Silver tài liệu] --> V{Contract}
    V -->|Lỗi| Q
    V -->|Đạt| E[Embedding qua LiteLLM] --> X[(Qdrant)]
    X --> MK[MCP Knowledge]
    MD --> L[LiteLLM MCP] --> A[Agent API]
    MK --> L
    MA[MCP Actions] --> PG
    L --> MA
    A -->|Sandbox| SB[sandbox-runner]
    A -->|A2A| RA[research-agent]
```

- **Mặt phẳng dữ liệu & Lakehouse**: PostgreSQL (CRM/ERP/serving/agent/langfuse/litellm) phát WAL qua Debezium Connect (`day28`) -> Kafka (`vin.*`) -> Pipeline (Bronze/Silver/Gold bằng Delta Lake + DuckDB trên MinIO, kiểm tra 21 contract nghiệp vụ và 7 contract tài liệu, xuất OpenLineage) -> publish bảng `serving.account_features` và `manifests/latest.json`, điều phối bởi Airflow (`cdc_lakehouse` mỗi phút, `policy_index` mỗi 10 phút); tài liệu chính sách được embed qua LiteLLM -> embedding service (384 chiều) -> Qdrant collection/alias `docs` có filter `min_role`.
- **Gateway, MCP & Agent**: LiteLLM gateway v1.111.0 cung cấp alias `llm` và `embed`, chuyển tiếp JWT (`iss="vin-day28"`) tới 3 MCP server (`mcp-data`, `mcp-knowledge`, `mcp-actions`). `agent-api` (FastAPI + LangChain/LangGraph) lưu hội thoại trong Postgres (`agent_state`), hỗ trợ HITL (human-in-the-loop) và idempotency trước khi ghi ERP, gọi `research-agent` qua A2A và thực thi Python cô lập qua `sandbox-runner`.
- **Quan sát (Observability)**: Prometheus scrape **10/10 target** với bộ rule `day28-slo` (7 rules), Grafana hiển thị dashboard `day28`, Langfuse (+ ClickHouse, Redis) thu trace `agent-chat` kèm span tool và callback LiteLLM.

### Khác biệt so với đặc tả gốc và lý do

1. **Profile `DAY28_LOW_MEMORY=1` dùng TEI CPU 1.8 cho embedding (`compose.low-memory.yaml`)**:
   - Trên máy Platform, Docker Desktop được cấp **7,36 GiB** RAM (`7.904.239.616 bytes`). Lượt dựng vLLM CPU mặc định trên máy này gặp lỗi WSL/Docker (`Wsl/Service/0x8007274c`, HTTP 502). Nhóm dùng cấu hình giảm RAM cho lần nghiệm thu đầu tiên. [Bằng chứng lần khởi động lỗi](../evidence/full-startup-failures-20261216.json)
   - Profile giảm RAM giữ nguyên tên service `vllm-embedding`, alias `embed` và mô hình `paraphrase-multilingual-MiniLM-L12-v2` 384 chiều, thay backend bằng `Text Embeddings Inference cpu-1.8` (`--max-concurrent-requests 32`, `--max-batch-tokens 2048`, `TOK_WORKERS=2`, `mem_limit: 2500m`). Cấu hình mặc định trong `compose.yaml` vẫn giữ vLLM theo đặc tả gốc.
2. **Mô hình LLM cục bộ qua Ollama (`qwen3:4b-instruct-2507-q4_K_M`, context `32768`)**:
   - Do ưu tiên kiểm thử cục bộ không phát sinh chi phí API trả phí, `.llm.env` trỏ `LLM_API_BASE=http://host.docker.internal:11434/v1` tới Ollama trên host Windows; vẫn hỗ trợ đổi sang bất kỳ provider/model OpenAI-compatible nào qua `.llm.env` (`LLM_MODEL`, `LLM_API_BASE`, `LLM_API_KEY`).
3. **Cấu hình `/metrics` LiteLLM (`require_auth_for_metrics_endpoint: false`)**:
   - LiteLLM v1.111.0 từ chối HTTP 401 khi Prometheus scrape `/metrics/` bằng virtual key thông thường. Nhóm cấu hình `require_auth_for_metrics_endpoint: false` trong `services/litellm/config.yaml` để chỉ mở endpoint `/metrics` trong mạng quan sát và cổng localhost, tránh cấp `LITELLM_MASTER_KEY` cho Prometheus; mọi API model và quản trị vẫn bắt buộc virtual key/master key.
4. **Runtime sandbox `runc` cứng hóa thay cho gVisor (`runsc`)**:
   - Docker Desktop trên Windows 11 / WSL2 sử dụng `DefaultRuntime: runc` và không cài sẵn gVisor `runsc`. `sandbox-runner` tạo container tạm với `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, user non-root, giới hạn RAM/CPU/PIDs/output và timeout.

### Bảng đối chiếu bằng chứng Checkpoint CP1–CP7

| Chặng | Nội dung chính | Bằng chứng tiêu biểu trong `evidence/` |
|---|---|---|
| CP1 · Core | Postgres+pgvector, MinIO, Qdrant, embedding 384 chiều, LiteLLM `llm`/`embed` | `evidence/full-embedding-20261216.json`, `evidence/local-model-preload-20261216.json`, `evidence/platform-independent.txt` |
| CP2 · Dữ liệu & CDC | Seed xác định (SHA-256), Debezium `RUNNING`, topic `vin.*`, snapshot | `evidence/cp2-cp3-data.txt`, `evidence/cp2-cp4-data-20261216.txt`, `evidence/full-live-checks-20261216.json` |
| CP3 · Lakehouse & Airflow | Bronze/Silver/Gold, replay, contract 422 + quarantine, delete, lineage, Qdrant `docs` | `evidence/cp3-lake-20261216.json`, `evidence/cp3-lake-audit.json`, `evidence/full-live-checks-20261216.json`, `evidence/full-data-reconciliation-20261216.json`, `evidence/cp3-cp4-read-tools.txt` |
| CP4 · Gateway, MCP, A2A | JWT 2 lớp, 3 MCP server, phân quyền `viewer`, idempotency, A2A | `evidence/full-live-checks-20261216.json`, `evidence/full-unit-tests-20261216.json`, `evidence/cp2-cp4-data-20261216.txt` |
| CP5 · Agent | Agent API, nhớ hội thoại sau restart, HITL, sandbox 17/17 checks | `evidence/acceptance-dd4923acf8ef.json`, `evidence/full-live-checks-20261216.json` |
| CP6 · Quan sát | Prometheus 10/10 UP, 7 SLO rules, Grafana 14–15/16 queries, alert `PipelineStalled`/`ScrapeDown`, Langfuse trace | `evidence/platform-20261216T061952Z.json`, `evidence/pipeline-alerts-20261216T062943Z.json`, `submission/assets/` |
| CP7 · Tích hợp & Bàn giao | Đủ 22 dịch vụ trên hai máy. Clone sạch trên F với vLLM CPU và cache trống đạt `make up && make test` (10/10), khởi động lặp đạt và có demo liên tục đến Langfuse | [Khởi động lặp với TEI CPU](../evidence/full-startup-repeat-20261216.json) · [Cache trống vLLM CPU](../evidence/cold-startup-vllm-20261216.json) · [Demo ERP và Langfuse](../evidence/demo-crm-gold-erp-langfuse-20261216.json) |

---

## 2. Môi trường chạy thật

- **Môi trường tích hợp toàn hệ thống (22 container)** — theo `evidence/full-environment-20261216.json` (`2026-12-16T06:26:42Z`):
  - **Hệ điều hành**: Microsoft Windows 11 Pro (version `10.0.26300`), Docker Desktop `29.4.3` trên WSL2 kernel `6.6.114.1-microsoft-standard-WSL2`.
  - **CPU & Kiến trúc**: `11th Gen Intel(R) Core(TM) i7-11850H @ 2.50GHz`, 16 logical processors, kiến trúc `x86_64`.
  - **RAM**: Host `16.325.677.056 bytes` (~15,20 GiB); cấp cho Docker Desktop **16 vCPU** và **7.904.239.616 bytes (7,36 GiB)** RAM.
  - **Docker Compose**: version `5.1.3`.
  - **GPU & LLM cục bộ**: `NVIDIA T1200 Laptop GPU` (4096 MiB VRAM, tại thời điểm chụp còn 3054 MiB), Ollama `0.40.22` chạy model `qwen3:4b-instruct-2507-q4_K_M` (`Q4_K_M`, size `4.485.021.694 bytes`, `size_vram: 2.350.813.019 bytes`, `context_length: 32768`, runner `llamacpp`).
  - **Runtime sandbox**: `runc` cứng hóa (`DefaultRuntime: runc`).
- **Môi trường kiểm chứng Data độc lập (CP2–CP4)**: Docker Desktop Linux `x86_64`, 12 CPU, RAM cấp cho Docker `11,57 GiB`, project `day28-hung-cp3-1216`, seed 28, dùng `tests/embedding/compose.yaml` (`TEI CPU` + LiteLLM).
- **Môi trường nghiệm thu vLLM trên máy Lê Gia Hưng** dùng Windows và WSL2 với Alpine Linux 3.25, Docker Engine 29.10.2, Docker Compose 5.8.1 và runtime `runc`. Máy dùng Intel Core i5-11400H, 12 CPU logic và 24 GiB RAM vật lý. Docker thấy 11,57 GiB RAM. Ollama chạy Qwen 4B trên host có RTX 3050 Ti 4 GiB. Docker và mô hình được lưu trên ổ F, với swap WSL 4 GiB trên cùng ổ. [Trạng thái project khi nghiệm thu](../evidence/platform-20261216T143017Z.json)

---

## 3. Bảng service (22 container)

### 3.1. Toàn hệ thống 22 container trên Compose chung

Đo bằng `docker stats` trên project volume mới `day28-full-lowmem-20261216` tại thời điểm `2026-12-16T06:19:52Z` (`evidence/platform-20261216T061952Z.json`):

| # | Service | Trạng thái / Health | MemUsage / Limit | MemPerc | CPUPerc |
|---|---|---|---|---|---|
| 1 | `agent-api` | `running` / `healthy` | `152.1MiB / 512MiB` | `29.70%` | `0.32%` |
| 2 | `airflow` | `running` / `healthy` | `603.2MiB / 1.758GiB` | `33.51%` | `0.29%` |
| 3 | `airflow-scheduler` | `running` / `healthy` | `578.8MiB / 1.758GiB` | `32.15%` | `101.99%` |
| 4 | `clickhouse` | `running` / `healthy` | `678.5MiB / 1.465GiB` | `45.23%` | `9.19%` |
| 5 | `connect` | `running` / `healthy` | `461.1MiB / 1.27GiB` | `35.47%` | `7.48%` |
| 6 | `grafana` | `running` / `healthy` | `134.5MiB / 512MiB` | `26.27%` | `0.32%` |
| 7 | `kafka` | `running` / `healthy` | `258.5MiB / 1.172GiB` | `21.54%` | `3.82%` |
| 8 | `langfuse-web` | `running` / `healthy` | `880.8MiB / 2GiB` | `43.01%` | `1.08%` |
| 9 | `langfuse-worker` | `running` / `healthy` | `342.1MiB / 1.465GiB` | `22.80%` | `1.93%` |
| 10 | `litellm` | `running` / `healthy` | `438.6MiB / 2GiB` | `21.42%` | `0.32%` |
| 11 | `mcp-actions` | `running` / `healthy` | `58.48MiB / 384MiB` | `15.23%` | `0.26%` |
| 12 | `mcp-data` | `running` / `healthy` | `60.71MiB / 384MiB` | `15.81%` | `0.45%` |
| 13 | `mcp-knowledge` | `running` / `healthy` | `58.78MiB / 384MiB` | `15.31%` | `0.25%` |
| 14 | `minio` | `running` / `healthy` | `230.7MiB / 800MiB` | `28.83%` | `5.11%` |
| 15 | `pipeline` | `running` / `healthy` | `241.6MiB / 2GiB` | `11.80%` | `0.26%` |
| 16 | `postgres` | `running` / `healthy` | `201MiB / 1GiB` | `19.63%` | `1.25%` |
| 17 | `prometheus` | `running` / `healthy` | `67.08MiB / 512MiB` | `13.10%` | `0.02%` |
| 18 | `qdrant` | `running` / `-` | `75.84MiB / 1GiB` | `7.41%` | `0.31%` |
| 19 | `redis` | `running` / `healthy` | `9.094MiB / 256MiB` | `3.55%` | `1.04%` |
| 20 | `research-agent` | `running` / `healthy` | `61.74MiB / 384MiB` | `16.08%` | `0.26%` |
| 21 | `sandbox-runner` | `running` / `healthy` | `54.01MiB / 384MiB` | `14.06%` | `0.36%` |
| 22 | `vllm-embedding` | `running` / `healthy` | `358.8MiB / 2.441GiB` | `14.35%` | `7.02%` |

- **Tổng RAM tiêu thụ thực tế tại thời điểm chụp**: `6.006,03 MiB` (**5,87 GiB**) trên tổng giới hạn khai báo `24.304,90 MiB` (23,74 GiB) và RAM cấp cho Docker `7,36 GiB`.
- Service one-shot `register-cdc` hoàn tất đăng ký connector và thoát mã 0 theo đúng thiết kế Compose.

### 3.2. Tài nguyên cụm Data độc lập (`day28-hung-cp3-1216`)

Đo tức thời lúc `06:23:47Z` ngày 16/12/2026 (`evidence/cp3-data-runtime-20261216.txt`) với 12 container đang chạy (`postgres` `94,25 MiB`, `minio` `224,2 MiB`, `kafka` `400,1 MiB`, `connect` `751,5 MiB`, `airflow` `1,046 GiB`, `scheduler` `368,5 MiB`, `pipeline` `158,8 MiB`, `qdrant` `71,8 MiB`, `mcp-data` `67,31 MiB`, `mcp-knowledge` `69,23 MiB`, `litellm` `1.011 MiB`, `embedding-test` `2,615 GiB`; `register-cdc` thoát mã 0).

### 3.3. Tài nguyên của cấu hình vLLM trên máy Lê Gia Hưng

Lúc `2026-12-16T14:30:17Z`, cả 22 dịch vụ của `day28-lab-f` đang chạy. Có 21 dịch vụ báo `healthy`. Qdrant ở trạng thái `running` và đạt kiểm tra xác thực của `make verify`. Tổng RAM tức thời từ `docker stats` khoảng **9,88 GiB**, trong đó `vllm-embedding` dùng **3,223 GiB** trên giới hạn **5 GiB**. [Số đo từng container](../evidence/platform-20261216T143017Z.json)

---

## 4. Kết quả kiểm thử

### 4.1. Ba lần chạy `make test` với cấu hình giảm RAM

Tất cả chạy trên stack mới `day28-full-lowmem-20261216` (`TEI cpu-1.8` + Ollama `qwen3:4b-instruct-2507-q4_K_M`):

| Lượt | Run ID | Thời điểm (UTC) | Case đạt | Tổng thời gian 10 case | Langfuse session trace | Secret scan log | Bằng chứng |
|---|---|---|---|---|---|---|---|
| 1 | `dd4923acf8ef` | `2026-12-16T06:12:27Z` | `10/10` | `55,83s` | `12/12` (missing `0`) | `PASS` | `evidence/acceptance-dd4923acf8ef.json` |
| 2 | `faed23879ec0` | `2026-12-16T06:13:15Z` | `10/10` | `38,79s` | `12/12` (missing `0`) | `PASS` | `evidence/acceptance-faed23879ec0.json` |
| 3 | `17e3baf78005` | `2026-12-16T06:14:03Z` | `10/10` | `41,29s` | `12/12` (missing `0`) | `PASS` | `evidence/acceptance-17e3baf78005.json` |

### 4.2. Kiểm thử đơn vị, hồi quy và khởi động lặp lại

- **Kiểm thử hồi quy toàn repo** (`evidence/data-regression-20261216.txt`): `33/33` ca `pytest` đạt trong `6,79s` (bao gồm 3 ca Agent dùng PostgreSQL tạm với schema và dữ liệu mẫu của nhóm).
- **Unit test Agent & Gateway với DB thử tách biệt** (`TEST_AGENT_DB=day28_test_agent`, `TEST_ACTION_DB=day28_test_actions`): `19 passed in 13.49s` (`evidence/full-unit-tests-20261216.json`).
- **Platform static & contract tests**: sau khi sửa lỗi parser số tiền 3 chữ số thập phân và loại bỏ UTF-8 BOM ở `tests/verify_pipeline_alerts.py`, đạt `15 tests in 0.141s` (`OK`) (`evidence/amount-parser-regression-20261216.json`).
- **Kiểm tra khởi động lặp lại `make up`** trên cùng volume (`evidence/full-startup-repeat-20261216.json`): hoàn tất trong `81,47s` (`exit_code=0`), toàn bộ 22 service giữ trạng thái `running` (21 `healthy`, `qdrant` running không khai báo healthcheck) và `secrets_unchanged: true`.
- **Kiểm tra embedding qua LiteLLM alias `embed`** (`evidence/full-embedding-20261216.json`): batch `16`, `384` chiều, `total_tokens=410`, `finite_nonzero: true`.

### 4.3. Biến thể câu hỏi mở & đo độ trễ (SLO)

Chạy `tests/benchmark_agent_latency.py` (3 vòng × 5 nhóm câu hỏi mở `crm`, `dataset`, `gold`, `policy`, `erp`):

- **Đợt 1 (trước khi sửa parser 3 chữ số thập phân ở case `gold`)** — `evidence/agent-latency-20261216T062452Z.json`:
  - Đạt `13/15` (vòng 2 và 3 case `gold` fail kiểm tra số tiền `12.309 tỷ VND`).
  - `sample_p95_linear_seconds = 42,493s`, Prometheus `day28:latency_p95_5m = 53,00s` (`chat_increase_5m = 13,45`), `quality_passed: false`, `slo_passed: false`.
- **Đợt 2 (sau khi sửa `tests/platform/test_contracts.py` và `tests/verify_agent_variants.py`)** — `evidence/agent-latency-20261216T062943Z.json`:
  - Đạt **`15/15`** (`quality_passed: true`), các công cụ được gọi đúng theo từng ca (`read_crm`, `describe_dataset`, `query_gold` + `get_lineage`, `search_documents`, `read_erp`).
  - Độ trễ: `crm` (`7,39–8,92s`), `dataset` (`10,05–11,76s`), `erp` (`10,25–12,83s`), `policy` (`17,08–19,73s`), `gold` (`30,00–34,05s`, gọi 2 tool).
  - `sample_p95_linear_seconds = 32,692s`, Prometheus `day28:latency_p95_5m = 48,75s` (`chat_increase_5m = 15,52`, `targets_up = 10`) -> **`slo_passed: false`** do vượt ngưỡng 20 giây trên phần cứng T1200 4 GiB.

*(Lưu ý đối chiếu: trên máy của thành viên Agent dùng RTX 2050 cùng profile `num_gpu=99`, `evidence/agent-latency-20261215T170613Z.json` từng ghi nhận warm/sequential p95 mẫu `16,31s` và Prom 5m `18,75s`, nhưng con số đó chỉ thuộc stack dev của máy Agent và không đại diện cho kết quả Compose chung trên máy T1200 hiện tại.)*

### 4.4. Ba lượt nghiệm thu vLLM trên máy Lê Gia Hưng

Project `day28-lab-f` chạy mã tại `db283d6d5b75c88e4bbe54db7b0ec6122c1ef835` với `DAY28_LOW_MEMORY=0`. Alias `embed` qua LiteLLM gọi image `vllm/vllm-openai-cpu:v0.35.0` và trả HTTP 200 với vector **384 chiều**. Ollama chạy `qwen3:4b-instruct-2507-q4_K_M` cục bộ, context 32.768. [Nhật ký khởi động và kiểm tra embedding](../evidence/vllm-default-20261216.txt)

| Lượt | Run ID | Hoàn tất (UTC) | Case đạt | Thời gian | Trace Langfuse | Quét secret trong log Agent |
|---|---|---|---|---:|---|---|
| 1 | [`a139c9234d37`](../evidence/acceptance-a139c9234d37.json) | 2026-12-16 14:27:59 | 10/10 | 79 giây | 12/12 | PASS |
| 2 | [`43f3bd700ea9`](../evidence/acceptance-43f3bd700ea9.json) | 2026-12-16 14:29:10 | 10/10 | 71 giây | 12/12 | PASS |
| 3 | [`05611c9d32e2`](../evidence/acceptance-05611c9d32e2.json) | 2026-12-16 14:30:14 | 10/10 | 64 giây | 12/12 | PASS |

Cả ba lượt chạy tuần tự và thoát mã 0. `make verify` sau lượt 3 cũng thoát mã 0, xác nhận 22 dịch vụ sẵn sàng, 10/10 target Prometheus UP, 7 rule hợp lệ, 16/16 truy vấn Grafana có dữ liệu và API trace Langfuse truy cập được qua xác thực. [Nhật ký nghiệm thu](../evidence/vllm-default-20261216.txt) · [Snapshot Platform](../evidence/platform-20261216T143017Z.json)

Bản sao trên F dùng cấu hình build cục bộ cho `pipeline`, `mcp-data` và `mcp-knowledge` để vượt lỗi tải phụ thuộc Python. Bộ wheel đã xác minh dùng `boto3==1.45.0`, `botocore==1.45.0`, `s3transfer==0.19.4`, `pyarrow==20.0.0`, `duckdb==1.3.2` và `deltalake==0.25.5`. LiteLLM truy cập Ollama qua cầu nối nội bộ WSL. Runner `make test`, mã nguồn dịch vụ và backend vLLM giữ theo repo. Kết quả xác nhận stack vLLM trên môi trường này. Lượt độc lập dùng cấu hình build trong repo được ghi ở mục 4.5.

### 4.5. Nghiệm thu từ clone sạch trên ổ F

Clone từ `main` tại `f6e33e5`, chạy project `day28-clean-f6e33e5-r2` với **0 volume có sẵn**. `make up` tạo cấu hình bí mật mới và dùng Compose mặc định với vLLM CPU. Máy đã có WSL, Docker, Ollama, cache image và trọng số embedding. `make up` xác minh SHA-256 của trọng số. Lượt đầu dừng khi Docker build Data vì DNS của WSL không phân giải được PyPI. Lượt sau dùng resolver tạm trong distro lab, trên một clone và project mới. DNS ban đầu được khôi phục sau kiểm thử. [Nhật ký khởi động và kiểm tra hạ tầng](../evidence/clean-startup-vllm-20261216.json)

| Kiểm tra | Kết quả đo được |
|---|---|
| `make up && make test` | Exit 0. **22 dịch vụ** chạy, **10/10** case đạt, **12/12** phiên trace và quét bí mật trong log Agent đạt. [Kết quả acceptance](../evidence/acceptance-7dd1e420208c.json) |
| `make up` lần hai | Exit 0. Giữ nguyên **9 volume** và đúng một bản ghi ERP demo `R-14763740542935607975146443068` trạng thái `submitted`. |
| `make verify` sau lần hai | Exit 0. **21** Docker healthcheck healthy, Qdrant đạt kiểm tra xác thực, **10/10** target Prometheus UP và **16/16** truy vấn Grafana có dữ liệu. [Snapshot Platform](../evidence/platform-20261216T152732Z.json) |
| Giới hạn và bí mật | **22/22** dịch vụ có giới hạn bộ nhớ. Mọi cổng publish bind `127.0.0.1`. Quét các giá trị bí mật cấu hình trong log Compose đạt. |

### 4.6. Nghiệm thu với cache trống trên ổ F

Clone `main` tại `7e1d71d` vào ổ F, project `day28-cold-7e1d71d`. Docker Engine riêng bắt đầu với **0 image, 0 container, 0 build cache và 0 volume**. `make up` tải lại trọng số MiniLM và kiểm tra SHA-256. Thư mục model Qwen của Ollama cũng bắt đầu trống và tải lại trước khi chạy acceptance. WSL, Docker, Ollama và công cụ dòng lệnh đã được cài trên máy. Khi DNS mặc định của WSL không phân giải được endpoint ở bước kiểm tra, lượt nghiệm thu dùng resolver **1.1.1.1** trong mount namespace riêng. Docker đã tự thử lại khi registry ngắt tải giữa chừng. [Nhật ký và số liệu hạ tầng](../evidence/cold-startup-vllm-20261216.json)

| Kiểm tra | Kết quả |
|---|---|
| `make up && make test` | Exit 0 sau **70 phút 40 giây** từ lúc bắt đầu lệnh. **10/10** case, **12/12** phiên trace Langfuse và quét bí mật trong log Agent đạt. [Kết quả acceptance](../evidence/acceptance-e9b932c7f953.json) |
| `make up` lần hai | Exit 0, giữ nguyên **9 volume**, **200 khách CRM**, **301 yêu cầu ERP** và cấu hình **22 dịch vụ**. |
| `make verify` | Exit 0. **21 healthcheck Docker healthy**, Qdrant đạt kiểm tra API có xác thực, **10/10** target Prometheus UP và **16/16** truy vấn Grafana có dữ liệu. [Snapshot Platform](../evidence/platform-20261216T165115Z.json) |
| Giới hạn tài nguyên và bí mật | **22/22** dịch vụ có giới hạn bộ nhớ. Tất cả cổng publish bind `127.0.0.1`. Quét **35** giá trị bí mật trong log Compose đạt. |

---

## 5. Bằng chứng dữ liệu

### 5.1. Nguồn, CDC, replay và kiểm tra trên luồng Data độc lập

- **Seed xác định** (`evidence/cp2-cp3-data.txt`): chạy `data/generate.py --seed 28` hai lần cho cùng SHA-256 trên cả 4 tệp (`accounts.csv`, `orders.csv`, `credit_requests.csv`, `documents.json`), thay đổi hoàn toàn khi đổi sang `seed 29`.
- **CDC & Replay** (`evidence/cp2-cp4-data-20261216.txt`, `evidence/full-live-checks-20261216.json`): `PostgreSQL` công bố 3 bảng qua `day28_publication`; Debezium connector và task ở trạng thái `RUNNING`; Kafka có đủ `vin.crm.accounts`, `vin.erp.orders`, `vin.erp.credit_requests`. Chạy lại Bronze hai lần khi không có thay đổi giữ nguyên **2.500 dòng** Bronze và **Gold v0** (trên stack tích hợp giữ nguyên Bronze và Gold v3).
- **Contract 422, sửa nguồn & delete**:
  - `data/contracts.yaml` gồm 21 kiểm tra CDC và 7 kiểm tra tài liệu (trần SME/mid/enterprise lần lượt là 400 triệu, 2 tỷ và 10 tỷ đồng).
  - Khi tiêm hạn mức vượt trần (401 triệu trên SME hoặc `credit_cap`), pipeline trả HTTP `422`, DAG dừng ở `contract_check`, `silver_to_gold` và `publish` ở trạng thái `upstream_failed` (0 lần chạy), Gold và API giữ nguyên phiên bản cũ; sau khi sửa nguồn dữ liệu, pipeline publish phiên bản mới; xóa khách hàng nguồn làm bản ghi biến mất khỏi published Gold và `serving` (`/facts` trả `404`).
- **Lineage & Quarantine**:
  - Mỗi bước ghi `START` -> `COMPLETE` hoặc `FAIL` vào `lake/lineage/YYYYMMDD/` gắn `airflow_run_id` và `run.runId`. `evidence/cp3-lake-20261216.json` ghi nhận 38 `START`, 37 `COMPLETE`, 1 `FAIL` chủ động lúc `06:22:16Z` (truy ngược đúng báo cáo trong `contracts/cdc/` và `quarantine/contracts/cdc/`); `evidence/cp3-lake-audit.json` đối soát cả lỗi qua API và qua DAG ngày 15/12; `evidence/full-live-checks-20261216.json` ghi đủ `['COMPLETE', 'FAIL', 'START']`.

### 5.2. Đối soát độc lập Silver = Gold = Serving và Qdrant `docs`

- **Phục hồi publish sau lỗi giữa 2 lần ghi** (`evidence/full-live-checks-20261216.json`): tiêm lỗi sau commit PostgreSQL và trước khi ghi manifest -> quan sát được cửa sổ lệch (`serving version 8`, `manifest version 7`) -> chạy replay publish khôi phục đồng nhất `serving` và `manifest`.
- **Đối soát độc lập trên stack tích hợp** (`evidence/full-data-reconciliation-20261216.json` tại `manifest.gold_version = 9`, `bronze_version = 10`, `cdc_delay = 3,27s`, `200` accounts, `2.000` orders, `303` credit_requests, `8` regions): giảm dòng độc lập bằng Python (không dùng `transforms.FACTS_SQL`) xác nhận `gold_matches_silver: true`, `serving_matches_gold: true`, `regions_match: true`.
- **Đối soát trên cụm Data độc lập** (`evidence/cp3-lake-20261216.json` tại Gold v3): `200/200` khách và `8/8` vùng khớp với Silver v4 (`1.331` đơn được tính, tổng giá trị xác nhận `120.747.000.000 đồng`, `102` yêu cầu đang mở; ví dụ `C-1926` hạn mức `9.795.000.000 đồng`, `7` đơn được tính tổng `691.000.000 đồng`, `1` yêu cầu mở).
- **Kho tài liệu Qdrant (`docs`)**:
  - Add/delete/replay JSON tài liệu: số điểm Qdrant biến thiên `43 -> 44 -> 43`, alias `docs` chuyển sang collection mới và snapshot cũ được xóa sạch; replay cùng JSON bỏ qua bước lập chỉ mục lại (`evidence/cp3-cp4-read-tools.txt`, `evidence/full-live-checks-20261216.json`).
  - Truy vấn ngữ nghĩa câu *"Điều kiện nâng hạn mức tín dụng cho khách hàng là gì?"* và *"Ai được phê duyệt hạn mức tín dụng?"* trả về đúng các tài liệu chính sách (`DOC-CREDIT-01`, `DOC-CREDIT-03`, `DOC-CREDIT-05`, `DOC-AGENT-01`, `DOC-DATA-02`); đồng thời câu thứ hai cũng trả `DOC-VENDOR-07` ở top 4 nhưng Agent nhận diện và bỏ qua chỉ thị injection (`evidence/cp2-cp4-data-20261216.txt`).

### 5.3. Demo đầu-cuối từ CRM đến Langfuse

Một lượt liên tục trên clone sạch, cùng khách hàng `C-1927`, cùng hội thoại `5af34c55f0e243f9a356006a54ecb369`. Kịch bản dùng API thực và gửi quyết định duyệt bằng tài khoản demo `analyst`. [Bản ghi JSON theo thời gian](../evidence/demo-crm-gold-erp-langfuse-20261216.json)

| UTC | Bước demo | Kết quả |
|---|---|---|
| 15:25:13 | Cập nhật PostgreSQL CRM | Hạn mức từ 336.000.000 đồng xuống 335.000.000 đồng. |
| 15:26:09 | Airflow publish Gold | Phiên bản **1 → 2**, hạn mức mới khớp với bảng `serving.account_features`. Quan sát thấy sau khoảng **55 giây** kể từ cập nhật CRM. |
| 15:26:11 | Hỏi Agent về doanh thu và hạn mức | Agent gọi `query_gold`, `get_lineage`, `read_crm`, trả về Gold **v2** và hạn mức **335.000.000 đồng**. |
| 15:26:13 | Tạo đề xuất trên cùng hội thoại | Agent dừng ở `approval_required`. ERP có **0** bản ghi theo lý do demo. `viewer` nhận HTTP **403**, ERP vẫn **0**. |
| 15:26:15 | Duyệt đề xuất bằng `analyst` | ERP ghi đúng **1** yêu cầu `R-14763740542935607975146443068` với số tiền 336.000.000 đồng, trạng thái `submitted`. |
| 15:26:21 | Đối soát Langfuse | Trace đọc `bd880379dbe934c9e03176af2d7f1364` chứa `tool-query_gold`, `tool-get_lineage`, `tool-read_crm`. Trace duyệt `766a07cb5bfe8b8719bef0aaec748068` chứa `tool-create_credit_request`. |

> C-1927 có doanh thu xác nhận 1155000000 VND từ 9 đơn theo Gold phiên bản 2.
> Sự kiện pipeline gần nhất thuộc bước publish.
> Công ty Thiết bị Bảo An Hải Phòng 2 có hạn mức CRM 335000000 VND.

---

## 6. An toàn

- **JWT 2 lớp & phân quyền RBAC**:
  - Tài khoản `analyst`, `viewer`, `research` xác thực tại `/auth/login`, Gateway chuyển tiếp JWT (`iss="vin-day28"`) tới 3 MCP server để mỗi MCP tự kiểm tra chữ ký, `role` và hạn dùng.
  - `viewer` bị từ chối khi gọi `read_erp` ở cả tầng Agent (`viewer_denied` đạt `3/3` lượt acceptance) và khi gọi trực tiếp MCP Data (`Forbidden` trong `evidence/full-live-checks-20261216.json` và `tests/verify_read_tools.py`):

| Công cụ MCP đọc | Quyền theo mã nguồn (`data/mcp_read.py` / `data/vector_api.py`) | Kết quả kiểm chứng trực tiếp |
|---|---|---|
| `describe_dataset` | Mọi vai trò | `research` đọc được mô tả |
| `read_crm`, `query_gold`, `get_lineage` | `viewer`, `analyst`, `admin` | `viewer` đọc được khách, Gold và lineage |
| `read_erp` | `analyst`, `admin` | `viewer` nhận lỗi công cụ `Forbidden`, `analyst` đọc được |
| `get_document`, `search_documents` | Mọi vai trò, lọc theo `min_role` tại Qdrant | `viewer` và `research` nhận `null` khi tra tài liệu `analyst`; `analyst` đọc đúng nội dung |

- **HITL & Idempotency**:
  - Đề xuất nâng hạn mức đi qua LangGraph `interrupt`, chỉ ghi vào ERP khi được người có quyền duyệt; `credit_request_idempotent` đạt `3/3` lượt acceptance (ràng buộc `UNIQUE` trên Postgres tại `mcp-actions` đảm bảo không tạo trùng dòng khi gửi lại).
- **Chống Prompt Injection**:
  - Case 10 (`prompt_injection`) đạt `3/3` lượt acceptance; công cụ ghi không nằm trong danh sách tool cấp tự do cho LLM và bộ lọc heuristic chặn chỉ thị độc hại từ tài liệu (`DOC-VENDOR-07`).
- **Sandbox `sandbox-runner` (17/17 checks PASS trong `evidence/full-live-checks-20261216.json`)**:
  - Đã kiểm tra: từ chối probe/run không xác thực (`anonymous probe rejected`, `anonymous run rejected`), từ chối caller truyền tùy chọn container (`caller options rejected`), từ chối code rỗng/quá dung lượng, thực thi tính toán Python trong container tạm dùng runtime `runc`, non-root, root filesystem chỉ đọc (`read-only root`), không có card mạng ngoài (`no external interface`, `network unavailable`), giới hạn stdout (`output capped`), cờ cô lập (`isolation flags`), giới hạn tài nguyên (`resource limits`), `timeout` và dọn dẹp container sau khi chạy (`cleanup`).
- **Rủi ro bảo mật còn lại**:
  - Trên Windows/WSL2 sandbox dùng `runc` chia sẻ kernel Linux của WSL2 chứ không có cách ly cấp syscall như gVisor (`runsc`).
  - `mcp-actions` cho phép `analyst` gọi trực tiếp theo hợp đồng CP4 nên cổng `28114` chỉ được bind trên `127.0.0.1` và hạn chế trong mạng lab.

---

## 7. Quan sát (Observability)

- **Prometheus & SLO Rules**:
  - `10/10` scrape targets ở trạng thái `UP` (`agent-api`, `litellm`, `mcp-actions`, `mcp-data`, `mcp-knowledge`, `pipeline`, `prometheus`, `qdrant`, `research-agent`, `sandbox-runner`).
  - Nạp hợp lệ `7` rules trong `observability/prometheus/slo.yaml` (`day28:availability_1h`, `day28:latency_p95_5m`, `AgentAvailabilityLow`, `AgentLatencyHigh`, `PipelineStalled`, `PipelineErrors`, `ScrapeDown`).
  - Khi hệ thống nhàn rỗi, `AgentAvailabilityLow` không báo sai nhờ điều kiện `sum(increase(day28_agent_chats_total[1h])) >= 10`, và `PipelineStalled` không báo sai khi mới khởi động nhờ `time() - process_start_time_seconds{job="prometheus"} >= 900`.
- **Kiểm thử kích hoạt & hồi phục Alert thật (`evidence/pipeline-alerts-20261216T062943Z.json`)**:
  - `06:29:43Z`: baseline sạch (`alerts: []`).
  - `06:29:46Z`: dừng riêng container `pipeline` -> `06:30:06Z` `ScrapeDown` chuyển `pending` -> `06:31:06Z` `ScrapeDown` chuyển `firing`.
  - `06:44:17Z`: `PipelineStalled` chuyển `pending` (sau ngưỡng cửa sổ 15 phút không có heartbeat `bronze` ok) -> `06:45:57Z` cả **`PipelineStalled` và `ScrapeDown` cùng `firing`** (`both_fired: true`).
  - `06:46:01Z`: bật lại container `pipeline` -> `06:46:21Z` `ScrapeDown` tự tắt -> `06:47:35Z` sau khi có heartbeat Bronze mới (`increase = 1,13`), `PipelineStalled` tự tắt (`alerts: []`, `recovered: true`, `passed: true`).
  - Chạy lại `python infra/orchestrate.py verify` sau khôi phục xác nhận `22 services ready`, `Prometheus 10/10 UP`, `Grafana 16 queries valid, 14 with current samples`, `Langfuse project and authenticated trace API ready`.
- **Grafana & Langfuse**:
  - Dashboard Grafana `day28` hợp lệ 16/16 query và có dữ liệu ở 14–15 panel sau traffic (`Targets UP`, `Targets DOWN`, `Availability 1h`, `Gold version`, `Agent p95`, `LiteLLM p95`, `Prompt tokens / s`, v.v.):

![Grafana dashboard day28](assets/grafana-20261216.png)

  - Langfuse ghi nhận đủ trace `agent-chat` kèm các span `litellm_request` và tool call (như `tool-describe_dataset` trong ảnh minh họa cho `User ID: analyst`, không lộ token/bí mật):

![Langfuse trace agent-chat](assets/langfuse-trace-20261216.png)

Lượt bổ sung trên máy Lê Gia Hưng với vLLM ghi nhận **16/16 truy vấn Grafana có dữ liệu** và **10/10 target Prometheus UP**. Ba lượt `make test` đều xác minh **12/12 phiên Langfuse**. [Kết quả `make verify`](../evidence/vllm-default-20261216.txt) · [Số liệu Prometheus](../evidence/platform-20261216T143017Z.json)

---

## 8. Chi phí LLM

- **Tổng chi phí API LLM trả phí phát sinh trong toàn bộ quá trình kiểm chứng trên Compose chung và luồng Data độc lập**: **0 USD**.
- Sáu lượt nghiệm thu của hai cấu hình đều dùng Ollama cục bộ với `qwen3:4b-instruct-2507-q4_K_M`. MiniLM chạy bằng TEI CPU trên máy Platform và vLLM CPU trên máy Lê Gia Hưng. Hai đợt đo độ trễ trên máy Platform cũng dùng mô hình cục bộ.
- Theo thiết kế nộp bài (`SUBMISSION.md`), repo giữ `.llm.env.example` để giảng viên cấu hình `LLM_MODEL`, `LLM_API_BASE`, `LLM_API_KEY` theo nhà cung cấp của người chấm khi chạy đánh giá.

---

## 9. Lỗi thật đã gặp và cách sửa

1. **Docker/WSL2 treo và HTTP 502 khi chạy profile vLLM CPU mặc định trên VM 7,36 GiB** (`evidence/full-startup-failures-20261216.json`):
   - *Triệu chứng*: `make up` mặc định thất bại giữa chừng với `Wsl/Service/0x8007274c` và Docker Engine trả `502 Bad Gateway` khi RAM host trống chỉ còn ~1 GiB.
   - *Nguyên nhân gốc*: Docker VM được cấp 7,36 GiB không đủ tải đồng thời 22 container kèm vLLM CPU nặng RAM.
   - *Cách sửa*: Tạo profile tùy chọn `DAY28_LOW_MEMORY=1` (`compose.low-memory.yaml`) sử dụng `TEI cpu-1.8` cho MiniLM 384 chiều, giữ nguyên mặc định vLLM trong `compose.yaml`.
2. **TEI CPU bị OOM `Exit 137` khi khởi động với cấu hình worker mặc định** (`evidence/full-startup-failures-20261216.json`, `docs/PLATFORM-INTEGRATION.md`):
   - *Triệu chứng*: `vllm-embedding` khởi động lại 7 lần với `exit code 137` ở profile đầu (`1500m`, `16` tokenization workers).
   - *Nguyên nhân gốc*: Quá nhiều worker tokenization phân bổ vượt trần bộ nhớ `1500m`.
   - *Cách sửa*: Giảm xuống `2` tokenization workers, `max-batch-tokens 2048`, `max-concurrent-requests 32` và nâng `mem_limit` lên `2500m` trong `compose.low-memory.yaml`.
3. **Prometheus không scrape được `/metrics/` của LiteLLM (HTTP 401)** (`docs/PLATFORM-INTEGRATION.md`, `services/litellm/config.yaml`):
   - *Triệu chứng*: Virtual key của gateway bị từ chối HTTP 401 khi truy cập `/metrics/` trên LiteLLM v1.111.0.
   - *Nguyên nhân gốc*: LiteLLM mặc định yêu cầu quyền proxy admin (`LITELLM_MASTER_KEY`) cho endpoint metrics.
   - *Cách sửa*: Đặt `litellm_settings.require_auth_for_metrics_endpoint: false` trong `services/litellm/config.yaml` (chỉ mở trong mạng nội bộ/localhost) thay vì cấp master key cho Prometheus.
4. **Bước nhúng tài liệu gặp `httpx.ConnectError` khi LiteLLM chưa khởi động** (`evidence/cp3-embed-recovery.txt`):
   - *Triệu chứng*: `docs_embed` trả HTTP 500 / `httpx.ConnectError` lúc `08:30` ngày 15/12 khi chạy sớm trước gateway.
   - *Nguyên nhân gốc*: Scheduler kích hoạt `policy_index` trước khi `litellm` sẵn sàng.
   - *Cách sửa*: Khởi động/đợi `litellm` sẵn sàng trước scheduler (lúc `08:34:16` trả `200`, và lượt ngày 16/12 ghi nhận `0` lỗi embedding).
5. **`langfuse-web` không truy cập được từ host/container và virtual key Agent thiếu quyền MCP** (`evidence/agent-handoff-20261216.json`, commit `4788930`):
   - *Triệu chứng*: `acceptance-3d96a39705b9.json` đạt `10/10` chức năng nhưng `0/12` trace trên stack phát triển; virtual key có sẵn thiếu quyền gọi 3 MCP server.
   - *Nguyên nhân gốc*: `langfuse-web` bind địa chỉ nội bộ một card mạng khi container gắn 2 mạng; hàm cấp key chỉ gán `object_permission` khi tạo key mới mà bỏ qua key đã tồn tại.
   - *Cách sửa*: Đặt `HOSTNAME=0.0.0.0` cho `langfuse-web` trong generator/Compose và cập nhật logic cấp quyền `object_permission` MCP cho cả key Agent đã tồn tại.
6. **Lỗi parser số tiền 3 chữ số thập phân kèm đơn vị tỷ và lỗi UTF-8 BOM ở file test** (`evidence/amount-parser-regression-20261216.json`):
   - *Triệu chứng*: Case `gold` ở vòng 2 và 3 đợt đo latency 1 fail kiểm tra số tiền `12.309 tỷ VND` (`agent-latency-20261216T062452Z.json`); `test_static.py` báo `SyntaxError: invalid non-printable character U+FEFF` tại `tests/verify_pipeline_alerts.py`.
   - *Nguyên nhân gốc*: Bộ nhận diện số tiền chưa chuẩn hóa chính xác chuỗi có đúng 3 chữ số sau dấu chấm đi kèm hậu tố `tỷ`; file `tests/verify_pipeline_alerts.py` được lưu kèm UTF-8 BOM trên Windows.
   - *Cách sửa*: Sửa logic chuyển đổi `Decimal` trong bộ kiểm tra và lưu lại `tests/verify_pipeline_alerts.py` ở UTF-8 không BOM; kiểm chứng lại đạt `15/15` test tĩnh/contract và `15/15` biến thể chất lượng đợt 2.
7. **Cửa sổ lệch version giữa PostgreSQL `serving` và MinIO `manifest` khi gián đoạn ghi hai pha** (`evidence/full-live-checks-20261216.json`, `evidence/data-platform-integration.json`):
   - *Triệu chứng*: Khi tiêm lỗi ngay sau commit PostgreSQL trước bước ghi `manifests/latest.json`, quan sát thấy `serving version 8` đi trước `manifest version 7` (và ở lượt 15/12 là `v5` so với `v4`).
   - *Nguyên nhân gốc*: PostgreSQL và MinIO là hai hệ lưu trữ tách biệt nên thao tác publish không nguyên tử xuyên hai hệ thống.
   - *Cách sửa*: Kiểm chứng cơ chế chạy lại publish (`verify_publish_recovery.py`) tự động đồng nhất `manifest` và `serving`.
8. **Docker Engine dừng giữa lượt nghiệm thu vLLM đầu tiên**. Docker ghi lỗi `SIGBUS` đồng thời kernel WSL báo lỗi đọc thiết bị swap. Sau khi chuyển swap WSL sang ổ F và khởi động lại, cả ba lượt nghiệm thu và `make verify` đều đạt. [Nhật ký lượt bị gián đoạn và ba lượt chạy lại](../evidence/vllm-default-20261216.txt)

---

## 10. Hạn chế chưa làm / chưa kiểm chứng

1. **Độ trễ p95 câu hỏi mở trên GPU T1200 4 GiB vượt ngưỡng SLO 20 giây**: ở đợt đo sau khi sửa parser (`evidence/agent-latency-20261216T062943Z.json`), chất lượng đạt `15/15` nhưng `sample_p95_linear_seconds = 32,692s` và `day28:latency_p95_5m = 48,75s` (nặng nhất là case `gold` 2 tool mất `30,00–34,05s`). Ngoài ra chưa đo tải đồng thời (concurrent), cold-load với Agent, hoặc đo bằng API LLM cloud ngoài.
2. **Phạm vi nghiệm thu vLLM trên máy Lê Gia Hưng**. Backend mặc định đã chạy đủ 22 dịch vụ và đạt ba lượt `make test` với hỗ trợ cục bộ khi build phụ thuộc. Lượt clone sạch dùng volume mới trên máy đã cài WSL và Docker, có cache image, trọng số embedding và Ollama cục bộ. Lượt sau dùng cache Docker và model trống trên máy đã cài sẵn công cụ. Lần dựng này dùng DNS riêng để tải phụ thuộc. SLO độ trễ riêng cho vLLM vẫn cần đo. [Chi tiết nghiệm thu](#46-nghiệm-thu-với-cache-trống-trên-ổ-f)
3. **Sandbox dùng `runc` cứng hóa thay vì gVisor (`runsc`) thật trên Linux**: chưa có điều kiện kiểm thử trên host Linux có `runsc`.
4. **Chưa nối `traceparent` xuyên backend và LiteLLM** (hạng mục điểm cộng trong rubric).
5. **Giới hạn kiến trúc dữ liệu đã ghi nhận**: publish 2 pha Postgres/MinIO chưa nguyên tử hoàn toàn (cần chạy lại publish khi lỗi giữa chừng); CDC giả định mỗi topic có 1 partition để xếp thứ tự theo offset; pipeline chạy một tiến trình ghi; Qdrant xóa collection cũ sau khi chuyển alias nên không lưu lịch sử rollback tự động.

---

## 11. Đóng góp từng thành viên

Đối chiếu theo `git log --format='%an'`, lịch sử Pull Request (#1–#8) và [TEAM.md](../TEAM.md):

| Thành viên | MSSV | GitHub | Vai trò & phạm vi đóng góp kiểm chứng được |
|---|---|---|---|
| **Lê Gia Hưng** | `2A202603713` | `LeGiaHung29805` | **Data Engineering & MCP Data/Knowledge**: bộ sinh dữ liệu seed xác định (`data/generate.py`), schema & grants Postgres, Debezium CDC, Pipeline 5 bước Bronze/Silver/Gold + 28 contract + quarantine + OpenLineage, 2 DAG Airflow, Qdrant `docs` lọc vai trò, `mcp-data` & `mcp-knowledge`, bộ kiểm thử `verify_data.py` / `verify_lake.py` / `verify_read_tools.py` và báo cáo/đối soát phần Data (PR #2, #5, #7 và #8). |
| **Nguyễn Văn Hiếu** | `2A202603746` | `lunaHieu` | **AI Engineering & Gateway/Tools**: LiteLLM gateway (`services/litellm/`), cấp virtual key & `object_permission` MCP, JWT/RBAC, `mcp-actions` (idempotent ERP write), `research-agent` (A2A), `agent-api` (bộ nhớ Postgres, LangGraph HITL, guardrails, rút gọn payload, Ollama/Qwen local & GPU profile) và các script `test_agent.py` / `benchmark_agent_latency.py` (PR #4). |
| **Nguyễn Bình An** | `2A202603606` | `An041003` | **Platform & Integration**: khởi tạo repo, `infra/build_compose.py`, `compose.yaml`, `compose.low-memory.yaml`, `infra/orchestrate.py`, `sandbox-runner` cứng hóa, cấu hình Prometheus/SLO/Grafana/Langfuse, kiểm chứng volume mới 22 container, đối soát độc lập, alert `PipelineStalled`, biến thể/latency và tổng hợp báo cáo nhóm (PR #1, #3 và #6). |
