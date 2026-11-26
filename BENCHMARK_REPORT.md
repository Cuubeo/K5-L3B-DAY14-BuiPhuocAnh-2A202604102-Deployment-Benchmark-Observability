# Benchmark & Observability Report — Day 14

**Họ tên:** Bui Phuoc Anh — 2A202604102
**Ngày chạy:** 2026-11-26
**Môi trường:** Laptop Windows 11 Pro, Intel Core i5-11400H (6 nhân / 12 luồng), 16 GB RAM. Python 3.11.9 (Windows) cho phần develop; Docker Desktop 29.9 (WSL2 backend) cho phần production. Agent và load client chạy chung một máy.

> Nguồn số liệu: `reports/*.json` (develop) và `benchmark-results/*.csv` (production). Mọi con số dưới đây chép từ các file đó.

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < 500 ms | Mock LLM mất khoảng 130–250 ms mỗi call (p50 ≈ 200 ms). 500 ms chừa khoảng 2× headroom cho retrieval và queueing mà người dùng chat vẫn thấy "tức thì". Đặt theo p95 để không bị average che mất phần đuôi. Đây cũng là ngưỡng mặc định của `load_test.py`. |
| Error rate `/ask` | < 2 % | Upstream mock lỗi ngẫu nhiên khoảng 1% (`MOCK_ERROR_RATE=0.01`). SLO 2% tức error budget là 2%, gấp đôi mức nền, để không báo động vì nhiễu. Alert production lỏng hơn (> 5% trong 1 phút) để tránh alert fatigue. |
| Accuracy trên golden dataset | ≥ 85 % (CI), mục tiêu 100 % khi release | 23 câu thì mỗi câu sai trừ 4.3 điểm %. 85% cho phép sai tối đa 3 câu trong PR thử nghiệm. Kèm điều kiện **không regression** từng câu so với baseline, nên ngưỡng tổng không che được câu bị hỏng. |

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

> Lệnh: `python load_test.py --url http://127.0.0.1:8002 --requests 300 --concurrency <c> --out reports/load_v2_c<c>.json`.
> **Vì sao dùng `127.0.0.1` thay cho `localhost`:** trên máy này, `localhost` resolve ra `::1` (IPv6) trước, trong khi uvicorn chỉ nghe IPv4 `0.0.0.0`. Đo bằng socket thì mỗi kết nối mới tới `localhost` mất khoảng 2 000 ms, còn tới `127.0.0.1` chỉ khoảng 0.2 ms. Lần chạy đầu với `localhost`, dù `MOCK_SLOW_RATE=0` vẫn có khoảng 6% request mất 500 ms (bằng đúng số kết nối khởi tạo ban đầu), làm sai lệch p95. Vì vậy mọi số dưới đây là bản chạy lại với `127.0.0.1`.

### 2.1 Concurrency vs latency (agent v2)

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 4.32 | 203.8 | 233.9 | 1709.0 | 1.33 % | ✅ PASS |
| 10 | 38.18 | 195.3 | 234.7 | 1702.5 | 0.33 % | ✅ PASS |
| 50 | 95.63 | 222.5 | 881.9 | 1745.0 | 0.67 % | ❌ FAIL (p95) |
| 100 | 53.06 | 960.1 | 5062.3 | 5275.8 | 1.00 % | ❌ FAIL (p95) |

**Nhận xét:**
- **c = 1 → 10:** RPS tăng gần tuyến tính (4.32 → 38.18, khoảng 8.8×) và p50/p95 gần như không đổi. Mock LLM dùng `asyncio.sleep`, nên một event loop xử lý được nhiều request chờ I/O cùng lúc. Theo định luật Little, RPS ≈ concurrency / latency = 10 / 0.229 s ≈ 44 req/s, khớp với số đo.
- **c = 50:** RPS vẫn tăng (95.63) nhưng **không còn tuyến tính** (lý thuyết 50 / 0.2 s ≈ 250 req/s). p95 vọt lên 881.9 ms, vi phạm SLO. Agent chạy **một process uvicorn duy nhất, một event loop**. Phần CPU của mỗi request (parse JSON, Pydantic, Prometheus, ghi log JSON) chạy tuần tự trên loop đó, nên request phải xếp hàng chờ tới lượt.
- **c = 100:** hệ thống **quá tải**. RPS **giảm** còn 53.06, p50 tăng lên 960 ms, p95 lên khoảng 5 s. Hàng đợi trên event loop dài ra, cộng thêm load client (httpx, cũng là Python) tranh CPU trên cùng máy. Tăng concurrency quá điểm bão hoà chỉ làm latency tăng chứ không tăng throughput.
- Điểm bão hoà của một instance nằm khoảng 50 concurrent / khoảng 95 req/s. Muốn hơn thì phải scale ngang (nhiều worker/instance, xem mục 5), không phải tăng concurrency.
- p99 ở mọi mức đều khoảng 1.7 s. Đây là 3% request "slow" của mock (`MOCK_SLOW_RATE=0.03`, +1500 ms), không phụ thuộc tải.

### 2.2 Tail latency (`--requests 300 --concurrency 20`)

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 193.8 | 232.2 | 240.2 |
| 0.03 (mặc định) | 221.7 | 244.0 | 1692.9 |
| 0.1 | 313.7 | 1674.4 | 1707.2 |

(File: `reports/load_v2_slow_0.json`, `load_v2_slow_0.03.json`, `load_v2_slow_0.1.json`. RPS tương ứng 99.38 / 70.86 / 52.14.)

**Nhận xét:**
- **p99 nhạy nhất.** Chỉ cần 3% request chậm là p99 nhảy từ 240 lên 1693 ms (khoảng 7×), trong khi avg chỉ tăng 14% (193.8 → 221.7) và p95 gần như không đổi (232 → 244), vì 3% < 5% nên p95 chưa chạm vào nhóm chậm.
- Khi tỉ lệ chậm lên **10% (> 5%)**, nhóm chậm lọt vào top 5%, nên **p95 cũng vọt** lên 1674 ms. Avg vẫn chỉ 313.7 ms, nhìn vào vẫn tưởng "ổn".
- Average là trung bình cộng nên các request chậm bị "pha loãng" bởi số đông request nhanh. 10% người dùng phải chờ gần 2 giây mà avg chỉ tăng khoảng 120 ms. **SLO đặt theo average sẽ che giấu đúng những người dùng đang gặp trải nghiệm tệ.** SLO nên đặt theo p95 (trải nghiệm của phần lớn) và theo dõi thêm p99 (phần đuôi). Ngoài ra, average còn tăng khi một ít request cực chậm xuất hiện, nên không phân biệt được "mọi người hơi chậm" với "vài người rất chậm".

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.3 % (1/23) | 91.3 % (21/23) | 100 % (23/23) |
| Avg tokens / câu | 56.9 | 108.7 | 114.0 |
| Tổng cost (USD) | 0.000402 | 0.000756 | 0.000793 |
| Cost / câu đúng (USD) | 0.00040155 | 0.00003599 | 0.00003449 |
| Quality gate | FAIL (`--min-accuracy 0.8`) | PASS (≥ 80%, 0 regression so với v1) | PASS (`--min-accuracy 1.0`, 0 regression so với v2) |

(File: `reports/eval_v1.json`, `reports/eval_v2.json`, `reports/eval_v2_fixed.json`.)

**Những câu v2 trả lời sai ban đầu và cách bạn sửa:**

| ID | Keyword bị thiếu | Bạn đã sửa gì |
|---|---|---|
| security-02 ("JWT khác gì API key trong xác thực?") | `token`, `hết hạn`, `chữ ký` | KB chưa có tài liệu nào chứa keyword `jwt`/`api key`, nên retrieval trả rỗng và agent trả lời chung chung. Thêm entry `(["jwt", "api key", "xác thực"], "API key là chuỗi bí mật cố định, không tự hết hạn. JWT là token có chữ ký số (signature), chứa thông tin user và thời điểm hết hạn (exp); ...")` |
| scaling-03 ("Kubernetes HPA scale dựa trên những chỉ số nào?") | `cpu`, `memory`, `custom metrics` | Thêm entry `(["hpa", "kubernetes", "autoscal"], "Kubernetes HPA (Horizontal Pod Autoscaler) scale số pod dựa trên CPU, memory hoặc custom metrics như RPS hay độ dài hàng đợi.")` |

Chống regression: trước khi thêm, mình grep `golden_dataset.jsonl` và thấy các keyword mới (`jwt`, `api key`, `xác thực`, `hpa`, `kubernetes`, `autoscal`) chỉ xuất hiện trong đúng 2 câu này. Entry được thêm vào **cuối** KB, và `retrieve_context` sort ổn định nên khi hoà điểm thì tài liệu cũ vẫn thắng. Eval cuối báo `Câu được cải thiện: 2`, `Câu bị regression: 0`. Đã sửa ở cả `develop/utils/mock_llm.py` và chép sang `production/utils/mock_llm.py`. Không sửa `golden_dataset.jsonl`.

**Quality gate trong CI:** [`.github/workflows/eval.yml`](.github/workflows/eval.yml) chạy trên mỗi PR đụng tới `benchmark-observability/`. Job bật agent v2 với `MOCK_ERROR_RATE=0`, chạy `run_eval.py --min-accuracy 0.85 --baseline reports/eval_v2_fixed.json`. `run_eval.py` kết thúc bằng `raise SystemExit(0 if gate_ok else 1)`, tức trả exit code 1 khi accuracy dưới ngưỡng **hoặc** có câu regression so với baseline, khiến step fail và job đỏ. Đặt job này làm *required status check* trong branch protection của `main` thì PR không merge được.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:**
- v2 (RAG) tốn **gấp khoảng 1.9× token và cost** (56.9 → 108.7 token/câu, $0.000402 → $0.000756), vì context truy xuất được nhét vào prompt. Latency mỗi call cũng tăng nhẹ, do thêm bước retrieval (khoảng 20 ms) và prompt dài hơn (+0.2 ms/token).
- Nhưng accuracy tăng từ 4.3% lên 91.3%, nên **cost / câu đúng giảm khoảng 11×** ($0.000402 → $0.000036). Tính theo "cost / câu" thì v1 rẻ hơn, nhưng v1 gần như vô dụng, và mỗi câu sai còn có chi phí ẩn (user hỏi lại, mất niềm tin). "Cost / câu đúng" mới phản ánh đúng giá trị nhận được trên mỗi đồng chi ra.
- Sửa KB làm tăng thêm khoảng 5% token (108.7 → 114.0) để lấy 2 câu đúng, và cost/câu đúng vẫn giảm tiếp ($0.0000360 → $0.0000345). Đáng làm.
- Latency p95 của eval (231 ms → 1575 ms ở lần chạy cuối) **không** dùng để so sánh được. 23 mẫu là quá ít, chỉ cần 1 request rơi vào 3% "slow" là p95 nhảy. Latency phải đo bằng load test (mục 2).

---

## 4. Observability stack (production)

Stack bật bằng `docker compose -p k5-day14-observability up -d --build --scale agent=1` trong `06-lab-complete/benchmark-observability/production/`. Unit test alert rules: `promtool test rules /p/alert_rules_test.yml` → `SUCCESS`.

> **Sửa lỗi trong Dockerfile của đề:** lần đầu agent restart liên tục với `ModuleNotFoundError: No module named 'uvicorn'`. User `agent` được tạo với home `/app` (`useradd -d /app`), nên Python tìm user-site ở `/app/.local`, trong khi packages lại copy vào `/home/agent/.local`. Mình thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào `production/Dockerfile`, rebuild, và agent chạy `healthy`.

Trong suốt các thí nghiệm, Locust chạy nền 30 user (`--headless -u 30 -r 5`) để luôn có tải. Ảnh được chụp bằng Chromium headless (Playwright) trên chính stack local này.

### 4.1 Screenshot

- [x] Dashboard Grafana khi đang có tải (Golden Signals: 19.1 req/s, error 1.14%, p95 290.86 ms, 2 instance up): [`screenshots/grafana-dashboard.png`](screenshots/grafana-dashboard.png)
- [x] Một trace chậm trong Jaeger (span `chat mock-llm-small` 1.7 s trên tổng 1.8 s): [`screenshots/jaeger-slow-trace.png`](screenshots/jaeger-slow-trace.png)
- [x] Một trace lỗi trong Jaeger (503, `error.type=upstream_unavailable`, event `exception`): [`screenshots/jaeger-error-trace.png`](screenshots/jaeger-error-trace.png)
- [x] Trang Alerts của Prometheus với 2 alert cùng **firing** (`AgentHighErrorRate` + `AgentHighLatencyP95`, nhóm `agent-slo` ghi `FIRING (2)`): [`screenshots/prometheus-alert-firing.png`](screenshots/prometheus-alert-firing.png)

**Trả lời Exercise 7.4:**
1. **p95 và avg:** trên dashboard (30 user, 19.1 req/s), p95 = 290.86 ms. Với benchmark 100 user (`scale_1_stats.csv`, `POST /ask`), avg = 236.8 ms, p95 = 240 ms, p99 = 1700 ms. avg và p95 sát nhau, nghĩa là phần lớn request đều nhanh (khoảng 190–240 ms). Nhưng p99 gấp khoảng 7 lần p95, nghĩa là có một nhóm nhỏ (khoảng 3% request "slow" của mock) chậm hẳn. Nhìn avg sẽ không thấy nhóm này.
2. **Nginx có chia đều không:** có. Query `sum by (instance)(rate(http_requests_total{route="/ask"}[1m]))` cho 9.618 req/s (172.19.0.4) và 9.636 req/s (172.19.0.8), chênh nhau dưới 0.2%.
3. **Vì sao input tokens/s > output tokens/s:** lúc đo được 1249 input/s so với 652 output/s. Prompt gửi vào LLM gồm system prompt + tài liệu retrieval (v2) + câu hỏi, dài hơn nhiều so với câu trả lời ngắn. RAG làm phình input chứ không làm phình output. (Ở v1 không có retrieval, input giảm còn 696/s.)
4. **`curl http://localhost:8080/metrics`** trả `HTTP/1.1 404 Not Found`. `nginx.conf` có `location = /metrics` chặn đường này từ bên ngoài, vì metrics lộ thông tin nội bộ (route, cost, version). Prometheus scrape thẳng từng agent `:8000` trong mạng Docker nội bộ (DNS service discovery), không đi qua Nginx.

### 4.2 Thí nghiệm "phá hệ thống"

Thời gian đo bằng script poll `GET /api/v1/alerts` mỗi 5 giây, tính từ lúc `docker compose up -d agent` (áp `.env` mới) chạy xong.

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` | `AgentHighErrorRate` (critical), giá trị 22.1% | pending sau 20 s, **firing sau 80 s** (`for: 1m`) | Golden Signals → **Error rate** chuyển đỏ; "Requests/s theo status code" thấy đường 503 tăng |
| B | `MOCK_SLOW_RATE=0.3` (giữ error 0.2 từ A) | `AgentHighLatencyP95` (warning), p95 = 1.89 s | pending sau 25 s, **firing sau 145 s** (`for: 2m`) | **Latency /ask p50/p95/p99**: p95 và p99 vọt lên khoảng 1.7–1.9 s trong khi p50 gần như không đổi |
| C | `LLM_MODEL=mock-llm-large` | `LLMCostBurnRateHigh` (warning) | pending sau 30 s, **firing sau 150 s** (`for: 2m`) | **Cost burn rate (USD/giờ)**: $1.70/giờ → khoảng $34.7/giờ (rate 1 phút, khoảng 20×); LLM latency p95 0.50 s, p95 `/ask` 0.29 → 0.69 s (chưa chạm ngưỡng 1 s) |
| D | `docker pause k5-day14-observability-agent-1` | `AgentInstanceDown` (critical), `instance=172.19.0.4:8000` | pending sau 10 s, **firing sau 40 s** (`for: 30s`) | **Instances up** giảm 2 → 1 (`up{instance="172.19.0.4:8000"} = 0`). Error rate phía agent vẫn **0.64%, xanh** |
| E | `AGENT_VERSION=v1` | **Không có** alert mới | — (theo dõi 3 phút) | Tokens/s giảm (input 1249 → 696/s, output 652 → 377/s), bảng version đổi sang `v1`. Error rate 1.1%, p95 198 ms, mọi thứ vẫn xanh |

Ghi chú:
- Ảnh `prometheus-alert-firing.png` chụp lúc A và B cùng hoạt động: `AgentHighErrorRate` firing (giá trị 0.2169) và `AgentHighLatencyP95` firing (1.885 s).
- `LLMCostBurnRateHigh` **đã từng firing ngay ở tải nền** (từ 08:16:42, trong lúc chạy benchmark 100 user): với model nhỏ ở khoảng 60 req/s, cost khoảng $2.37/giờ đã vượt ngưỡng $2/giờ. Trước thí nghiệm C (30 user) alert đã về inactive ($1.70/giờ), nên thời gian đo ở C là sạch. Kết luận: ngưỡng $2/giờ đang được đặt theo **tốc độ chi tiêu tuyệt đối**, nên báo động cả khi traffic tăng hợp lệ. Nên đặt theo ngân sách ngày (burn rate so với budget) hoặc theo **cost / request**.
- Ở D, Locust phía client vẫn ghi nhận lỗi. Do Locust chạy nền chung với A/B nên không tách riêng được số lỗi 504 của D. Nhưng metric phía agent không đếm các request này (error rate 0.64%), đúng như README giải thích: request treo ở Nginx tới `proxy_read_timeout`, agent không bao giờ xử lý xong nên metric của agent không thấy. Production cần thêm metric ở tầng load balancer hoặc synthetic check từ bên ngoài.
- Sau mỗi thí nghiệm, `.env` được trả về như `.env.example`. Instance bị pause đã được `docker unpause`.

**Thí nghiệm E không làm alert nào firing. Bạn sẽ phát hiện loại sự cố này trong production bằng cách nào?**

Đây là lỗi **chất lượng**, không phải lỗi hạ tầng: request vẫn 200, nhanh, rẻ hơn, nên mọi metric Golden Signals đều xanh (thậm chí "đẹp" hơn). Cách phát hiện:
1. **Quality gate trước deploy**: eval golden dataset trong CI (`.github/workflows/eval.yml`). v1 chỉ đạt 4.3% (`reports/eval_v1.json`) nên bị chặn ngay từ PR, không lên được production.
2. **Online eval / canary**: định kỳ chạy golden dataset (hoặc một mẫu traffic thật đã ẩn danh) vào production và xuất accuracy thành metric (`agent_eval_accuracy`), có alert khi tụt dưới SLO.
3. **Proxy metric chất lượng**: retrieval hit ratio (panel đã có), độ dài input token / request, tỉ lệ câu trả lời "chung chung" (generic fallback). Alert khi các chỉ số này lệch mạnh so với baseline sau mỗi deploy (`agent_info{version}` đổi).
4. **Tín hiệu từ người dùng**: thumbs up/down, tỉ lệ hỏi lại, đưa thành metric.

### 4.3 Debug bằng trace

Chọn trace chậm nhất trong 20 phút (Jaeger API v3, `duration_min=1500ms`, 200 trace):

- `trace_id`: `4166ff81974b0435fb72d7fd472abae7`
- Tổng thời gian: **1778.8 ms** (span gốc `POST /ask`)
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small`** (1692.9 ms, **95.2%**). Các span còn lại: `agent.run` 1716.7 ms (span cha bao LLM), `agent.retrieve_context` 23.5 ms (1.3%). Kết luận: request chậm vì **LLM upstream** (rơi vào nhóm "slow" +1500 ms của mock), không phải do code agent hay retrieval. Input 81 / output 46 tokens nên không phải do prompt dài.
- Dòng log tương ứng (`docker compose -p k5-day14-observability logs agent | grep 4166ff81974b0435fb72d7fd472abae7`):

```json
{"ts": "2026-11-26T08:25:20.337026+00:00", "level": "INFO", "service": "observable-agent", "instance": "5551e536e18a", "event": "llm_call", "trace_id": "4166ff81974b0435fb72d7fd472abae7", "span_id": "23ac1eebc4a5688e", "request_id": "7f6647f925ea", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 81, "output_tokens": 46, "cost_usd": 4e-05, "llm_ms": 1693.2}
{"ts": "2026-11-26T08:25:20.396599+00:00", "level": "INFO", "service": "observable-agent", "instance": "5551e536e18a", "event": "http_request", "trace_id": "4166ff81974b0435fb72d7fd472abae7", "span_id": "23ac1eebc4a5688e", "request_id": "7f6647f925ea", "method": "POST", "route": "/ask", "status": 200, "ms": 1778.0}
```

Trace lỗi (ảnh `jaeger-error-trace.png`): `trace_id` `633010293d228733fed6be13f9a52a12`, 115 ms, `POST /ask` trả 503. Span `chat mock-llm-small` có `error.type=upstream_unavailable` và event `exception` (`Upstream LLM error: 503 Service Unavailable (mock)`). Log khớp:

```json
{"ts": "2026-11-26T08:15:20.231468+00:00", "level": "INFO", "service": "observable-agent", "instance": "cc31b12ed658", "event": "llm_error", "trace_id": "633010293d228733fed6be13f9a52a12", "span_id": "56722def3b1574ef", "request_id": "dbaaf60ffb4f", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
```

---

## 5. Benchmark scaling (production, Locust headless, 100 users, 2 phút)

Lệnh theo CP8: `docker compose -p k5-day14-observability run --rm locust ... --headless -u 100 -r 10 -t 2m --csv /mnt/results/scale_{1,3}`. Trước khi chạy `scale_3`, mình kiểm tra Prometheus thấy đủ 3 target `up`. Số dưới đây là hàng `POST /ask` trong `benchmark-results/scale_1_stats.csv` và `scale_3_stats.csv`.

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 59.57 | 190 | 240 | 1700 | 61 / 7127 (0.86%) |
| 3 | 60.15 | 190 | 240 | 1700 | 74 / 7195 (1.03%) |

(Hàng `Aggregated` gồm cả `GET /health`: 65.89 vs 66.02 req/s; p95 240 vs 230 ms.)

**Giải thích kết quả:** scale từ 1 lên 3 instance **không** cải thiện RPS hay p95. Có hai lý do:
1. **Nút thắt không nằm ở agent mà ở mô hình tải.** Locust là tải *vòng kín*: mỗi user chờ `wait_time = between(0.5, 2)` (trung bình 1.25 s) sau mỗi request. Trần throughput của 100 user là khoảng 100 / (1.25 s + 0.24 s) ≈ 67 req/s, khớp với khoảng 60 req/s đo được. Một instance (giới hạn 0.5 CPU) đã phục vụ hết lượng tải này với p95 240 ms, tức **chưa bão hoà**. Thêm instance thì không có thêm request nào để xử lý.
2. **Latency bị chi phối bởi LLM**: p50 190 ms gần bằng latency mock LLM (120 ms + jitter + retrieval). p99 1700 ms là 3% request "slow" của upstream. Scale ngang agent không làm LLM nhanh hơn, nên p50/p95/p99 giữ nguyên.

Muốn thấy lợi ích của scale ngang thì phải đẩy một instance tới bão hoà: tăng số user, bỏ `wait_time`, hoặc giảm CPU limit. Ở benchmark develop (mục 2.1), một process bão hoà quanh 50 concurrent / khoảng 95 req/s. Khi đó thêm instance sẽ tăng RPS và kéo p95 xuống. Còn nút thắt latency thật sự (LLM) chỉ giải được bằng model nhanh hơn, cache, hoặc streaming.

---

## 6. Kết luận

- 3 điều học được về benchmark & observability:
  1. **Percentile, không phải average.** Với 10% request chậm, avg chỉ tăng từ 194 lên 314 ms trong khi p95 vọt từ 232 lên 1674 ms. SLO và alert phải đặt theo p95/p99. Số đo cũng cần sạch: chỉ riêng việc `localhost` resolve sang IPv6 trên Windows đã làm sai p95 ở lần đo đầu.
  2. **Metrics → traces → logs liên kết với nhau bằng `trace_id`.** Dashboard cho biết p99 cao, Jaeger chỉ ra 95% thời gian nằm ở span LLM, log JSON cùng `trace_id` cho biết model, token và cost của đúng request đó. Không trụ cột nào đủ một mình.
  3. **Hạ tầng xanh không có nghĩa là agent đúng.** Đổi sang v1 làm accuracy rơi từ 100% xuống 4.3% mà không alert nào kêu. Chất lượng phải được đo riêng (eval trong CI + online eval). Tương tự, lỗi ở tầng Nginx (thí nghiệm D) không hiện trên metric của agent.
- Nếu đưa agent này lên production thật, mình sẽ thêm:
  - Metric và alert **ở tầng load balancer** (5xx/504 của Nginx) và **synthetic probe** từ bên ngoài gọi `/ask` định kỳ.
  - **Online eval accuracy** (`agent_eval_accuracy`) và **retrieval hit ratio** có alert khi tụt so với baseline sau mỗi lần đổi `agent_info{version}`.
  - Alert cost theo **% ngân sách ngày đã đốt** (multi-window burn rate) và **cost / request**, thay cho ngưỡng tuyệt đối $2/giờ (đã báo nhầm khi traffic tăng hợp lệ).
  - **Error-budget burn rate** cho SLO (cửa sổ 5 phút + 1 giờ) thay cho ngưỡng cố định, để vừa bắt nhanh sự cố lớn vừa tránh alert fatigue.
  - Metric bão hoà thật: độ dài hàng đợi / event-loop lag, và CPU của container, để biết lúc nào cần scale.
