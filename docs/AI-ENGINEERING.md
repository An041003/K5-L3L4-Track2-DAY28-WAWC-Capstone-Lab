# Nguyễn Văn Hiếu · AI Engineering

> Tích hợp ngày 16/12/2026: dùng `make up` tại repo gốc cho Compose chung. Profile `DAY28_LOW_MEMORY=1` đã kiểm chứng với TEI CPU trên máy T1200; mặc định vẫn là vLLM. `services/start_ollama.ps1` mặc định lưu model dưới `.work/ollama-models`, giải quyết junction Windows và tự chọn backend Ollama; thêm `-Vulkan` khi cần profile Vulkan. Đường E: và Compose dev bên dưới là hướng dẫn lịch sử trên máy Hiếu. Kết quả chung nằm trong [báo cáo nhóm](../submission/REPORT.md).


Agent và Research gọi alias `llm` qua LiteLLM. Cấu hình phát triển mặc định dùng Ollama trên Windows với `qwen3:4b-instruct-2507-q4_K_M` (không thinking; giữ `qwen3:4b` Thinking-2507 trong `E:\OllamaModels` để rollback qua `LLM_MODEL=openai/qwen3:4b`), không có dự phòng trả phí. Alias `embed` dùng MiniLM đa ngôn ngữ 384 chiều. Compose riêng dùng TEI CPU theo bản thử Data. Khi ghép với Platform, dùng máy chủ vLLM của Platform cùng đường dẫn. Không chạy hai gateway cùng lúc.

## Chạy trên Docker Desktop

Mở PowerShell ở thư mục gốc. Khi Ollama chưa chạy, mở một cửa sổ riêng và chạy lệnh sau. Đổi đường dẫn nếu dùng máy khác.

```powershell
./services/start_ollama.ps1 -Ollama E:\OllamaDay28\ollama.exe -Models E:\OllamaModels
```

Trong cửa sổ thứ hai, chạy `ollama pull qwen3:4b-instruct-2507-q4_K_M` nếu chưa có model (giữ `qwen3:4b` để rollback khi cần). Kiểm tra `ollama list` và sau lượt chat đầu kiểm tra context 32768 bằng `ollama ps`. Chỉ một request chạy cùng lúc. Dùng PowerShell mới nếu PATH chưa cập nhật.

Chuẩn bị từ volume mới trong project riêng. Script SQL chạy lần đầu, không tự nâng cấp volume đã có. Dừng stack khác đang giữ cùng cổng. Lệnh tải MiniLM cần uv và Internet.

```powershell
python data/init_env.py
python data/generate.py --seed 28
python services/init_agent.py
uvx --from huggingface_hub hf download sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 config.json tokenizer.json tokenizer_config.json model.safetensors modules.json 1_Pooling/config.json sentence_bert_config.json --revision e8f8c211226b894fcb81acc59f3b34ba3efd5f42 --local-dir .work/minilm
$stack = @('-p','day28-agent-dev','--env-file','.work/data.env','--env-file','.work/agent.env','-f','compose.data.yaml','-f','compose.agent.yaml')
docker pull python:3.12.10-slim
docker compose @stack build pipeline mcp-actions agent-api research-agent sandbox-runner
docker compose @stack up -d --wait postgres mcp-data mcp-actions mcp-knowledge litellm
python services/init_agent.py --keys
docker compose @stack up -d --wait agent-api research-agent sandbox-runner
python tests/verify_agent.py
```

Các bước trên dành cho CRM và kiểm thử duyệt. Để tra Gold và tài liệu, chạy thêm `docker compose @stack up -d vllm-embedding pipeline airflow scheduler register-cdc` và kiểm tra hai DAG trong [hướng dẫn Data](DATA-ENGINEERING.md). Dùng `docker compose @stack stop` để dừng mà vẫn giữ dữ liệu. Docker 7,8 GiB có thể thiếu RAM khi chạy tất cả cùng lúc.

Đăng nhập bằng `POST http://127.0.0.1:28101/auth/login` với username analyst hoặc viewer và mật khẩu tương ứng trong `.work/agent.env`. Dùng Bearer JWT cho các lệnh tiếp theo theo [hợp đồng](API-SPEC.md). Không ghi token vào bằng chứng.

## Khi tải image LiteLLM từ GHCR bị treo trên Windows

Có thể chạy đúng LiteLLM 1.111.0 bằng Python 3.12 trên máy chủ. Mô hình vẫn là Qwen local. Cần uv, Node.js, npm và PowerShell 7. Dùng các bước chuẩn bị dữ liệu, môi trường và build ở trên đến trước lệnh up. Chỉ dùng DB litellm riêng cho lab. Các lệnh sau thay thế phần khởi động gateway bằng Docker.

```powershell
$stack += @('-f','compose.agent-host.yaml')
docker compose @stack up -d --wait postgres mcp-data mcp-knowledge mcp-actions sandbox-runner
./services/litellm/setup_local.ps1
$env:Path = "$PWD/.work/litevenv/Scripts;$env:Path"
.work/litevenv/Scripts/python -X utf8 services/litellm/start_local.py
```

Giữ cửa sổ này mở. Ở cửa sổ khác, khai báo lại $stack gồm cả compose.agent-host.yaml. Cổng 25432 chỉ mở trên loopback. Cảnh báo 401 lúc LiteLLM tự khám phá MCP chưa có JWT là dự kiến. Kiểm tra các request có JWT sau khi tạo khóa.

```powershell
python services/init_agent.py --keys
docker compose @stack up -d --wait agent-api research-agent
python tests/verify_agent.py
```

Thêm `--write-test` để kiểm tra từ chối, duyệt và gửi lại trên DB thử. Mỗi lần chạy thành công thêm một dòng ERP. Để chạy RAG cần khởi động vllm-embedding ở cổng 28109 và nạp Qdrant qua pipeline Data. Dừng gateway bằng Ctrl+C trước khi chuyển lại sang image Docker.

Nếu không tải được image TEI, có thể chạy cùng MiniLM từ thư mục .work/minilm trên CPU ở cổng 28109 (hoặc đặt `EMBED_PORT=28119` và `EMBED_URL=http://127.0.0.1:28119/v1` cho `start_local.py` khi chạy cùng Langfuse trên cổng 28109). Chỉ bật một máy chủ embedding. Nạp lại chỉ mục khi thay đổi cách mã hóa.

```powershell
uv venv .work/embedvenv --python 3.11
uv pip install --python .work/embedvenv/Scripts/python.exe torch==2.5.1 transformers==4.51.3 numpy==1.26.4 fastapi==0.168.1 uvicorn==0.57.0
.work/embedvenv/Scripts/python services/litellm/embed_local.py
```

Với `qwen3:4b` bản Thinking-2507 trên máy local, `compose.agent-host.yaml` đặt mặc định `LLM_REASONING_EFFORT=low` để giảm thời gian suy luận khi gọi công cụ qua LangChain (`LLM_TIMEOUT_SECONDS` mặc định 180 giây). `compose.agent.yaml` cũng hỗ trợ truyền `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` (tùy chọn) vào `agent-api`.

## Quyền và trạng thái

- Chỉ Agent API giữ quyền truy cập checkpoint qua agent_state. Khóa luồng ghép sub và thread_id. Chạy một worker vì khóa đồng thời nằm trong process.
- Truy vấn hạn mức hiện tại của một khách lấy trực tiếp read_crm qua MCP gateway để tránh lấy nhầm số tiền của yêu cầu ERP. Số liệu doanh thu đi cùng phiên bản từ query_gold. Truy vấn chính sách có trích dẫn từ MCP Knowledge. Với tính tổng khoảng số nguyên, đếm nguyên tố và kiểm tra kết nối, Agent tạo mã Python theo mẫu từ tham số đầu vào, chạy trong sandbox rồi trả stdout hoặc lỗi. Các câu hỏi mở dùng LangChain create_agent, lịch sử gần nhất và công cụ được kiểm quyền.
- Đề xuất cần mã khách, số tiền và lý do rõ ràng. LangGraph interrupt trước khi ghi. Cùng analyst hoặc admin sở hữu thread có thể duyệt qua một bước riêng. Viewer bị từ chối. Không cho ghi qua /tools/call. MCP Actions xác thực lại JWT và dùng ràng buộc UNIQUE của Postgres. Theo hợp đồng CP4, analyst gọi trực tiếp MCP Actions có quyền ghi, nên giới hạn truy cập cổng này trong môi trường lab.
- Research dùng A2A message/send, bearer A2A_TOKEN và JWT research 120 giây để tra tài liệu. Bộ lọc chỉ thị là heuristic. Công cụ ghi không nằm trong danh sách cấp cho LLM.
- Khi ghép Platform, dùng các Dockerfile trong services, bỏ 20-agent.sql nếu Platform đã tạo DB. Cấp riêng các key Agent, Research, embed và ánh xạ EMBED_API_KEY cho hai service Data. Đặt `LLM_MODEL=openai/qwen3:4b-instruct-2507-q4_K_M` (rollback: `openai/qwen3:4b`), `LLM_API_BASE=http://host.docker.internal:11434/v1`, `LLM_API_KEY=ollama` trong `.llm.env` của LiteLLM. Giá trị ollama chỉ là chuỗi nội bộ. Compose phát triển đã dùng sandbox-runner của Platform với Docker socket trên mạng nội bộ. Chỉ chạy trên máy lab riêng. Cần cấu hình LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY cùng mạng quan sát để kiểm tra trace.

## Kiểm thử

```powershell
uv venv --python 3.12
uv pip install -r services/agent-api/requirements.txt -r services/mcp-actions/requirements.txt -r services/research-agent/requirements.txt pytest
.venv/Scripts/python -m pytest tests/test_agent.py -q
```

Ba test Postgres chỉ chạy khi có TEST_AGENT_DB và TEST_ACTION_DB trỏ tới DB thử riêng có schema và seed. Test ghi một dòng thật. Test A2A thay hàm tra cứu bằng dữ liệu thử, test duyệt gọi trực tiếp hàm ghi. Kiểm thử tích hợp đầy đủ trên stack phát triển (`day28-agent-dev`) từ môi trường mới không cần thao tác SQL thủ công, dùng template được quản lý trong repo (`services/compose.obs-dev.yaml` có `langfuse-db-init` tự tạo role/DB `langfuse` một lần an toàn, `services/prometheus-dev.yml`):

```powershell
python services/init_agent.py --obs
docker compose -p day28-agent-dev --env-file .work/data.env --env-file .work/agent.env --env-file .work/obs.env -f compose.data.yaml -f compose.agent.yaml -f compose.agent-host.yaml -f services/compose.obs-dev.yaml up -d --wait
.venv/Scripts/python tests/run_acceptance_dev.py
```

Để cấp lại token scrape (ví dụ khi `mcp-token` hết hạn sau 24 giờ), chạy lại `python services/init_agent.py --obs` (thêm `--obs-db` nếu cần khởi tạo lại DB/role `langfuse` từ host qua cổng `25432`) và reload/recreate `prometheus`.

### Bàn giao tích hợp cho Lê Gia Hưng (Data) và Nguyễn Bình An (Platform)

- **Prometheus scrape**: LiteLLM `/metrics/` yêu cầu `Authorization: Bearer <LITELLM_MASTER_KEY>` (khi chạy host-mode dùng `host.docker.internal:28108`). `pipeline /metrics` yêu cầu `Bearer <PIPELINE_TOKEN>`. `mcp-data` và `mcp-knowledge /metrics` yêu cầu `Bearer <JWT>` hợp lệ (`iss="vin-day28"`). Mẫu cấu hình đã kiểm chứng nằm tại `services/prometheus-dev.yml` và `services/compose.obs-dev.yaml`.
- **Sau merge main afbaea2**: Compose tổng và orchestrator đã dùng các đường dẫn Data thực tế, cấp quyền PostgreSQL và mount seed theo cấu hình tích hợp của Nguyễn Bình An. Compose phát triển của Nguyễn Văn Hiếu vẫn là project riêng. Không ghép trực tiếp hai cấu hình vào cùng volume khi chưa đối chiếu mount/entrypoint. Runner phát triển dùng kiểm tra đường dẫn thật từ acceptance chung, không còn monkeypatch Path.is_file.
- **Tài khoản `agent-api` trên Ollama local**: `services/agent-api/main.py` dùng `slim_schema` (mở bọc `anyOf`/`null`, bỏ `title`), nén `get_lineage` (giữ `eventTime`, `eventType`, `job`, `airflow_run_id`, `outputs`), giới hạn `rows` <= 20 và rút gọn JSON hợp lệ theo cấu trúc (`compact_json` <= 4000 ký tự, gắn cờ `truncated` và thông báo cho người dùng khi thiếu dữ liệu), `extra_body={"max_tokens": 2048}`, `recursion_limit=6` và `LLM_REASONING_EFFORT=low` trong `compose.agent-host.yaml`.
  - Với `qwen3:4b` (Thinking-2507): 5 truy vấn biến thể qua `create_agent` mất `71.78s–180.0s` (2/5 PASS, 3/5 FAIL, p95 mẫu `180.0s`).
  - Với `qwen3:4b-instruct-2507-q4_K_M` (mặc định local hiện tại, giữ `qwen3:4b` để rollback): 5 truy vấn biến thể qua `create_agent` đạt **5/5 PASS** trong `11.14s–25.70s` (p95 mẫu `23.81s` nội suy tuyến tính / `25.70s` nearest-rank; Prometheus 5m p95 `28s` cho riêng nhóm câu hỏi mở -> **chưa đạt ngưỡng SLO 20s**). Qua 3/3 lượt acceptance đạt **10/10 PASS** (`a2a_research` 3.7–5.0s), và `day28:latency_p95_5m` trên **tải hỗn hợp** (53,7 chat/5 phút) đạt **16,625s** (<= 20s). Rollback về bản Thinking-2507 bằng `LLM_MODEL=openai/qwen3:4b`.


### Kiểm tra chất lượng bổ sung

- Kết quả công cụ dài được rút gọn trên bản sao riêng, giảm nội dung dài trước khi bỏ nguồn. JSON luôn hợp lệ trong ngân sách 4000 ký tự, có cờ truncated. Không dùng dữ liệu đã rút gọn để khẳng định kết quả đầy đủ.
- Model không có câu trả lời hữu hình hoặc vượt số bước xử lý trả HTTP 502 và được tính là lỗi. Timeout trả HTTP 504. Các trường hợp này không được tính là chat thành công trong availability.
- Test hồi quy kiểm tra tài liệu dài vẫn giữ doc_id, chuỗi cần escape không vượt ngân sách, không thay đổi payload gốc, kết quả rỗng và vượt giới hạn bước.


### Profile GPU trên laptop đã kiểm chứng ngày 16/12/2026

Model Qwen Instruct gốc vẫn được giữ nguyên. Profile sau dùng chung trọng số, template và context 32768, chỉ đặt num_gpu=99 để yêu cầu offload toàn bộ các lớp lên GPU. Trên RTX 2050 của máy thử, Ollama tự chọn 71% GPU ở cấu hình mặc định. Profile đo được 100% GPU. Không cần tải lại trọng số hoặc thay prompt nghiệp vụ.

Đây là lựa chọn cho máy có đủ VRAM, cần đo lại trên GPU khác. Nếu gặp thiếu bộ nhớ, quay lại model gốc. Khi model chưa được nạp, bước load mất khoảng 9–10 giây, nên nạp model trước khi nhận lưu lượng và ghi rõ đo cold/warm. start_ollama.ps1 đặt keep-alive 30 phút cho các lần khởi động Ollama bằng script.

```powershell
./services/prepare_qwen_gpu.ps1 -Ollama E:/OllamaDay28/ollama.exe -Warmup
$env:LLM_MODEL = 'openai/day28-qwen3:4b-instruct-gpu'
$env:EMBED_URL = 'http://127.0.0.1:28119/v1'
# Dùng cùng biến Langfuse và môi trường đã chuẩn bị ở trên.
.work/litevenv/Scripts/python services/litellm/start_local.py
```

Gateway cũng đọc LLM_MODEL từ .work/agent.env khi biến môi trường chưa được đặt. Biến môi trường có ưu tiên cao hơn. Rollback bằng LLM_MODEL=openai/qwen3:4b-instruct-2507-q4_K_M, rồi khởi động lại gateway. Không chạy hai gateway cùng cổng.

Đo độ trễ với câu hỏi mở, kiểm dữ liệu qua công cụ và giữ nguyên ngưỡng 20 giây

```powershell
.venv/Scripts/python tests/benchmark_agent_latency.py --rounds 3
```

Bộ đo tạo thread mới cho mỗi chat, không cache câu trả lời, chạy 5 loại câu hỏi mỗi lượt và lấy p95 từ Prometheus sau scrape. Mỗi ca phải trả đúng tool và khớp dữ liệu đọc độc lập. Báo cáo JSON lưu thời điểm, từng ca, p95 mẫu, p95 cửa sổ 5 phút và số chat trong cửa sổ. Không reset histogram hoặc trộn acceptance vào lượt đo.

Dependencies gateway được ghim trong services/litellm/requirements-local.txt. OpenTelemetry 1.46.1 đã làm callback LiteLLM 1.111.0 lỗi import ConsoleLogExporter. SDK/exporter 1.38.0 đã được thử với trace GENERATION và TOOL trên Langfuse.


Kết quả ngày 16/12/2026 trên profile GPU, model đã nạp trước, một request LLM tại một thời điểm

- 15/15 câu hỏi mở qua create_agent đạt kiểm tra dữ liệu/tool. Client p95 nội suy 16,31 giây, tối đa 16,41 giây.
- Prometheus p95 cửa sổ 5 phút 18,75 giây, chat increase 15,518; 10/10 scrape target UP. Ngưỡng vẫn là 20 giây, histogram không reset và không trộn acceptance vào phép đo này.
- Ba lượt acceptance hợp lệ đạt 10/10, mỗi lượt 12/12 session trace và secret scan PASS.
- Một lượt acceptance khác bị nhiễu do unit test PostgreSQL được chạy đồng thời, làm thay đổi tổng số dòng ERP. Đã giữ bằng chứng lỗi và chạy lại tuần tự. Không chạy unit test ghi DB cùng acceptance.
- Kết quả này áp dụng cho workload đã đo trên máy thử. Cold load và nhiều người dùng đồng thời phải được đo riêng, không suy rộng kết quả warm/sequential thành bảo đảm mọi tải đều dưới 20 giây.

Bằng chứng nằm trong evidence/agent-latency-20261215T170613Z.json, evidence/agent-gpu-profile.json và các acceptance JSON mới ghi trong evidence/agent-local.txt.

### Phạm vi chốt bàn giao ngày 16/12/2026

Nguyễn Văn Hiếu bàn giao LiteLLM/JWT/RBAC, Agent API với LangChain/LangGraph, MCP Actions, A2A Research, memory/HITL/idempotency và guardrails. Phần tích hợp dùng các dịch vụ Data và sandbox của nhóm; quản lý ổ đĩa Docker và nghiệm thu Compose chung thuộc Platform.

Đã thử `make up` nguyên bản từ bản chụp commit `ccfcddc`, project `day28-full-20261216`, với volume mới riêng. Core và các dịch vụ quan sát khởi động được; lượt tải image vLLM bị chặn khi ổ D chứa Docker chỉ còn khoảng 17 MB. `make up` chưa hoàn tất và `make test` chung chưa chạy. Không dùng kết quả acceptance của stack phát triển để tuyên bố đạt tiêu chí 22 container từ máy trống.

Dữ liệu Docker được chuyển sang `E:/DockerData/DockerDesktopWSL`; bản sao VHDX đã đối chiếu SHA-256 trước khi khởi động. Đã kiểm tra đủ 44 volume cũ, số dòng trước khi chạy lại acceptance vẫn là 200 accounts / 2000 orders / 335 credit_requests. Stack cũ `day28-agent-dev` được khôi phục đủ 20 container healthy. Volume thử nghiệm được giữ và container thử nghiệm đã dừng.

Trên máy này, junction `C:/Users/hieu/AppData/Local/Docker` có lỗi sẵn. Có thể khởi động Docker bằng `E:/DockerLocal/Start-Docker.ps1`, dùng `LOCALAPPDATA=E:/DockerLocal` trong phiên PowerShell đó. Đây là cấu hình riêng của máy thử, không phải bước bắt buộc khi cài trên máy khác.

Platform tiếp nhận lượt chạy `make up`/`make test` trên volume mới, kiểm tra ngân sách RAM của Compose đầy đủ (máy thử đang cấp WSL 8 GB; hướng dẫn dự án yêu cầu tối thiểu 12 GB). Nguyễn Văn Hiếu giữ kết quả chức năng và hiệu năng đã đo trên stack phát triển; giới hạn warm/sequential ở trên vẫn áp dụng.

Kiểm tra bàn giao sau khôi phục: `ruff` sạch, Platform 14/14, Agent/Gateway 13/13 (hai database tạm được khôi phục từ bản sao lưu rồi xóa sau test). Acceptance cuối đạt 10/10, trace 12/12, secret scan PASS, bằng chứng `evidence/acceptance-5e5f72cc147c.json`. Lượt trước đó `acceptance-3d96a39705b9.json` có chức năng 10/10 nhưng trace 0/12, được giữ lại: Langfuse bind một địa chỉ trên container có hai mạng, làm cổng host không truy cập được. Đã đặt `HOSTNAME=0.0.0.0` riêng cho `langfuse-web` trong template dev và chạy lại nguyên bộ acceptance. Không sửa Compose chung hoặc tăng ngưỡng SLO.
