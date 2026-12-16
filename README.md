# Hướng dẫn chạy của nhóm · cập nhật 16/12/2026

Lê Gia Hưng phụ trách Data, Nguyễn Văn Hiếu phụ trách Agent và Nguyễn Bình An phụ trách Platform. Xem [thông tin nhóm](TEAM.md) và [báo cáo nghiệm thu](submission/REPORT.md).

Chuẩn bị Docker với Linux containers, Python 3.11+, GNU Make, Git và thông tin truy cập một mô hình hỗ trợ tiếng Việt và tool calling. Cấp ít nhất 12 GiB RAM, 6 CPU và chừa 40 GiB đĩa cho Docker. Lần đầu cần Internet để tải image, build phụ thuộc và tải trọng số embedding.

Chạy từ nhánh `main` trong shell POSIX.

```sh
git clone https://github.com/An041003/K5-L3L4-Track2-DAY28-WAWC-Capstone-Lab.git
cd K5-L3L4-Track2-DAY28-WAWC-Capstone-Lab
test -f .llm.env || cp .llm.env.example .llm.env
chmod 600 .llm.env
${EDITOR:-vi} .llm.env
make up
make test && make verify
```

Điền `LLM_MODEL`, `LLM_API_BASE` và `LLM_API_KEY` trong `.llm.env` theo mẫu của nhà cung cấp. Chỉ LiteLLM nhận file này. Trên PowerShell, dùng `Copy-Item .llm.env.example .llm.env` nếu file đích chưa có, rồi mở bằng trình soạn thảo cục bộ. `make up` tự sinh các bí mật còn thiếu trong `.env`.

Để dùng Qwen cục bộ, khởi động Ollama rồi chạy `ollama pull qwen3:4b-instruct-2507-q4_K_M`. Trên Windows có thể chạy `services/start_ollama.ps1` trong cửa sổ riêng. Dùng mẫu Ollama ở `.llm.env.example`, với `LLM_API_BASE` trỏ đến địa chỉ mà container LiteLLM truy cập được. Docker Desktop dùng `host.docker.internal`; Docker Engine trên Linux/WSL có thể cần địa chỉ host gateway riêng.

Compose mặc định dùng vLLM CPU cho embedding. Máy ít RAM có thể đặt `DAY28_LOW_MEMORY=1` trước `make up` để dùng TEI CPU 1.8 với cùng MiniLM 384 chiều. Trên PowerShell dùng `$env:DAY28_LOW_MEMORY='1'`. Nhóm đã chạy vLLM mặc định từ clone sạch với volume mới và chạy TEI CPU trên Docker 7,36 GiB. [Kết quả nghiệm thu](submission/REPORT.md)

Giữ `.env`, `.llm.env` và `.work/gateway.env` ở máy chạy. `make stop` giữ volume. Có thể đặt `COMPOSE_PROJECT_NAME` để kiểm thử với volume mới sau khi đã dừng stack chiếm cùng cổng.

| Giao diện/API localhost | Cổng |
|---|---|
| Agent / Airflow | 28101 / 28102 |
| MinIO API / Console | 28103 / 28104 |
| Grafana / Prometheus | 28105 / 28106 |
| Qdrant / LiteLLM / Langfuse | 28107 / 28108 / 28109 |
| Research / MCP Data / Knowledge / Actions | 28111 / 28112 / 28113 / 28114 |
| Debezium Connect / Pipeline | 28115 / 28116 |

Dùng tài khoản `analyst`, `viewer`, `research` và mật khẩu tương ứng trong `.env`; không chép token vào báo cáo. Xem [hợp đồng tích hợp](docs/PLATFORM-INTEGRATION.md) cho kiểm thử chuyên sâu và giới hạn publish. Chưa coi push GitHub là nộp LMS.

---

# Capstone Day 28 · Trợ lý dữ liệu nội bộ (repo học viên)

Nhóm 3–6 người dựng lại **toàn bộ** một nền tảng "trợ lý dữ liệu nội bộ" chạy bằng Docker Compose trên laptop, rồi nộp **link repo công khai** lên LMS.

> Phần Data do Lê Gia Hưng phụ trách đã tích hợp vào `main`, gồm mã nguồn, Compose và hai MCP đọc. Xem [hướng dẫn chạy, kiểm chứng và bàn giao](docs/DATA-ENGINEERING.md). Các phần Agent, Gateway và Platform có đặc tả bên dưới.

## Bài toán

Một nhà phân phối thiết bị văn phòng cần trợ lý trả lời bằng tiếng Việt về khách hàng, đơn hàng, hạn mức tín dụng và chính sách nội bộ; được phép đề xuất **nâng hạn mức** nhưng chỉ ghi vào ERP sau khi người có quyền duyệt. Mọi câu trả lời phải đi qua dữ liệu thật của hệ thống (CRM/ERP -> CDC -> lakehouse Gold), có phân quyền, có vết (trace) và đo được (metrics).

## Hệ thống cần dựng (22 container, ~9 GiB RAM đo thực tế)

```
Postgres(CRM,ERP) --Debezium--> Kafka --> Bronze -> Silver -> [contract] -> Gold -> publish   (Delta trên MinIO, Airflow điều phối)
Tài liệu chính sách --> embed (LiteLLM -> vLLM embedding) --> Qdrant (lọc theo vai trò)
Agent API (FastAPI + LangChain/LangGraph, nhớ hội thoại trong Postgres, duyệt người trước khi ghi)
   -> LiteLLM gateway (alias `llm` -> nhà cung cấp mô hình của nhóm: OpenRouter, OpenAI, Anthropic...) -> 3 MCP server (data / knowledge / actions) -> Postgres, Gold, Qdrant
   -> sandbox-runner (chạy Python lạ, không mạng) ; research-agent (A2A)
Prometheus + Grafana (SLO) ; Langfuse (+ClickHouse, Redis) trace
```

![Tổng quan kiến trúc](assets/diagrams/overview.png)

## Đọc theo thứ tự

1. [guides/00-SETUP-LAPTOP.md](guides/00-SETUP-LAPTOP.md) : máy, Docker, API key mô hình của nhóm, chia vai
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md) : kiến trúc, danh sách service, cổng, phiên bản
3. [docs/DATA-SPEC.md](docs/DATA-SPEC.md), [docs/API-SPEC.md](docs/API-SPEC.md) : dữ liệu và hợp đồng API
4. [guides/PHASES.md](guides/PHASES.md) : 7 chặng với checkpoint tự kiểm
5. [pseudocode/](pseudocode/) : thuật toán từng thành phần (không phải code để chép)
6. [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md) : 10 case chấp nhận + cách giảng viên chấm
7. [RUBRIC.md](RUBRIC.md), [SUBMISSION.md](SUBMISSION.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Quy trình làm việc

Một người tạo repo công khai của nhóm từ repo này (Use this template / fork), mời các bạn còn lại. Mỗi vai một nhánh, hợp nhất bằng Pull Request có review chéo (lịch sử commit là bằng chứng đóng góp). Điền [TEAM.md](TEAM.md). Không commit bí mật (`.env`, khóa mô hình): repo công khai, lộ khóa là bị trừ điểm nặng và khóa bị thu hồi.
