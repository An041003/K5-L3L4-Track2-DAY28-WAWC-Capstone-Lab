# Hướng dẫn chạy của nhóm · cập nhật 16/12/2026

Nhóm: Nguyễn Bình An (Platform), Lê Gia Hưng (Data), Nguyễn Văn Hiếu (Agent). Thông tin ở [TEAM.md](TEAM.md); số đo và giới hạn ở [báo cáo](submission/REPORT.md). Nội dung đề bài gốc được giữ nguyên bên dưới.

Chuẩn bị Docker Desktop Linux containers, Python 3.11+, GNU Make, Git và Ollama. Bật server Ollama trước khi chạy; trên Windows dùng `services/start_ollama.ps1` trong cửa sổ riêng (có thể truyền `-Ollama <đường-dẫn-exe>`). Script đặt context 32768, một request đồng thời và model trong `.work/ollama-models`. Máy đã có Ollama chạy cần kiểm tra cấu hình server hiện hữu. Model và image tải lần đầu cần Internet và dung lượng đĩa; chúng không nằm trong Git.

Mười lệnh cho shell POSIX sau khi có các công cụ và server Ollama:

```sh
git clone https://github.com/An041003/K5-L3L4-Track2-DAY28-WAWC-Capstone-Lab.git
cd K5-L3L4-Track2-DAY28-WAWC-Capstone-Lab
python -m pip install PyYAML
ollama pull qwen3:4b-instruct-2507-q4_K_M
make init-env
cp .llm.env.example .llm.env
${EDITOR:-vi} .llm.env
export DAY28_LOW_MEMORY=1
make up
make test && make verify
```

Trên PowerShell thay `cp` bằng `Copy-Item`, mở file bằng editor và dùng `$env:DAY28_LOW_MEMORY='1'`. Không ghi đè `.llm.env` đã có. Các lệnh sau clone áp dụng cho source chứa thay đổi tích hợp này; bản hiện tại đang được kiểm tra trên `feat/platform`.

Profile đã chạy thật dùng Docker 7,36 GiB và TEI CPU 1.8 cho MiniLM 384 chiều. Tên service vẫn là `vllm-embedding`; mặc định khi bỏ `DAY28_LOW_MEMORY` là vLLM, cần tài nguyên theo đề gốc. Profile giảm RAM không bảo đảm SLO LLM trên mọi laptop. `.env`, `.llm.env`, `.work/gateway.env` là bí mật cục bộ. `make stop` giữ volume; không xóa volume để thử lại. Có thể đặt `COMPOSE_PROJECT_NAME` để dùng volume mới độc lập nhưng phải dừng stack chiếm cùng cổng.

Với provider khác, sửa cả `LLM_MODEL`, `LLM_API_BASE`, `LLM_API_KEY` trong `.llm.env` theo mẫu rồi chạy lại `make up`; chỉ LiteLLM nhận file này. Đợt kiểm tra local không gọi provider trả phí. Linux cần host gateway phù hợp nếu dùng Ollama trên host.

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

> Nhánh Data đã có mã nguồn, Compose và hai MCP đọc của Người 1. Xem [hướng dẫn chạy, kiểm chứng và bàn giao](docs/NGUOI-1-DATA.md). Các phần Agent, Gateway và Platform có đặc tả bên dưới.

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
