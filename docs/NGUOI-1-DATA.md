# Người 1 · Data Engineering

> Cập nhật tích hợp ngày 15/12/2026. Xem [PLATFORM-INTEGRATION.md](PLATFORM-INTEGRATION.md) cho cấu hình tổng. Compose Data độc lập dùng project vin-day28-data-dev. Giữ nguyên volume cũ để đối chiếu trước khi chuyển môi trường.

Người 1 chịu trách nhiệm từ dữ liệu nguồn đến số liệu và trích dẫn mà agent có thể đọc. Trong sơ đồ tổng thể, đó là mặt phẳng dữ liệu và hai server `mcp-data`, `mcp-knowledge`. Phân công này gom được các lỗi khó đối soát về một đầu mối, chẳng hạn doanh thu đúng số nhưng sai phiên bản, hoặc tài liệu đúng chủ đề nhưng vượt quyền.

| Phần việc | Người thực hiện | Điểm bàn giao |
|---|---|---|
| Seed, schema CRM/ERP/serving, quyền DB, CDC, hai DAG, hợp đồng, quarantine, lineage, kho vector và hai MCP đọc | Người 1 | API, quyền, bằng chứng replay/delete/contract, số liệu Gold tại phiên bản công bố |
| LiteLLM, alias `embed`, máy chủ embedding, virtual key, cấp JWT, agent, nghiên cứu A2A, duyệt và ghi ERP | Người 2 | Chuyển tiếp JWT đến hai MCP. Chỉ `mcp-actions` nhận tài khoản DB `agent_app` để ghi yêu cầu |
| Compose toàn hệ thống, mạng/volume, Makefile, secret, scrape, dashboard, test chấp nhận, báo cáo | Người 3 | Ghép Compose dữ liệu, chạy kiểm chứng từ volume mới, đối chiếu số agent với API và Silver |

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

Chạy từ thư mục gốc với Python 3.11+ và Docker Compose. Các lệnh sau dựng phần dữ liệu bằng bộ bí mật riêng tại `.work/data.env`.

```sh
python data/init_env.py
python data/generate.py --seed 28
docker compose --env-file .work/data.env -f compose.data.yaml up -d --build
docker compose --env-file .work/data.env -f compose.data.yaml ps -a
python tests/verify_data.py
```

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

1. Người 3 ghép `compose.data.yaml` với các service còn lại trong cùng project `vin-day28`. Có thể dùng nhiều đối số `-f` từ thư mục gốc. Dùng chung một bộ secret với file Compose tổng. Trước lần khởi động Postgres đầu tiên, mount thêm script khởi tạo các DB `agent`, `litellm`, `langfuse` của các dịch vụ tương ứng.
2. Người 2 nối `litellm` vào `core-net` và `agents-net`, cấu hình alias embedding `embed` ở `http://litellm:4000/v1/embeddings`. Cấp virtual key cho alias này, đặt vào `EMBED_API_KEY`. Recreate `pipeline` và `mcp-knowledge` sau khi cấp key. Luồng CRM/ERP chạy độc lập trong lúc chờ gateway. Bước `docs_embed` và tra cứu ngữ nghĩa cần gateway hoạt động.
3. Gateway đăng ký `http://mcp-data:8000/mcp` và `http://mcp-knowledge:8000/mcp`, chuyển JWT người dùng thành header `Authorization` ở server đích. Hai MCP tự xác minh chữ ký, issuer, role và hạn dùng. Viewer gọi `read_erp` nhận MCP tool error `Forbidden`. Người 2 ánh xạ từ chối đến HTTP 403 ở `/tools/call`.
4. Người 3 scrape pipeline trên `pipeline:8000/metrics` với bearer pipeline. Hai MCP tại cổng nội bộ 8000 nhận JWT hợp lệ cho metrics. Nhịp kiểm tra nguồn lấy từ `day28_pipeline_steps_total{step="bronze",outcome="ok"}`.
5. Kiểm thử bàn giao bằng tài khoản sinh theo seed. So `read_crm` với CRM, `query_gold` với Silver/serving, tìm chính sách trần tín dụng bằng tiếng Việt và đối chiếu `doc_id`. Dùng cùng một tài liệu `min_role=analyst` để kiểm tra analyst đọc được và viewer nhận `document: null`. Đối chiếu cả thử nghiệm sửa, xóa và chặn hợp đồng ở CP3.

### Kiểm thử

Bằng chứng từ lượt chạy trên Docker Desktop nằm trong [nhật ký CDC và Airflow](../evidence/cp2-cp3-data.txt) và [nhật ký Qdrant, LiteLLM và hai MCP](../evidence/cp3-cp4-read-tools.txt). Đây là các checkpoint thuộc phạm vi Người 1. Bộ 10 case hội thoại trong `tests/ACCEPTANCE.md` cần stack tích hợp của cả nhóm.

`python tests/verify_data.py` chạy trên nguồn lab đang nhàn rỗi. Script tạo một khách và một đơn dành riêng cho lượt kiểm, chủ động chạy pipeline, đối chiếu serving, thử vượt trần rồi sửa và xóa khách thử. Có thể truyền `--env-file .env` khi ghép stack. Để kiểm tra riêng thuật toán, MCP/JWT và trường hợp bất thường khi chưa có Docker, cài `data/requirements.txt` vào môi trường Python 3.12 rồi chạy `python tests/test_data.py`.

Đối với nhánh tài liệu, sửa JSON, trigger `policy_index`, theo dõi `docs_contract` và `docs_embed`, rồi gọi `search_documents` qua gateway với một JWT viewer. Kết quả hợp lệ phải nêu được mã tài liệu và số liệu xuất hiện trong nội dung thật. Đây là bước kiểm chung với Người 2 trước khi chạy bộ 10 case của toàn nhóm.

### Demo RAG khi Người 2 đang xây gateway

Bộ kiểm thử trong `tests/embedding/` cung cấp một LiteLLM chỉ có alias `embed` và một máy chủ Text Embeddings Inference chạy CPU. Nó dùng mô hình MiniLM đa ngôn ngữ 384 chiều, cùng giao thức với backend vLLM trong ảnh 2. Key ngẫu nhiên do `init_env.py` sinh làm key của gateway thử. Khi ghép hệ thống chung, Người 2 cấp virtual key cho gateway của nhóm.

Với `uv` đã cài và stack dữ liệu đang chạy, thực hiện từ gốc repo.

```sh
uvx --from huggingface_hub hf download sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 config.json tokenizer.json tokenizer_config.json model.safetensors modules.json 1_Pooling/config.json sentence_bert_config.json --revision e8f8c211226b894fcb81acc59f3b34ba3efd5f42 --local-dir .work/minilm
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml up -d litellm embedding-test
docker compose --env-file .work/data.env -f compose.data.yaml exec -T scheduler python /opt/airflow/start.py dags trigger policy_index
```

Sau khi DAG chuyển `success`, chạy `python tests/verify_read_tools.py` bằng môi trường đã cài `data/requirements.txt`. Script gọi trực tiếp cả bảy tool qua MCP, đối chiếu dữ liệu thật, thử viewer đọc ERP và so quyền truy cập cùng một chính sách giữa viewer, research và analyst. Gateway demo chỉ phục vụ kiểm thử phần Data. Dừng hai service demo trước khi dùng service `litellm` của nhóm.

Trên máy đã có model và bộ seed, hai lệnh sau mở lại hoặc dừng toàn bộ phần demo, giữ các volume để đối chiếu lịch sử chạy.

```sh
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml up -d
docker compose --env-file .work/data.env -f compose.data.yaml -f tests/embedding/compose.yaml stop
```
