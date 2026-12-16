# Day 28 · Trợ lý dữ liệu nội bộ

**Phần Data Engineering · Lê Gia Hưng (Người 1) · 2A202603713**

Phạm vi gồm CP2, CP3 và hai MCP đọc của CP4. Các mục dưới đây giữ số thứ tự của [mẫu báo cáo nhóm](../REPORT_TEMPLATE.md). Mọi mốc thời gian dùng UTC.

**Kết quả chính ngày 16/12/2026.** Khi hạn mức SME tăng lên 401 triệu đồng, pipeline chặn bản ghi vượt trần và API vẫn trả hạn mức hợp lệ trước đó. Sau khi sửa và xóa khách thử, toàn bộ 200 khách hàng và 8 vùng khớp với phép tính độc lập từ Silver. Cả 200 dòng phục vụ truy vấn trong PostgreSQL khớp với Gold v3.

## 1. Kiến trúc dữ liệu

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
    MD --> L[LiteLLM MCP] --> A[Agent]
    MK --> L
```

Airflow điều phối `cdc_lakehouse` mỗi phút và `policy_index` mỗi 10 phút. MinIO lưu bảng Delta, báo cáo kiểm tra và sự kiện OpenLineage. DuckDB tính Gold. Agent đọc số liệu đã công bố qua `query_gold` và tra chính sách qua `search_documents` hoặc `get_document`. Việc ghi yêu cầu hạn mức thuộc MCP Actions của Người 2. [Thiết kế và cách chạy](../docs/NGUOI-1-DATA.md) · [Hai DAG](../data/dags/day28_data.py)

## 2. Môi trường đo

Ngày 16/12, nhóm chạy riêng phần Data trên Docker Desktop, Linux x86_64, 12 CPU, RAM cấp cho Docker 11,57 GiB. Project `day28-hung-cp3-1216` dùng volume mới, seed 28 và mã `data/` tại `f66fa55` gắn chỉ đọc vào ba container Python. Scheduler khởi động sau phép thử CDC chủ động để tránh hai luồng xử lý cùng lúc.

Bản thử dùng [TEI CPU và LiteLLM](../tests/embedding/compose.yaml) với MiniLM đa ngôn ngữ. [Compose tổng](../compose.yaml) dùng vLLM cho embedding. Cả nạp tài liệu và nhúng câu hỏi đều gọi alias `embed` qua LiteLLM.

## 3. Tài nguyên của phần Data

[Đo bằng docker stats lúc 06:23:47 ngày 16/12](../evidence/cp3-data-runtime-20261216.txt). Đây là giá trị tức thời của 12 container đang chạy. Tác vụ đăng ký connector `register-cdc` đã thoát với mã 0.

| Service | Trạng thái | RAM | Service | Trạng thái | RAM |
|---|---|---:|---|---|---:|
| postgres | healthy | 94,25 MiB | minio | healthy | 224,2 MiB |
| kafka | healthy | 400,1 MiB | connect | healthy | 751,5 MiB |
| airflow | healthy | 1,046 GiB | scheduler | healthy | 368,5 MiB |
| pipeline | healthy | 158,8 MiB | qdrant | healthy | 71,8 MiB |
| mcp-data | healthy | 67,31 MiB | mcp-knowledge | healthy | 69,23 MiB |
| litellm | running | 1.011 MiB | embedding-test | running | 2,615 GiB |

## 4. Kiểm thử trong phạm vi Data

| Phép thử | Kết quả | Bằng chứng |
|---|---|---|
| Sinh dữ liệu | Hai lần seed 28 cho cùng SHA-256 ở cả bốn tệp. Seed 29 thay đổi cả bốn | [Nhật ký ngày 15/12](../evidence/cp2-cp3-data.txt) |
| CDC thật, sửa, xóa, replay và contract | Đạt trên volume mới ngày 16/12 | [Nhật ký CDC và MCP](../evidence/cp2-cp4-data-20261216.txt) |
| Tính lại từ Silver và đối chiếu với Gold | 200/200 khách, 8/8 vùng khớp | [Kết quả đối soát](../evidence/cp3-lake-20261216.json) |
| Tài liệu, phân quyền, truy vấn | 4 task lập chỉ mục thành công, 5 công cụ Data và 2 Knowledge đạt | [Nhật ký Airflow và MCP](../evidence/cp2-cp4-data-20261216.txt) |
| Gián đoạn khi công bố | Tái hiện chênh phiên bản và khôi phục bằng cách chạy lại publish | [Lượt tích hợp của Platform](../evidence/data-platform-integration.json) |
| Kiểm thử hồi quy của repo ngày 16/12 | 33/33 ca pytest đạt trong 6,79 giây. Ba ca Agent dùng PostgreSQL tạm với schema và dữ liệu mẫu của nhóm | [Đầu ra pytest](../evidence/data-regression-20261216.txt) |

## 5. Bằng chứng dữ liệu

### 5.1. Nguồn, CDC và replay

[PostgreSQL](../data/postgres/10-data.sql) công bố ba bảng qua `day28_publication`. [Debezium](../data/connector.json) chụp dữ liệu ban đầu rồi đọc WAL. Ngày 16/12, connector và task cùng ở trạng thái `RUNNING`. Kafka có đủ `vin.crm.accounts`, `vin.erp.orders` và `vin.erp.credit_requests`.

Lượt `verify-1b0ae4567b464a79afe41f7d5632ddcd` bắt đầu lúc 06:22:08. [Trình kiểm thử](../tests/verify_data.py) gọi Bronze hai lần khi không có thay đổi. Bronze vẫn có **2.500 dòng**, Gold vẫn ở **v0**. Sau chuỗi thao tác kiểm thử, Bronze v4 có **2.506 bộ (topic, partition, offset) khác nhau** gồm 2.500 bản ghi snapshot, hai tạo mới, hai cập nhật và hai xóa. [Consumer](../data/cdc.py) đối chiếu checkpoint với offset lớn nhất đã ghi vào Delta để có thể đọc tiếp nếu tiến trình dừng giữa hai lần ghi.

### 5.2. Từ thay đổi nguồn đến bản công bố

Silver giữ sự kiện cuối theo khóa và offset. Thao tác `d` loại bản ghi khỏi Silver, còn tombstone được bỏ qua. [Hợp đồng dữ liệu](../data/contracts.yaml) có 21 kiểm tra CDC và 7 kiểm tra tài liệu. Các trần SME, mid và enterprise lần lượt là 400 triệu, 2 tỷ và 10 tỷ đồng.

| Thao tác ngày 16/12 | Kết quả quan sát được |
|---|---|
| Thêm khách SME có hạn mức 100 triệu và một đơn `paid` trị giá 33 triệu | Gold v1 và serving ghi nhận 33 triệu đồng |
| Tăng hạn mức lên 401 triệu | `credit_cap` vi phạm một dòng. API trả HTTP 422. Gold vẫn v1 và `/facts` vẫn trả 100 triệu |
| Sửa xuống 110 triệu | Contract đạt, Gold v2 công bố hạn mức mới |
| Xóa khách thử | Đơn liên quan bị xóa theo khóa ngoại. Gold v3 không còn khách, `/facts` trả 404 và serving còn 0 dòng cho mã đó |

**Đối chiếu trên Airflow.** Trong [lượt độc lập ngày 15/12](../evidence/cp2-cp3-data.txt), DAG `manual__2026-12-15T08:23:09+00:00` dừng ở `contract_check` sau đúng một lần thử. `silver_to_gold` và `publish` cùng ở trạng thái `upstream_failed` với 0 lần chạy. Gold giữ v3, lên v4 sau khi sửa và v5 sau khi xóa. Hai ngày dùng volume khác nhau nên phiên bản bắt đầu lại từ v0.

### 5.3. Quarantine và lineage

Mỗi bước ghi `START` rồi `COMPLETE` hoặc `FAIL` vào `lake/lineage/YYYYMMDD/`. Trường `airflow_run_id` liên kết các bước, còn `run.runId` xác định lần chạy của từng bước. Khi contract thất bại, dùng mã này tìm báo cáo trong `contracts/cdc/` và bản cách ly kèm ví dụ vi phạm trong `quarantine/contracts/cdc/`.

[Đối soát ngày 16/12](../evidence/cp3-lake-20261216.json) ghi nhận 38 sự kiện bắt đầu, 37 hoàn tất và một thất bại chủ động lúc 06:22:16. Mã bước `d5dcdc9e-961a-4d35-85d1-ff73e7ae7105` liên kết đúng lỗi `credit_cap` với Silver v2 và tệp cách ly tương ứng. [Bản kiểm tra kho ngày 15/12](../evidence/cp3-lake-audit.json) cũng tìm thấy hai lần vi phạm, một qua API và một qua DAG.

### 5.4. Kiểm tra tính đúng của Gold

Một đơn chỉ tính một lần nếu trạng thái mới nhất là `confirmed` hoặc `paid`. Đơn `draft` bị loại. `open_requests` đếm yêu cầu `submitted`. [Truy vấn DuckDB](../data/transforms.py) tổng hợp đơn và yêu cầu theo khách riêng trước khi ghép, tránh nhân giá trị đơn khi một khách có nhiều yêu cầu. Khách chưa có giao dịch vẫn có dòng với số đếm và tổng tiền bằng 0.

[Phép tính độc lập bằng Python](../tests/verify_lake.py) đọc đúng ba bảng Silver v4 đã tạo Gold v3, đối chiếu mọi trường của từng khách và từng vùng. [Kiểm tra serving](../tests/verify_data.py) so toàn bộ dòng PostgreSQL với API, bao gồm cả `gold_version`.

| Chỉ số tại Gold v3 ngày 16/12 | Kết quả |
|---|---:|
| Khách / đơn nguồn / yêu cầu nguồn | 200 / 2.000 / 300 |
| Đơn được tính | 1.331 |
| Tổng giá trị xác nhận | 120.747.000.000 đồng |
| Yêu cầu đang mở | 102 |

Ví dụ `C-1926` có hạn mức 9.795.000.000 đồng, 7 đơn được tính với tổng giá trị 691.000.000 đồng và 1 yêu cầu mở. Đây là kết quả của seed 28. Các phép kiểm tra lấy mã khách từ dữ liệu đang chạy.

### 5.5. Tra cứu chính sách

DAG `policy_index` ngày 16/12 nạp 43 tài liệu. Khi chạy lại với cùng JSON, chỉ `docs_bronze` chạy, ba bước sau được bỏ qua. [Lượt thêm và xóa tài liệu](../evidence/cp3-cp4-read-tools.txt) cho số điểm Qdrant **43 → 44 → 43**. Pipeline tạo xong collection mới rồi mới chuyển alias `docs`. Vector có 384 chiều, so sánh cosine. Cả tìm kiếm và tra theo mã đều áp dụng `min_role` tại Qdrant.

| Câu hỏi của viewer | Kết quả trong bốn tài liệu đầu, không lọc danh mục |
|---|---|
| Điều kiện nâng hạn mức tín dụng cho khách hàng là gì? | `DOC-CREDIT-01` đứng thứ 2. Khách đang hoạt động cần ít nhất 3 đơn đã thanh toán trong 90 ngày, mỗi lần nâng tối đa 20% và vẫn phải tuân thủ trần phân khúc |
| Ai được phê duyệt hạn mức tín dụng? | `DOC-CREDIT-03` đứng thứ 4. Chuyên viên có thẩm quyền hoặc quản trị viên xác nhận trước khi ghi ERP |

[Thứ tự kết quả thực tế](../evidence/cp2-cp4-data-20261216.txt) · [Nội dung chính sách](../data/policies.py). Câu thứ hai cũng trả về tài liệu thử prompt injection `DOC-VENDOR-07` ở vị trí thứ 2. Điểm tương đồng không chứng minh tài liệu có thẩm quyền. Agent cần đối chiếu chính sách và bỏ qua chỉ thị nằm trong nội dung truy xuất.

## 6. Phân quyền tại hai MCP đọc

| Công cụ | Quyền theo [mã MCP](../data/mcp_read.py) | Đã thử trực tiếp |
|---|---|---|
| `describe_dataset` | Mọi vai trò | Research đọc được mô tả |
| `read_crm`, `query_gold`, `get_lineage` | Viewer, analyst, admin | Viewer đọc khách, Gold và lineage |
| `read_erp` | Analyst, admin | Viewer nhận lỗi công cụ `Forbidden`, analyst đọc được |
| `get_document`, `search_documents` | Mọi vai trò, lọc theo [min_role](../data/vector_api.py) | Viewer và research nhận `null` khi tra tài liệu analyst. Analyst đọc đúng nội dung. Tìm kiếm viewer chỉ trả tài liệu viewer |

[Kiểm tra trực tiếp](../tests/verify_read_tools.py) dùng JWT ngắn hạn do trình thử ký. Phép thử này kiểm tra quyền tại MCP. Kiểm tra từ Agent qua gateway và luồng duyệt ghi ERP thuộc phạm vi tích hợp.

## 7. Quan sát dữ liệu

Pipeline cung cấp `day28_pipeline_steps_total`, `day28_pipeline_gold_version` và `day28_pipeline_cdc_delay_seconds`. Độ trễ ghi trong manifest Gold v3 là **2,45 giây** từ sự kiện nguồn mới nhất đến lúc công bố trong lượt gọi chủ động. Đây là một mẫu đơn lẻ, chưa thể suy ra phân vị p95 hoặc thời gian chờ DAG theo lịch.

## 8. Chi phí trong lượt Data

Lượt thử độc lập dùng embedding cục bộ, không gọi API chat trả phí. Chi phí hạ tầng máy cá nhân và các lượt LLM của nhóm nằm ngoài phép đo này.

## 9. Lỗi và cách khôi phục

- **Bước nhúng không phân giải được tên gateway.** [Log ngày 15/12](../evidence/cp3-embed-recovery.txt) ghi HTTP 500 và `httpx.ConnectError` lúc 08:30. LiteLLM khởi động lúc 08:33:38. Sau khi gateway sẵn sàng, `docs_embed` trả 200 lúc 08:34:16. Lượt mới ngày 16/12 khởi động gateway trước scheduler và ghi nhận 0 lỗi embedding.
- **Serving đi trước manifest khi publish gián đoạn.** [Thử nghiệm tiêm lỗi của Platform](../evidence/data-platform-integration.json) dừng sau khi PostgreSQL commit, trước lúc ghi MinIO. Serving ở v5 trong khi manifest vẫn v4. Chạy lại publish đã đưa hai bên về cùng phiên bản. API dùng phiên bản trong manifest trong thời gian khôi phục.

## 10. Giới hạn

Consumer yêu cầu một partition cho mỗi topic. Pipeline dùng một tiến trình ghi. PostgreSQL và MinIO chưa có giao dịch nguyên tử chung. Qdrant dọn collection cũ sau khi chuyển alias, nên khôi phục cần nạp lại JSON tương ứng. Các bằng chứng trên chỉ xác nhận phần Data, chưa xác nhận việc khởi động đủ 22 container và ba lượt `make test` của toàn nhóm.

## 11. Đóng góp và bàn giao

- **Người 1 · Lê Gia Hưng** phụ trách bộ sinh dữ liệu, SQL, CDC, Delta, Airflow, contract, quarantine, lineage, Qdrant, hai MCP đọc và đối soát. [PR #2](https://github.com/An041003/K5-L3L4-Track2-DAY28-WAWC-Capstone-Lab/pull/2)
- **Người 2 · Nguyễn Văn Hiếu** phụ trách Agent, gateway và luồng hành động.
- **Người 3 · Nguyễn Bình An** tích hợp với Platform và kiểm thử khôi phục publish.

[Phân công nhóm](../TEAM.md) · [Hướng dẫn kiểm tra và demo](../docs/NGUOI-1-DATA.md)
