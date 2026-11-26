# Day 14 Lab - Mission Answers

> Mọi output dưới đây lấy từ lệnh chạy trên máy (Windows 11 + Docker Desktop 29.9, Python 3.11.9) ngày 2026-11-26. Token/secret đã được che.

---

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns found (`01-localhost-vs-production/develop/app.py`)

1. **Hard-code secret** — `OPENAI_API_KEY = "sk-hardcoded-..."` (dòng 17) và `DATABASE_URL` chứa mật khẩu `password123` (dòng 18). Push lên GitHub là lộ key, và muốn đổi key phải sửa code + deploy lại.
2. **Log lộ secret** — `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")` (dòng 34). Secret đi thẳng vào log của platform, ai đọc được log là có key.
3. **Dùng `print()` thay vì logging có cấu trúc** (dòng 33–38) — không có level, timestamp, không parse được bằng log aggregator; còn log nguyên câu hỏi/câu trả lời của user.
4. **Config cứng trong code** — `DEBUG = True`, `MAX_TOKENS = 500` (dòng 21–22): không đổi được giữa dev/staging/prod nếu không sửa code.
5. **Không có health check / readiness** — không có `/health`, `/ready` (dòng 42–43). Platform không biết agent chết để restart, load balancer không biết khi nào route traffic. Đã xác nhận: `GET /health` → `404 Not Found`.
6. **Bind `localhost` + port cố định 8000** (dòng 51–52) — trong container sẽ không nhận được kết nối từ ngoài; Railway/Render cấp `PORT` qua env nên app sẽ không lắng nghe đúng cổng.
7. **`reload=True` trong lệnh chạy** (dòng 53) — chế độ dev, tốn tài nguyên, không dùng cho production.
8. **Không xử lý graceful shutdown** — không có lifespan / xử lý SIGTERM, request đang chạy có thể bị cắt.
9. **Input không validate** — `question: str` qua query param, không giới hạn độ dài.

### Exercise 1.2: Chạy basic version

Lần chạy đầu (Python Windows, console cp1252) — chính là một ví dụ "works on my machine":

```
$ curl -i -X POST "http://localhost:8000/ask?question=Hello"
HTTP/1.1 500 Internal Server Error
Internal Server Error
```

Log server: `UnicodeEncodeError: 'charmap' codec can't encode character 'Đ'` tại `print(f"[DEBUG] Response: {response}")` — `print()` câu trả lời tiếng Việt ra console không phải UTF-8 làm crash request. Chạy lại với `PYTHONIOENCODING=utf-8`:

```
$ curl -i -X POST "http://localhost:8000/ask?question=Hello"
HTTP/1.1 200 OK
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
```

Log server in ra secret:

```
[DEBUG] Got question: Hello
[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this
[DEBUG] Response: Đây là câu trả lời từ AI agent (mock). ...
```

→ Chạy được, nhưng **không** production-ready: lộ key trong log, phụ thuộc encoding của máy, không có `/health`.

Bản production (`cp .env.example .env && python app.py`):

```
$ curl -i -X POST http://localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Đây là câu trả lời từ AI agent (mock)...","model":"gpt-4o-mini"}
$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":5.8,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T07:34:20.654935+00:00"}
$ curl http://localhost:8000/ready
{"ready":true}
```

### Exercise 1.3: Comparison table

| Feature | Develop (basic) | Production (advanced) | Tại sao quan trọng? |
|---------|-----------------|-----------------------|---------------------|
| Config | Hard-code trong code (`OPENAI_API_KEY`, `DEBUG`, port) | `config.py` đọc env vars (`os.getenv`), `validate()` fail-fast khi thiếu `AGENT_API_KEY` ở production | Cùng một image chạy được ở mọi môi trường; đổi config không cần build lại; secret không nằm trong git |
| Secrets | Ghi thẳng trong code, còn in ra log | Đọc từ env, không log secret (chỉ log `question_length`) | Lộ key = mất tiền + phải revoke; log thường được nhiều người/hệ thống đọc |
| Health check | Không có (`/health` → 404) | `/health` (liveness) + `/ready` (readiness, 503 khi chưa sẵn sàng) | Platform tự restart khi chết; LB chỉ route vào instance đã sẵn sàng |
| Logging | `print()` text, lộ secret, crash vì encoding | JSON (`{"time":..,"level":..,"msg":..}`), có event | Parse/tìm kiếm được trong Loki/Datadog; không crash theo encoding console |
| Shutdown | Đột ngột, không có lifespan | `lifespan` + handler SIGTERM, chờ request đang chạy xong | Rolling deploy / scale down không cắt ngang request của user |
| Host / Port | `localhost:8000` cố định | `0.0.0.0` + `PORT` từ env | Container nhận kết nối từ ngoài; platform tự cấp port |
| Reload / Debug | `reload=True` luôn bật | `reload` chỉ khi `DEBUG=true` | Hot-reload tốn CPU và không ổn định khi chạy thật |
| CORS | Không cấu hình | `ALLOWED_ORIGINS` từ env | Chỉ cho frontend hợp lệ gọi API |

---

## Part 2: Docker

### Exercise 2.1: Dockerfile questions (`02-docker/develop/Dockerfile`)

1. **Base image:** `python:3.11` — bản đầy đủ (Debian + build tools), rất nặng.
2. **Working directory:** `/app` (`WORKDIR /app`).
3. **Tại sao COPY requirements.txt trước:** Docker cache theo layer. Requirements ít thay đổi hơn code, nên đặt `COPY requirements.txt` + `pip install` trước `COPY app.py` thì khi chỉ sửa code, layer `pip install` vẫn dùng cache → build lại vài giây thay vì cài lại toàn bộ dependencies. Nếu `COPY . .` trước thì mọi thay đổi code đều làm mất cache của bước cài đặt.
4. **CMD vs ENTRYPOINT:** `ENTRYPOINT` định nghĩa chương trình luôn chạy của container; `CMD` là lệnh/tham số mặc định, bị ghi đè khi `docker run image <lệnh khác>`. Khi dùng cả hai thì `CMD` trở thành tham số cho `ENTRYPOINT`. Dùng exec form (`["python","app.py"]`) để process là PID 1 và nhận được SIGTERM.

### Exercise 2.2: Build và run

```
$ docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
$ docker run -p 8000:8000 my-agent:develop
$ curl -i -X POST "http://localhost:8000/ask?question=What%20is%20Docker%3F"
HTTP/1.1 200 OK
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}
```

### Exercise 2.3: Multi-stage build & image size comparison

- **Stage 1 (builder):** từ `python:3.11-slim`, cài `gcc`, `libpq-dev`, rồi `pip install --user -r requirements.txt` vào `/root/.local`. Stage này có build tools, không dùng để deploy.
- **Stage 2 (runtime):** lại từ `python:3.11-slim` sạch, tạo user non-root `appuser`, chỉ `COPY --from=builder /root/.local` (packages đã cài) + `main.py` + `utils/`, có `HEALTHCHECK`, chạy uvicorn 2 workers.
- **Tại sao nhỏ hơn:** base `slim` thay vì bản full (~1 GB), và gcc/headers/apt cache/pip cache nằm ở stage builder không được đưa vào image cuối.

```
$ docker images my-agent --format "{{.Repository}}:{{.Tag}} {{.Size}}"
my-agent:advanced 240MB
my-agent:develop 1.67GB
```

- Develop: **1667.8 MB** (1 667 779 946 bytes, `docker image inspect`)
- Production: **239.8 MB** (239 811 343 bytes)
- Difference: production nhỏ hơn **85.6%** (= (1667.8 − 239.8) / 1667.8), tức nhỏ hơn ~7 lần.

### Exercise 2.4: Docker Compose stack

```
                    :80 / :443
   client ───────────────▶ ┌──────────┐
                           │  nginx   │  reverse proxy, rate limit 10 r/s/IP,
                           └────┬─────┘  security headers
                                │ http://agent:8000  (network "internal")
                           ┌────▼─────┐
                           │  agent   │  FastAPI, uvicorn 2 workers, không expose port
                           └──┬────┬──┘
           redis://redis:6379 │    │ http://qdrant:6333
                     ┌────────▼┐  ┌▼─────────┐
                     │  redis  │  │  qdrant  │  vector DB cho RAG
                     └─────────┘  └──────────┘
          volumes: redis_data, qdrant_data
```

Services được start: `agent`, `redis`, `qdrant`, `nginx`. Chúng nói chuyện qua bridge network `internal` bằng DNS tên service; chỉ `nginx` mở port ra host. `agent` `depends_on` redis + qdrant với `condition: service_healthy`, nên chỉ start khi 2 service kia healthy.

```
$ touch .env.local && docker compose -p k5-day14-docker up -d --build
$ docker compose -p k5-day14-docker ps
agent   Up 15 seconds (healthy)  8000/tcp
nginx   Up 15 seconds            0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp
qdrant  Up 26 seconds (healthy)  6333-6334/tcp
redis   Up 26 seconds (healthy)  6379/tcp

$ curl -i http://localhost/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":14.3,"version":"2.0.0","timestamp":"2026-11-26T07:42:05.553305"}

$ curl -i http://localhost/ask -X POST -H "Content-Type: application/json" -d '{"question": "Explain microservices"}'
HTTP/1.1 200 OK
X-Frame-Options: DENY
{"answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
```

Header `X-Frame-Options: DENY` do Nginx thêm → request đã đi qua reverse proxy.

---

## Part 3: Cloud Deployment

### Exercise 3.1: Railway deployment (agent Part 6 — `06-lab-complete/`)

- URL: **https://agent-production-643b7f02.up.railway.app**
- Railway project `k5-day14-agent`: service `agent` (build từ `06-lab-complete/Dockerfile` theo `railway.toml`) và service `Redis` (Railway Redis). Biến `AGENT_API_KEY`, `REDIS_URL=${{Redis.REDIS_URL}}`, `RATE_LIMIT_PER_MINUTE`, `DAILY_BUDGET_USD`, `MONTHLY_BUDGET_USD`, `ENVIRONMENT` đặt trên Railway Variables, không ghi trong code.
- Kết quả 4 lệnh tự kiểm CP6:

```
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     → 200
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      → 200
$ curl ... -X POST "$BASE/ask" (không key)                     → 401
$ curl ... -X POST "$BASE/ask" -H "X-API-Key: $AGENT_API_KEY"  → 200
```

Rate limit trên cloud: 15 request liên tiếp trả `200 ×8` rồi `429 ×7` (giới hạn 10/phút, 2 lượt đã dùng ở lệnh tự kiểm).
- Screenshot: [dashboard](screenshots/dashboard.png) · [running](screenshots/running.png) · [test](screenshots/test.png)
- Chi tiết: [DEPLOYMENT.md](DEPLOYMENT.md)

### Exercise 3.2: So sánh `railway.toml` và `render.yaml`

| | `railway.toml` | `render.yaml` |
|---|---|---|
| Phạm vi | Cấu hình **một service** (build + deploy). Redis tạo riêng trên dashboard rồi đặt `REDIS_URL` bằng Variables | **Blueprint cho cả hạ tầng**: khai báo web service + Key Value (Redis) trong cùng file, `REDIS_URL` nối tự động bằng `fromService ... property: connectionString` |
| Build | `[build] builder = "DOCKERFILE"` | `runtime: docker`, `dockerfilePath`, `rootDir: 06-lab-complete` (file đặt trong thư mục con nên phải chỉ rõ thư mục gốc) |
| Health check | `[deploy] healthcheckPath = "/health"` | `healthCheckPath: /health` |
| Secret | Không nằm trong file, đặt bằng `railway variables set AGENT_API_KEY=...` | Khai báo tên biến với `sync: false` (nhập trên dashboard) hoặc `generateValue: true`; không ghi giá trị |
| Port | Railway cấp `PORT`, CMD dùng `${PORT:-8000}` | Render cũng cấp `PORT`, dùng chung CMD đó |
| Restart / plan | `restartPolicyType = "ON_FAILURE"` | `plan: free` cho web + keyvalue |

Vì sao khác: Railway coi file config là "cách build/chạy service này", còn hạ tầng (Redis, biến) tạo qua CLI/dashboard. Render Blueprint là Infrastructure-as-Code, nên mọi service + liên kết giữa chúng nằm trong một file. Secret ở cả hai đều không ghi vào git.

### Exercise 3.3: Cloud Run CI/CD pipeline (`03-cloud-deployment/production-cloud-run/`)

`cloudbuild.yaml` chạy 4 bước nối tiếp nhau bằng `waitFor`, kích hoạt mỗi lần push:
1. **test**: trong `python:3.11-slim`, cài requirements + pytest rồi chạy `pytest tests/`. Fail thì dừng pipeline.
2. **build**: `docker build` gắn 2 tag `ai-agent:$COMMIT_SHA` và `:latest`, dùng `--cache-from :latest` để tận dụng layer cache.
3. **push**: đẩy cả hai tag lên Container Registry `gcr.io/$PROJECT_ID`.
4. **deploy**: `gcloud run deploy` image theo đúng `$COMMIT_SHA` lên `asia-southeast1`, min 1 và max 10 instance, 512Mi/1 CPU, timeout 60s, lấy `OPENAI_API_KEY` từ Secret Manager.

`service.yaml` là bản khai báo (Knative) của cùng service: autoscale 1–10 instance với concurrency 80, secret đọc qua `secretKeyRef`, `livenessProbe` gọi `/health`, `startupProbe` gọi `/ready`.

---

## Part 4: API Security

### Exercise 4.1: API Key authentication (`04-api-gateway/develop`, chạy bằng `AGENT_API_KEY=secret-key-123 python app.py`)

- **Key được check ở đâu:** dependency `verify_api_key()` đọc header qua `APIKeyHeader(name="X-API-Key")`, gắn vào `/ask` bằng `Depends(verify_api_key)`. Key đúng lấy từ env `AGENT_API_KEY`.
- **Sai key:** thiếu header thì trả `401`, sai key thì trả `403` (lưu ý: Part 6 yêu cầu cả hai trường hợp đều trả 401).
- **Rotate key:** đổi biến `AGENT_API_KEY` trên platform rồi restart/redeploy, không phải sửa code. Muốn rotate không downtime thì cho phép tạm 2 key (cũ + mới) trong một khoảng thời gian.

```
$ curl -i http://localhost:8000/ask -X POST -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ curl -i http://localhost:8000/ask -X POST -H "X-API-Key: wrong-key" -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ curl -i http://localhost:8000/ask -X POST -H "X-API-Key: secret-key-123" -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}
```

### Exercise 4.2: JWT authentication (`04-api-gateway/production`)

JWT flow: `POST /auth/token` kiểm username/password, rồi `create_token()` ký HS256 payload `{sub, role, iat, exp=+60'}` bằng `JWT_SECRET`. Client gửi `Authorization: Bearer <token>`. `verify_token()` kiểm chữ ký + hạn, rồi lấy `username`/`role` ra mà không cần tra DB (stateless). Token hết hạn thì trả 401, token sai chữ ký thì 403.

```
$ curl -i -X POST http://localhost:8000/auth/token -H "Content-Type: application/json" -d '{"username":"student","password":"demo123"}'
HTTP/1.1 200 OK
{"access_token":"eyJ***MASKED***","token_type":"bearer","expires_in_minutes":60,"hint":"Include in header: Authorization: Bearer eyJ***MASKED***"}

$ curl -i -X POST http://localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Explain JWT"}'    # không token
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ curl -i -X POST http://localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"question":"Explain JWT"}'
HTTP/1.1 200 OK
x-content-type-options: nosniff
x-frame-options: DENY
{"question":"Explain JWT","answer":"Đây là câu trả lời từ AI agent (mock)...","usage":{"requests_remaining":9,"budget_remaining_usd":2.1e-05}}
```

### Exercise 4.3: Rate limiting

- **Algorithm:** sliding window log. Mỗi user có một `deque` timestamp; trước mỗi request thì bỏ các timestamp cũ hơn 60s rồi đếm.
- **Limit:** user `10 req/phút` (`rate_limiter_user`), admin `100 req/phút` (`rate_limiter_admin`).
- **Bypass cho admin:** `app.py` chọn limiter theo `role` trong JWT. Token của `teacher` (role `admin`) dùng limiter 100/phút. Muốn bỏ hẳn giới hạn thì bỏ qua `limiter.check()` khi `role == "admin"`.
- Hạn chế: state nằm trong RAM, nên mỗi instance/worker đếm riêng và restart là mất. Part 6 chuyển sang Redis.

Vòng lặp 20 request với token `student` (request đầu ở 4.2 đã dùng 1 lượt):

```
$ for i in {1..20}; do curl -s -i http://localhost:8000/ask -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{\"question\": \"Test $i\"}"; done
--- request 1
HTTP/1.1 200 OK
{"question":"Test 1",...,"usage":{"requests_remaining":8,...}}
...
--- request 9
HTTP/1.1 200 OK
{"question":"Test 9",...,"usage":{"requests_remaining":0,...}}
--- request 10
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795679047
retry-after: 56
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":56}}
--- request 11 … 20
HTTP/1.1 429 Too Many Requests
```

Kết quả: 9 request 200 (cộng 1 request ở 4.2 là đủ 10), từ request thứ 10 trở đi đều 429 (11 lần 429), có header `Retry-After`.

### Exercise 4.4: Cost guard implementation

Bản mẫu `04-api-gateway/production/cost_guard.py`: đếm token theo user/ngày trong RAM, user vượt `$1/ngày` thì trả 402, toàn hệ thống vượt `$10/ngày` thì trả 503, cảnh báo khi dùng tới 80%. (Bug nhỏ quan sát được: field `budget_remaining_usd` trong response thực ra trả về số **đã dùng**, `usage.total_cost_usd`.)

Cách mình làm trong Part 6 (`06-lab-complete/app/cost_guard.py`), state nằm trong Redis để mọi instance dùng chung:

```python
def check_budget():                       # gọi TRƯỚC LLM
    daily, monthly = r.mget(f"cost:daily:{YYYY-MM-DD}", f"cost:monthly:{YYYY-MM}")
    if float(daily or 0)   >= DAILY_BUDGET_USD:   raise HTTPException(402)
    if float(monthly or 0) >= MONTHLY_BUDGET_USD: raise HTTPException(402)

def record_cost(input_tokens, output_tokens):     # gọi SAU LLM
    cost = in/1000*0.00015 + out/1000*0.0006      # giá gpt-4o-mini
    pipeline: INCRBYFLOAT daily  + EXPIRE 2 ngày
              INCRBYFLOAT monthly + EXPIRE 32 ngày
```

- Key theo ngày/tháng (UTC) nên **tự reset** sang ngày/tháng mới, không cần cron. `EXPIRE` dọn key cũ.
- `INCRBYFLOAT` là atomic nên nhiều worker cộng đồng thời không bị mất số.
- Check trước khi gọi LLM để không tốn tiền khi đã hết budget. Ghi sau khi gọi theo token thật (mock thì ước lượng ~1.3 token/từ).
- Rate limit bảo vệ **tốc độ** (một key spam nhiều request/giây). Cost guard bảo vệ **tổng tiền** (nhiều key hợp lệ, mỗi key đều dưới rate limit, cộng lại vẫn có thể làm cháy budget). Cần cả hai.

---

## Part 5: Scaling & Reliability

### Exercise 5.1: Health checks (`05-scaling-reliability/develop`)

- `/health` (liveness) trả 200 khi process còn chạy, kèm uptime, version, memory (psutil). Endpoint này **không** kiểm dependency, vì nếu Redis chết mà liveness fail thì platform sẽ restart container liên tục mà không sửa được gì.
- `/ready` (readiness) trả 503 khi đang khởi động/đang shutdown/dependency chưa kết nối. Load balancer dùng nó để quyết định có route traffic vào hay không.

```
$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":3.7,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T07:44:34.948170+00:00","checks":{"memory":{"status":"ok","used_percent":13.2}}}

$ curl -i http://localhost:8000/ready
HTTP/1.1 200 OK
{"ready":true,"in_flight_requests":1}
```

### Exercise 5.2: Graceful shutdown

Chạy trong container Linux (`python:3.11-slim`), vì Python trên Windows không gửi được SIGTERM:

```
$ python app.py & PID=$!
$ curl -X POST "http://localhost:8000/ask?question=Long%20task" &
$ kill -TERM $PID
{"answer":"Đây là câu trả lời từ AI agent (mock)..."}
[in-flight request] HTTP 200
[agent] exit code 0
--- agent log
INFO:     Shutting down
INFO:     127.0.0.1:50432 - "POST /ask?question=Long%20task HTTP/1.1" 200 OK
INFO:     Waiting for application shutdown.
2026-11-26 07:44:35,201 INFO 🔄 Graceful shutdown initiated...
2026-11-26 07:44:35,201 INFO ✅ Shutdown complete
INFO:     Application shutdown complete.
INFO:     Finished server process [368]
```

Uvicorn nhận SIGTERM, in `Shutting down`, ngừng nhận kết nối mới nhưng **request đang chạy vẫn hoàn thành với 200**. Sau đó lifespan shutdown chạy (chờ `_in_flight_requests == 0`), và process thoát với exit code 0. Lưu ý: handler tự viết chỉ được log rồi để uvicorn xử lý tiếp. Nếu đè mất handler của uvicorn thì process sẽ không tắt.

### Exercise 5.3: Stateless design

`05-scaling-reliability/production/app.py` lưu conversation history trong Redis (`session:<id>`, giữ tối đa 20 message) thay vì một dict trong RAM. Khi chạy N instance, mỗi instance có RAM riêng, nên nếu state ở RAM thì request thứ 2 của cùng session rơi vào instance khác sẽ không thấy history, và khi instance restart/scale down thì state mất luôn. Đưa state ra Redis thì instance nào cũng phục vụ được bất kỳ request nào, và có thể scale ngang hay kill instance thoải mái. Part 6 áp dụng cùng nguyên tắc cho rate limit và cost guard.

### Exercise 5.4: Load balancing

```
$ cd 05-scaling-reliability/production && touch .env.local
$ docker compose -p k5-day14-scaling up -d --build --scale agent=3
$ docker compose -p k5-day14-scaling ps
k5-day14-scaling-agent-1 Up 16 seconds (healthy) 8000/tcp
k5-day14-scaling-agent-2 Up 16 seconds (healthy) 8000/tcp
k5-day14-scaling-agent-3 Up 15 seconds (healthy) 8000/tcp
k5-day14-scaling-nginx-1 Up 15 seconds 0.0.0.0:8080->80/tcp
k5-day14-scaling-redis-1 Up 26 seconds (healthy) 6379/tcp
```

10 request `POST /chat` qua Nginx (cổng 8080), field `served_by`:

```
Request 1 -> instance-e3fa58     Request 6  -> instance-bfaf5a
Request 2 -> instance-96ce76     Request 7  -> instance-e3fa58
Request 3 -> instance-bfaf5a     Request 8  -> instance-96ce76
Request 4 -> instance-e3fa58     Request 9  -> instance-bfaf5a
Request 5 -> instance-96ce76     Request 10 -> instance-e3fa58
```

Nginx chia round-robin đều cho 3 instance (Docker DNS `agent` resolve ra 3 IP). Có `proxy_next_upstream error timeout http_503` nên khi một instance lỗi, Nginx thử instance khác.

Thử thêm: `docker stop k5-day14-scaling-agent-2` rồi gửi tiếp 6 request vào cùng session, kết quả **6/6 trả 200**, history vẫn đủ 20 message (đúng mức tối đa app giữ lại). Traffic tự chuyển sang 2 instance còn lại.

### Exercise 5.5: Test stateless

```
$ python test_stateless.py
Session ID: df32cfcc-acbc-408b-8faf-783b54519693

Request 1: [instance-e3fa58]  Q: What is Docker?
Request 2: [instance-96ce76]  Q: Why do we need containers?
Request 3: [instance-bfaf5a]  Q: What is Kubernetes?
Request 4: [instance-e3fa58]  Q: How does load balancing work?
Request 5: [instance-96ce76]  Q: What is Redis used for?
------------------------------------------------------------
Total requests: 5
Instances used: {'instance-96ce76', 'instance-bfaf5a', 'instance-e3fa58'}
✅ All requests served despite different instances!

--- Conversation History ---
Total messages: 10
  [user]: What is Docker?...
  [assistant]: Container là cách đóng gói app để chạy ở mọi nơi. Build once...
  ...
  [user]: What is Redis used for?...
  [assistant]: Đây là câu trả lời từ AI agent (mock). Trong production, đây...

✅ Session history preserved across all instances via Redis!
```

Giải thích: 5 câu của **cùng một session** được 3 instance khác nhau phục vụ, nhưng history đọc lại vẫn đủ 10 message (5 user + 5 assistant) đúng thứ tự. Lý do là mỗi instance đọc/ghi history từ Redis dùng chung chứ không giữ trong RAM. Script không tự tắt instance nào. Phần kill instance mình làm tay ở 5.4.

Đã dọn: `docker compose -p k5-day14-scaling down -v`.

---

## Part 6: Final Project — `check_production_ready.py`

Chạy bản đầy đủ (có Docker) trong môi trường Linux (`os.name = posix`): container `python:3.11-slim` có Docker CLI, dùng chung Docker daemon của máy (`--network host`, mount `/var/run/docker.sock`). Script chấm giữ nguyên, không sửa.

```
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 43/43 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
```

Chi tiết: image 273 MB; `SIGTERM lúc đang có request → request vẫn 200, process tự thoát — exit code 0`; `docker stop` tắt êm với exit code 0 trong 0.6s.

Tóm tắt cách làm:
- **Auth** (`app/auth.py`): `APIKeyHeader("X-API-Key")` + `secrets.compare_digest`. Thiếu key, sai key, hoặc server chưa đặt key đều trả 401.
- **Rate limit** (`app/rate_limiter.py`): sliding window bằng Redis sorted set (`ZREMRANGEBYSCORE` → `ZCARD` → `ZADD` + `EXPIRE`), key là hash của API key. Vượt giới hạn thì trả 429 kèm `Retry-After`. State nằm trong Redis nên restart agent vẫn bị chặn.
- **Cost guard** (`app/cost_guard.py`): `INCRBYFLOAT` theo ngày và theo tháng trong Redis, vượt budget thì trả 402.
- **`/health`** luôn trả 200. **`/ready`** `PING` Redis, lỗi thì trả 503. Client Redis có timeout 2s và không kết nối lúc import, nên app khởi động được khi chưa có Redis.
- **Log**: `JsonFormatter`, mỗi dòng log là một JSON (`ts, lvl, event, path, status, ms, request_id`). Lỗi trả JSON và không lộ stack trace (handler cho 422/503/500).
- **Graceful shutdown**: để uvicorn tự xử lý SIGTERM (drain request rồi chạy lifespan shutdown, đóng Redis), không tự đăng ký signal handler. Dockerfile dùng `exec uvicorn` để uvicorn là PID 1, cộng thêm `--timeout-graceful-shutdown 8` để `docker stop` xong trước 10s.

---

## AI log

| # | Hỏi AI gì | Nhận được gì | Tự sửa / tự kiểm tra thế nào |
|---|-----------|--------------|------------------------------|
| 1 | Claude Code (Opus): đọc đề lab (README, RULES, CHECKPOINTS, RUBRIC, SUBMISSION) và lập kế hoạch | Kế hoạch theo CP0–CP8, ưu tiên Part 6 (60 điểm); phát hiện WSL chưa có Ubuntu nên tiêu chí 11 sẽ ⚠️ | Đối chiếu kế hoạch với CHECKPOINTS.md và RUBRIC.md |
| 2 | Claude Code: viết các TODO Part 6 (`app/*.py`, Dockerfile, compose, `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml`) dựa trên script chấm | Code auth (401), rate limit Redis sorted set (429 + Retry-After), cost guard Redis theo ngày/tháng (402), log JSON, `/health` `/ready`, Dockerfile multi-stage non-root | Chạy `check_production_ready.py --skip-docker` rồi bản đầy đủ: trên Windows được 11/12 (tiêu chí 11 ⚠️ vì Windows không gửi được SIGTERM). Chạy lại bản đầy đủ trong container Linux thì ra `PASS 12/12`. Đọc lại từng file để giải thích được |
| 3 | Claude Code: chạy các ví dụ Part 1, 2, 4, 5 và thu output vào bài | Output curl/docker thật, số MB đo bằng `docker image inspect` | Tự kiểm tra số liệu: 1667.8 MB vs 239.8 MB, tính lại % chênh lệch; che token JWT trước khi dán |
| 4 | Claude Code: Part 7 Bước 1 (load test, eval, sửa `KNOWLEDGE_BASE`, job CI) | Thêm metric `agent_question_length_chars`. Phát hiện `localhost` trên Windows làm mỗi kết nối mới chậm khoảng 2s (IPv6 trước), nên chạy lại load test với `127.0.0.1`. Thêm 2 entry KB (JWT, HPA). Viết `.github/workflows/eval.yml` | Đo connect time `localhost` vs `127.0.0.1` để xác nhận nguyên nhân. Grep golden dataset để chắc keyword mới không ảnh hưởng câu khác. Eval cuối 23/23, 0 regression. Mọi số trong `BENCHMARK_REPORT.md` chép từ `reports/*.json` |
| 5 | Claude Code: deploy Railway (CP6) | Tạo project, Redis, biến môi trường (key sinh ngẫu nhiên, đặt qua stdin), `railway up`, domain | Chạy 4 lệnh tự kiểm CP6 (200/200/401/200) và `check_production_ready.py --public-url`; grep repo để chắc key không bị commit |
| 6 | Claude Code: Part 7 Bước 2 (stack observability, Locust headless, 5 thí nghiệm alert, chụp ảnh bằng Playwright headless) | Sửa lỗi `PYTHONUSERBASE` trong `production/Dockerfile` (agent không import được uvicorn). Script đo thời gian pending/firing qua Prometheus API | Tự đối chiếu: số trong mục 4–5 của report lấy từ Prometheus API, Jaeger API, log `trace_id` và `benchmark-results/*.csv`; xem lại từng ảnh trước khi nộp |
