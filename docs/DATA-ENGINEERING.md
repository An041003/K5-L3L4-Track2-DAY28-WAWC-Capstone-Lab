# Lê Gia Hưng · Data Engineering

> Cập nhật ngày 16/12/2026. Xem [báo cáo và bằng chứng Data](../submission/REPORT.md) và [cấu hình tích hợp](PLATFORM-INTEGRATION.md). Compose độc lập dùng project `vin-day28-data-dev`, có volume riêng. Chỉ chạy một stack dùng các cổng 281xx tại mỗi thời điểm.

Lê Gia Hưng chịu trách nhiệm từ dữ liệu nguồn đến số liệu và trích dẫn mà agent có thể đọc. Trong sơ đồ tổng thể, đó là mặt phẳng dữ liệu và hai server `mcp-data`, `mcp-knowledge`. Phân công này gom được các lỗi khó đối soát về một đầu mối, chẳng hạn doanh thu đúng số nhưng sai phiên bản, hoặc tài liệu đúng chủ đề nhưng vượt quyền.

| Phần việc | Người thực hiện | Điểm bàn giao |
|---|---|---|
| Seed, schema CRM/ERP/serving, quyền DB, CDC, hai DAG, hợp đồng, quarantine, lineage, kho vector và hai MCP đọc | Lê Gia Hưng | API, quyền, bằng chứng replay/delete/contract, số liệu Gold tại phiên bản công bố |
| LiteLLM, alias `embed`, máy chủ embedding, virtual key, cấp JWT, agent, nghiên cứu A2A, duyệt và ghi ERP | Nguyễn Văn Hiếu | Chuyển tiếp JWT đến hai MCP. Chỉ `mcp-actions` nhận tài khoản DB `agent_app` để ghi yêu cầu |
| Compose toàn hệ thống, mạng/volume, Makefile, secret, scrape, dashboard, test chấp nhận, báo cáo | Nguyễn Bình An | Tích hợp service Data trong Compose tổng, chạy kiểm chứng từ volume mới, đối chiếu số agent với API và Silver |

## Luồng triển khai

```mermaid
flowchart LR
    PG[(Postgres CRM / ERP)] -->|WAL| D[Debezium]
    D --> K[Kafka vin.*]
    K --> B[Bronze CDC]
    B --> S[Silver]
    S --> C{Contract SQL}
    C -->|đạt| G[Gold DuckDB + Delta]
    C -->|vi phạm| Q[Quarantine trên MinIO]
    G --> P[Publish serving + manifest]
    P --> MD[MCP Data]
    PG -->|SELECT| MD
    J[documents.json] --> BD[Bronze tài liệu]
    BD --> SD[Silver tài liệu]
    SD --> CD{Contract tài liệu}
    CD -->|đạt| E[Pipeline gọi LiteLLM embed]
    CD -->|vi phạm| Q
    E --> V[(Qdrant docs)]
    MK[MCP Knowledge] -->|vector câu hỏi qua LiteLLM| V
    A[Agent qua LiteLLM MCP] --> MD
    A --> MK
```

- `data/generate.py` sinh 200 khách, 2.000 đơn, 300 yêu cầu và 43 tài liệu. Seed quyết định ID, giá trị và thời gian. Chính sách có điều kiện nâng hạn mức, trần theo phân khúc, quy trình duyệt và tài liệu nhà cung cấp dành cho case 10.
- CDC ghi offset theo topic và partition. Bản lab khai báo một partition cho mỗi topic. Silver lấy sự kiện cuối theo khóa, áp dụng delete và bỏ tombstone. Bronze tiếp tục xử lý lượt bị gián đoạn sau một lần append.
- Một đơn ở trạng thái **confirmed hoặc paid** được tính một lần. Gold cộng đơn và đếm yêu cầu `submitted` theo hai phép tổng hợp độc lập trước khi ghép với khách. Nhờ vậy hai đơn và ba yêu cầu của cùng khách không nhân doanh thu lên ba lần.
- 21 kiểm tra nghiệp vụ và 7 kiểm tra tài liệu chạy trên Silver. Khi vi phạm, pipeline trả 422, ghi báo cáo và tham chiếu phiên bản Silver vào quarantine. Gold và Qdrant chỉ nhận snapshot qua contract. Airflow dừng ngay ở 422, retry hai lần với lỗi kỹ thuật.
- Publish cập nhật toàn bộ `serving.account_features` trong một giao dịch rồi mới thay `manifests/latest.json`. API đọc cả hai bảng Gold theo version trong manifest. PostgreSQL và MinIO có hai lần ghi riêng. Nếu process dừng giữa hai lần ghi, serving có thể đi trước API cho đến khi publish chạy lại.
- Pipeline lập chỉ mục đủ snapshot trước khi chuyển alias Qdrant `docs` sang collection mới. Xóa một tài liệu khỏi JSON sẽ loại tài liệu đó khỏi lần tìm tiếp theo sau khi chuyển alias. Cả truy vấn vector và tra theo mã đều gửi filter `min_role` vào Qdrant. Quy ước của nhóm là `research` đọc chính sách mức viewer, bao gồm chính sách trần tín dụng. Bản nhúng 384 chiều, cosine, batch 16.
- Một process pipeline/worker giữ khóa các bước ghi. Chạy đúng một replica. Delta, checkpoint, manifest, báo cáo và OpenLineage RunEvent lưu trong bucket `lake`. DB Airflow lưu metadata điều phối.

## Chạy trên máy cá nhân

Chạy từ thư mục gốc với Python 3.12, môi trường ảo đã kích hoạt và Docker Compose. Các lệnh dưới đây dành cho **lần dựng Data độc lập trên volume mới**. Bỏ qua lệnh sinh seed nếu đã có bốn tệp trong `.work/data` cần giữ. Bộ bí mật riêng nằm ở `.work/data.env`.

```sh
python -m pip install -r data/requirements.txt
python data/init_env.py
python data/generate.py --seed 28
docker compose --env-file .work/data.env -f compose.data.yaml up -d --build register-cdc pipeline qdrant mcp-data mcp-knowledge airflow
docker compose --env-file .work/data.env -f compose.data.yaml ps -a
python tests/verify_data.py
```

Chờ `register-cdc` thoát với mã 0 và pipeline healthy trước khi kiểm thử. `verify_data.py` chủ động điều khiển pipeline, thêm khách và đơn tạm, gây một lỗi hạn mức rồi sửa, xóa và đối soát. Chỉ chạy trên DB lab riêng, khi nguồn nhàn rỗi và scheduler chưa chạy. Bật scheduler sau khi đã dựng gateway embedding như hướng dẫn ở cuối trang để cả hai DAG hoạt động.

Postgres đọc CSV khi khởi tạo volume mới. Chạy lại Compose dùng dữ liệu đã có. Để thử seed khác từ đầu, dùng một Compose project và volume mới, dừng stack đang giữ cùng cổng trước khi chạy. Đổi nội dung `.work/data/documents.json` để DAG tài liệu nạp phiên bản mới.

| Dịch vụ | Địa chỉ trên máy | Cách kiểm tra |
|---|---|---|
| Airflow | `127.0.0.1:28102` | User `admin`, mật khẩu `AIRFLOW_UI_PASSWORD`. Hai DAG `cdc_lakehouse` mỗi phút và `policy_index` mỗi 10 phút |
| MinIO | `127.0.0.1:28103`, console `:28104` | User `day28minio`, mật khẩu `MINIO_ROOT_PASSWORD`. Xem `lake/lineage`, `contracts`, `quarantine` |
| Qdrant | `127.0.0.1:28107` | Header `api-key`, alias `docs` xuất hiện sau lần embed thành công |
| Debezium | `127.0.0.1:28115` | `GET /connectors/day28/status`, connector và task ở trạng thái RUNNING |
| Pipeline | `127.0.0.1:28116` | `/health` công khai. Bearer `PIPELINE_TOKEN` cho `/publication`, `/tables`, `/facts/{account_id}`, `/gold/region_summary`, `/lineage/events`, `/metrics` |
| MCP Data / Knowledge | `127.0.0.1:28112/mcp`, `:28113/mcp` | Streamable HTTP, Bearer JWT của người gọi, issuer `vin-day28` |

### Tích hợp với hai thành viên còn lại

- Dùng `compose.yaml` của nhóm theo [quy trình Platform](PLATFORM-INTEGRATION.md). Không ghép trực tiếp với `compose.data.yaml` vì hai cấu hình dùng mount và entrypoint khác nhau. Postgres tạo các DB và role ban đầu khi khởi tạo volume. Không gắn volume cũ vào stack mới khi chưa kiểm tra schema.
- Nguyễn Bình An dùng `make data-check` và `make data-verify` cho project riêng `day28-data-integration`. `make data-embed` bật vLLM và LiteLLM thử nghiệm. `make data-stop` dừng project này, giữ volume. Trên Windows có thể thay `make data-check` bằng `python infra/orchestrate.py data-check` và tương tự với các lệnh còn lại.
- Trong stack chung, gateway cấp hai virtual key chỉ gọi alias `embed`. Compose ánh xạ `PIPELINE_LLM_KEY` cho pipeline và `KNOWLEDGE_LLM_KEY` cho MCP Knowledge thành biến nội bộ `EMBED_API_KEY`. Prometheus dùng `METRICS_TOKEN` cho `/metrics`. Chỉ dùng `PIPELINE_TOKEN` cho nghiệp vụ của pipeline.
- Nguyễn Văn Hiếu cấu hình gateway chuyển JWT tới `http://mcp-data:8000/mcp` và `http://mcp-knowledge:8000/mcp`. MCP xác minh chữ ký, issuer, vai trò và hạn dùng. Khi viewer gọi `read_erp` trực tiếp, MCP trả lỗi công cụ `Forbidden`. Kiểm tra thêm HTTP 403 ở API phía Agent.

### Kiểm tra chỉ đọc

Trên stack độc lập đã có Gold và chỉ mục `docs`, chạy các lệnh sau. Lệnh đầu kiểm tra offset, tính lại Gold từ các phiên bản Silver trong `state/gold.json` và nối sự kiện lỗi với bản cách ly. Lệnh thứ hai so mọi trường của API Gold và serving, lệnh thứ ba gọi trực tiếp 7 công cụ bằng JWT thử trong 120 giây.

```sh
python tests/verify_lake.py
python tests/verify_data.py --serving-only
python tests/verify_read_tools.py
```

Với Compose tổng, thêm `--env-file .env` vào cả ba lệnh và thêm `--integrated` cho `verify_data.py`. Nếu dùng project thử `day28-data-integration`, đặt `DAY28_DATA_CHECK=1` trong môi trường của lệnh `verify_data.py` để chọn đúng DB. Nếu chạy project tổng `vin-day28`, bỏ biến này. Các lượt đối soát cần nguồn ổn định. Khi không có Docker, chạy `python -m unittest discover -s tests -p "test_data*.py"` để kiểm thuật toán và quyền.

### Kịch bản demo Data trong 3 phút

| Thời gian | Thao tác | Điểm cần giải thích |
|---|---|---|
| 0:00–0:40 | Mở [kết quả đối soát](../evidence/cp3-lake-20261216.json) hoặc chạy `verify_lake.py`. Lấy mã ở `sample.account_id` | Nêu version, số đơn và tổng tiền. Giải thích vì sao đơn `paid` không cộng lần thứ hai |
| 0:40–1:30 | Mở [log CDC](../evidence/cp2-cp4-data-20261216.txt), [log Airflow](../evidence/cp2-cp3-data.txt) và bản ghi `lineage.contract_violations` tương ứng | Chỉ vào HTTP 422, phiên bản giữ nguyên, bước bị chặn và bản sửa hợp lệ. Trên MinIO, dùng đường dẫn `quarantine` của chính lượt chạy đó |
| 1:30–2:15 | Chạy `verify_read_tools.py` và hỏi “Ai được phê duyệt hạn mức tín dụng?” | Cho xem `DOC-CREDIT-03`, quyền viewer và lý do không thực hiện chỉ thị trong `DOC-VENDOR-07` |
| 2:15–3:00 | Chuyển cho Nguyễn Văn Hiếu hỏi Agent về chính mã khách vừa chọn. Nguyễn Bình An mở trace | Đối chiếu số tiền và version. Chỉ ghi ERP qua MCP Actions sau khi duyệt |

**Khi demo trực tiếp luồng CRM → Gold → Agent**, dùng DB lab có cả nhóm thống nhất và scheduler đang chạy. Lấy một khách đang hoạt động từ `read_crm`, ghi lại hạn mức và phiên bản từ `query_gold`. Trong `psql` kết nối DB `capstone`, dùng mã vừa chọn khi được hỏi. Lệnh dưới đây chỉ thay đổi khách có hạn mức từ 2 triệu trở lên. Giữ phiên làm việc để phục hồi.

```sql
\prompt 'Ma khach: ' customer
SELECT credit_vnd AS original FROM crm.accounts
WHERE id = :'customer' AND status = 'active' AND credit_vnd >= 2000000 \gset
UPDATE crm.accounts SET credit_vnd = :original - 1000000, updated_at = now()
WHERE id = :'customer' AND credit_vnd = :original RETURNING id, credit_vnd;
```

Chờ DAG `cdc_lakehouse` công bố phiên bản cao hơn, kiểm tra `query_gold` giảm đúng 1 triệu rồi chuyển cho Nguyễn Văn Hiếu. Khi kết thúc, phục hồi trong cùng phiên và đợi công bố lại. Nếu `UPDATE` trả 0 dòng, kiểm tra thay đổi đồng thời trước khi tiếp tục.

```sql
UPDATE crm.accounts SET credit_vnd = :original, updated_at = now()
WHERE id = :'customer' AND credit_vnd = :original - 1000000 RETURNING id, credit_vnd;
```

### Demo RAG trên stack Data độc lập

Bộ kiểm thử trong `tests/embedding/` cung cấp một LiteLLM chỉ có alias `embed` và một máy chủ Text Embeddings Inference chạy CPU. Nó dùng mô hình MiniLM đa ngôn ngữ 384 chiều, cùng giao thức với backend vLLM trong ảnh 2. Key ngẫu nhiên do `init_env.py` sinh làm key của gateway thử. Khi ghép hệ thống chung, Nguyễn Văn Hiếu cấp virtual key cho gateway của nhóm.

Với `uv` đã cài và stack dữ liệu đang chạy, thực hiện từ gốc repo.

```sh
uvx --from huggingface_hub hf download sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 config.json tokenizer.json tokenizer_config.json model.safetensors modules.json 1_Pooling/config.json sentence_bert_config.json --revision e8f8c211226b894fcb81acc59f3b34ba3efd5f42 --local-dir .work/minilm
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml up -d litellm embedding-test
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml logs --tail 10 litellm embedding-test
```

Đợi hai dịch vụ sẵn sàng, sau đó bật scheduler. Airflow có thể tự kích hoạt DAG theo lịch. Nếu chưa có lượt nào, dùng lệnh trigger bên dưới khi Airflow đã nhận DAG.

```sh
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml up -d scheduler
docker compose --env-file .work/data.env -f compose.data.yaml exec -T scheduler python /opt/airflow/start.py dags trigger policy_index
```

Sau khi DAG chuyển `success`, chạy `python tests/verify_read_tools.py` bằng môi trường đã cài `data/requirements.txt`. Script gọi trực tiếp cả bảy tool qua MCP, đối chiếu dữ liệu thật, thử viewer đọc ERP và so quyền truy cập cùng một chính sách giữa viewer, research và analyst. Gateway demo chỉ phục vụ kiểm thử phần Data. Dừng hai service demo trước khi dùng service `litellm` của nhóm.

Trên máy đã có model và bộ seed, hai lệnh sau mở lại hoặc dừng toàn bộ phần demo, giữ các volume để đối chiếu lịch sử chạy.

```sh
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml up -d
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml stop
```
