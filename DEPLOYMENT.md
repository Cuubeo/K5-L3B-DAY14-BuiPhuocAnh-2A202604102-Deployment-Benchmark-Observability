# Deployment Information

## Public URL

https://agent-production-643b7f02.up.railway.app

## Platform

Railway. Project `k5-day14-agent`, environment `production`, có 2 service:

| Service | Nguồn | Ghi chú |
|---|---|---|
| `agent` | `06-lab-complete/` (`railway up`), build bằng `Dockerfile` theo `railway.toml` | Health check `/health`, restart `ON_FAILURE`, uvicorn 2 workers nghe `$PORT` |
| `Redis` | Railway Redis database (`railway add --database redis`) | Có volume `redis-volume`; agent kết nối qua private network `redis.railway.internal:6379` |

Các bước đã chạy (trong `06-lab-complete/`):

```bash
railway login
railway init --name k5-day14-agent
railway add --database redis
railway add --service agent
railway variable set --service agent --stdin AGENT_API_KEY < <file chứa key ngẫu nhiên>   # key không xuất hiện trên command line
railway variable set --service agent 'REDIS_URL=${{Redis.REDIS_URL}}' ENVIRONMENT=production \
  LOG_LEVEL=INFO RATE_LIMIT_PER_MINUTE=10 DAILY_BUDGET_USD=1.0 MONTHLY_BUDGET_USD=10.0
railway up --service agent --detach
railway domain --service agent
```

Log khởi động trên Railway (JSON, Redis đã kết nối):

```
event="startup" environment="production" redis_ok=true rate_limit_per_minute=10
```

## Test Commands

`BASE` là URL public, `AGENT_API_KEY` là key đã đặt trên Railway (không ghi trong repo). Mỗi lệnh chỉ in mã HTTP để không lộ key:

```bash
BASE=https://agent-production-643b7f02.up.railway.app

curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # 200
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      # 200
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'   # 401
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'   # 200
```

Kết quả thật (2026-11-26):

```
200
200
401
200
```

### Health / Readiness

```bash
$ curl https://agent-production-643b7f02.up.railway.app/health
{"status":"ok","environment":"production"}
$ curl https://agent-production-643b7f02.up.railway.app/ready
{"status":"ready","redis":"ok"}
```

### API Test (with authentication)

```bash
$ curl -X POST https://agent-production-643b7f02.up.railway.app/ask \
    -H "X-API-Key: $AGENT_API_KEY" -H "Content-Type: application/json" \
    -d '{"question": "What is deployment?"}'
{"question":"What is deployment?","answer":"Deployment là quá trình đưa code từ máy bạn lên server để người khác dùng được."}
```

### Rate limiting (10 req/phút, state trong Redis)

15 request liên tiếp với cùng một key (2 request kiểm tra ngay trước đó đã dùng 2 lượt trong cửa sổ 60 giây):

```
200 200 200 200 200 200 200 200 429 429 429 429 429 429 429
```

### Script chấm

```
$ python check_production_ready.py --static-only --public-url https://agent-production-643b7f02.up.railway.app
     ✅ Public URL: GET https://agent-production-643b7f02.up.railway.app/health → 200
```

## Environment Variables Set (Railway → service `agent` → Variables)

| Biến | Giá trị | Ghi chú |
|---|---|---|
| `AGENT_API_KEY` | *(secret, 43 ký tự ngẫu nhiên)* | Sinh bằng `secrets.token_urlsafe(32)`, đặt qua `--stdin` |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` | Reference variable, Railway tự điền URL nội bộ có mật khẩu |
| `ENVIRONMENT` | `production` | |
| `LOG_LEVEL` | `INFO` | |
| `RATE_LIMIT_PER_MINUTE` | `10` | |
| `DAILY_BUDGET_USD` | `1.0` | |
| `MONTHLY_BUDGET_USD` | `10.0` | |
| `PORT` | *(Railway tự cấp)* | CMD dùng `${PORT:-8000}` |

Không biến nào được ghi trong code hay commit vào git.

## Screenshots

- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)
