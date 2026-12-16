# Day 28 · Platform

Nhánh `feat/platform` cung cấp hạ tầng, Sandbox Runner, observability và bộ kiểm thử cho [đề lab](README.md). Xem [hợp đồng tích hợp và kết quả chạy](docs/PLATFORM-INTEGRATION.md) trước khi ghép Data và Agent. Danh sách cổng và phiên bản chuẩn nằm trong [SERVICES.md](docs/SERVICES.md).

## Kiểm tra Data tích hợp

Chạy make data-check, make data-verify rồi make data-stop để kiểm Data thực tế trên project và volume riêng. Xem [hợp đồng tích hợp](docs/PLATFORM-INTEGRATION.md) để kiểm CDC và embedding qua gateway thử. Agent đã được ghép. Compose chung đã chạy đầy đủ ngày 16/12/2026; dùng [quickstart nhóm](README.md) và xem [báo cáo thực tế](submission/REPORT.md).

## Kiểm tra độc lập

Dùng Docker Compose v2.24+ với Linux containers, Python 3.11+, GNU Make và PyYAML. Thực hiện tại thư mục gốc. Trên Windows có thể thay `make` bằng lệnh Python tương ứng trong [Makefile](Makefile). Nếu chạy trực tiếp `infra/orchestrate.py test-embedding`, chạy `python infra/orchestrate.py models` trước.

```sh
python -m pip install PyYAML
make test-platform
make platform-check
make platform-stop
make test-embedding
make platform-stop
```

- `test-platform` kiểm tra Python, cấu trúc Compose, dashboard, rules, phân tách key và bộ phân tích câu trả lời. Cần PyYAML để chạy đủ các kiểm tra cấu hình.
- `platform-check` tạo project Docker `day28-platform-check` với 12 dịch vụ, volume riêng và Postgres trống ngoài phần khởi tạo hạ tầng. Chạy 17 probe sandbox, kiểm tra PostgreSQL, Qdrant, Connect, Prometheus, Grafana và Langfuse. Bảy target chờ Data/Agent sẽ báo DOWN. Không chạy đồng thời với stack nhóm vì dùng chung cổng host.
- `test-embedding` tải model một lần, xác minh SHA-256, chạy vLLM CPU offline và gọi trực tiếp hai đầu vào. Probe này chưa kiểm tra định tuyến LiteLLM. Với máy ít RAM, dừng project test giữa hai lần kiểm tra như trên.
- `platform-stop` chỉ dừng container test và giữ volume. Để kiểm tra riêng runner của project nhóm, dùng `make sandbox` rồi `make test-sandbox` và `make stop`.

## Chạy sau khi ghép các nhánh

Cấp tối thiểu 12 GiB RAM và 6 CPU cho Docker, chừa 40 GiB đĩa theo [hướng dẫn](guides/00-SETUP-LAPTOP.md). Lệnh dưới đây dành cho shell POSIX. Trên PowerShell dùng `Copy-Item .llm.env.example .llm.env` nếu chưa có file và mở bằng trình soạn thảo cục bộ.

```sh
make init-env
test -f .llm.env || cp .llm.env.example .llm.env
chmod 600 .llm.env
vi .llm.env
make up
make status
make test
make verify
python infra/collect_platform_evidence.py
make stop
```

Trong `.llm.env` đặt `LLM_MODEL` và key tương ứng với provider trong cấu hình LiteLLM của Agent. Chọn model hỗ trợ tool calling, tiếng Việt, context tối thiểu 32k và đặt giới hạn chi tiêu. Chỉ LiteLLM nhận file này. `make up` gọi bước tải model khi cần. `make core` chạy riêng Postgres, Kafka, MinIO và Qdrant sau khi có SQL. Không chạy trực tiếp `docker compose up` để thay bước điều phối.

`make test` tạo yêu cầu tín dụng thật trên DB **lab**, restart `agent-api` và phát sinh chi phí model. Chạy tuần tự, tránh có người khác ghi ERP trong lúc đo. Để kiểm CP7, chạy ba lượt và giữ cả lần lỗi. Lỗi trước khi đăng nhập không sinh báo cáo 10 case. `make verify` yêu cầu đủ 22 dịch vụ, CDC hoạt động, Gold đã publish, 10 target UP và ít nhất 12 panel có mẫu sau khi tạo lưu lượng.

## Truy cập và giữ bí mật

| Dịch vụ | Địa chỉ local | Đăng nhập |
|---|---|---|
| Airflow | http://127.0.0.1:28102 | admin, `AIRFLOW_ADMIN_PASSWORD` |
| MinIO | http://127.0.0.1:28104 | day28minio, `MINIO_ROOT_PASSWORD` |
| Grafana | http://127.0.0.1:28105/d/day28-capstone | admin, `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://127.0.0.1:28106/targets | chỉ localhost |
| Langfuse | http://127.0.0.1:28109 | admin@day28.local, `LANGFUSE_ADMIN_PASSWORD` |

`make init-env` sinh secret còn thiếu trong `.env`. Giữ nguyên file này khi dùng lại volume. `.work/gateway.env` giữ virtual key, `.work/qdrant-token` phục vụ scrape. Trên POSIX các file secret do script tạo có mode 0600. Trên Windows kiểm soát bằng ACL của tài khoản. Không gửi các file này, bản dump môi trường hoặc output Compose đã nội suy. Kiểm tra bằng `docker compose --profile "*" config --quiet`. Để đổi Compose, cập nhật `infra/build_compose.py`, chạy `python infra/build_compose.py` rồi `make test-platform`.
