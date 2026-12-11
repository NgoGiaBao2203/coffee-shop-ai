# coffee-shop-ai — Dự báo doanh thu theo mặt hàng

Service Python độc lập. Đọc dữ liệu bán hàng từ cùng database PostgreSQL (Supabase) với backend,
huấn luyện ARIMA + XGBoost theo batch, lưu sẵn dự báo 1–6 tháng vào các bảng dự báo. Backend chỉ đọc
kết quả có sẵn, không huấn luyện khi Owner mở dashboard.

```
FE ──X-USER-ID──▶ BE (Spring, phân quyền OWNER/MANAGER) ──X-Service-Key──▶ AI service ──▶ bảng dự báo
                                                                         │
                                                  đọc (chỉ SELECT) invoices, drinks, ...
```

---

## Tech Stack

| Layer               | Library                                   |
| ------------------- | ----------------------------------------- |
| Runtime             | Python 3.12                               |
| Package Manager     | pip + venv                                |
| Web Framework       | FastAPI 0.165 + Uvicorn 0.55 (ASGI)       |
| Validation & Schema | Pydantic v2 + pydantic-settings           |
| Data Processing     | Pandas 3.1 + NumPy 2.5                    |
| Time-Series Model   | Statsmodels 0.15 (ARIMA)                  |
| Machine Learning    | XGBoost 3.4 (`xgboost-cpu`) + Scikit-learn 1.9 |
| Database            | PostgreSQL (Supabase), dùng chung với backend |
| Data Access         | SQLAlchemy 2.1 + psycopg2-binary          |
| API Documentation   | OpenAPI 3.1 + Swagger UI (built-in FastAPI) |
| Testing & Coverage  | pytest + httpx + pytest-cov (HTML report) |
| Formatter & Linter  | Ruff                                      |
| Containerisation    | Docker + Docker Compose                   |

Version chính xác được pin trong `requirements.txt` và `requirements-dev.txt`.

---

## Nghiệp vụ

| Quy tắc | Cách làm |
|---|---|
| Doanh thu | Giống `GetRevenueMapper`: hóa đơn `status = 1` (đã thanh toán), bỏ hóa đơn/chi nhánh/chi tiết đã xóa mềm, `SUM(quantity * unit_price)` |
| Mặt hàng | Mỗi chi nhánh có bản ghi `drinks` riêng, nên món được gộp theo tên chuẩn hóa (`drink_key`: chữ thường, bỏ khoảng trắng thừa). Các size S/M/L được cộng chung |
| Món được dự báo | Chỉ món đang bán (`status = 1`, chưa xóa). Món đã ngừng bán vẫn tính vào lịch sử toàn chuỗi |
| Toàn chuỗi | Bằng tổng dự báo các chi nhánh, nên số liệu trên dashboard luôn cộng khớp |
| Xu hướng | So doanh thu trung bình mỗi ngày của kỳ dự báo với 8 tuần gần nhất: tăng > 5% là `UP`, giảm > 5% là `DOWN`, còn lại `STABLE`. Dưới 12 tuần dữ liệu là `INSUFFICIENT_DATA` (ngưỡng đổi bằng `TREND_THRESHOLD_PCT`) |
| Tháng | Dự báo bắt đầu từ tháng trọn vẹn đầu tiên: chạy ngày 1 thì dự báo luôn tháng đó, chạy giữa tháng thì từ tháng sau. Tháng đang chạy và tháng đầu tiên có bán hàng là `isPartial = true`, FE nên vẽ nét đứt hoặc ghi chú để Owner không hiểu nhầm là sụt giảm |

## Mô hình

Chuỗi được tính theo **tuần**, vì 6 tháng chỉ có 6 điểm dữ liệu theo tháng, quá ít để mô hình học
được. Kết quả tuần sau đó được quy đổi về từng tháng theo số ngày.

1. **ARIMA** cho từng món: chọn giữa `(0,1,0)`, `(0,1,1)`, `(1,1,0)`, có hoặc không có drift, theo AICc.
   Món có dưới 12 tuần dữ liệu không chạy ARIMA mà lấy trung bình 4 tuần gần nhất (`model = MEAN`).
2. **XGBoost** dùng chung cho mọi món: học phần sai số ARIMA bỏ sót từ các đặc trưng tăng trưởng
   gần nhất. Mức hiệu chỉnh bị giới hạn ±20% và giảm dần qua các tuần xa hơn.
3. **Backtest:** giấu 8 tuần gần nhất (4 tuần nếu dữ liệu ngắn) rồi chấm điểm NAIVE, ARIMA và
   HYBRID theo WAPE. Mỗi món dùng mô hình thắng và lưu điểm `backtestWape` để Owner biết độ tin cậy.

Đo trên dữ liệu giả lập (36 món x 5 lần chạy, 8 tuần ẩn): WAPE 12,8% so với 16,8% của
trung bình 4 tuần. Một batch 36 món mất khoảng 15 giây.

## Chạy local

Yêu cầu: Python 3.12.

```bash
bash scripts/setup.sh               # lần đầu: tạo .venv, cài thư viện, tạo .env
# mở .env, điền DATABASE_URL; API_KEY dev có sẵn, trùng AI_API_KEY của backend (prod: tạo key mới)

bash scripts/run-seed.sh --confirm  # nạp 6 tháng hóa đơn giả lập (bỏ --confirm để xem trước)
bash scripts/run-train.sh           # huấn luyện và lưu dự báo
bash scripts/run-server.sh          # http://localhost:8000/docs
bash scripts/format.sh              # format code trước khi commit
bash scripts/run-test.sh            # chạy test
bash scripts/clean.sh               # xóa cache (__pycache__, .pytest_cache, .ruff_cache, coverage)
```

Các bảng dự báo (`forecast_runs`, `item_trends`, `monthly_revenues`) do Flyway của backend tạo
(`V1.9__add_forecast_tables.sql`): chạy backend một lần trước khi seed/train. Service AI không tạo
hay sửa bảng. Các lệnh khác gọi trực tiếp:
`.venv/bin/python -m app.cli purge-seed --confirm` (xóa dữ liệu giả lập),
`docker compose up -d --build` (Docker, port chỉ mở cho `127.0.0.1`).

### Lưu ý về dữ liệu giả lập

- Cần có sẵn chi nhánh, món và giá (`drink_details`) tạo từ app. Seed **không tự tạo món**.
- Hóa đơn giả có mã `SYN-...` và **sẽ hiện trên màn Hóa đơn và Doanh thu**. Chỉ seed vào DB dev/demo.
- `purge-seed --confirm` chỉ xóa hóa đơn có mã `SYN-...` cùng các lần dự báo cũ. BE sinh mã
  `INV-...` nên hóa đơn thật không bị đụng.
- `APP_ENV=production` sẽ chặn lệnh `seed`.

## Cấu trúc thư mục

```text
coffee-shop-ai/
├── Dockerfile                        # Đóng gói service (Python 3.12 + libgomp1 cho XGBoost)
├── docker-compose.yml                # Chạy container, port chỉ mở cho 127.0.0.1
├── pyproject.toml                    # Cấu hình pytest, coverage, ruff
├── requirements.txt                  # Thư viện chạy
├── requirements-dev.txt              # Thư viện dev (pytest, ruff)
├── .env.example                      # Mẫu biến môi trường (DATABASE_URL, API_KEY…)
├── scripts/                          # setup, seed, train, run-server, run-test, format, clean
│
├── app/
│   ├── main.py                       # Điểm vào FastAPI (create_app), xử lý lỗi, /health
│   ├── cli.py                        # Lệnh terminal: seed, purge-seed, train
│   ├── config.py                     # Đọc cấu hình từ .env (Settings)
│   ├── db.py                         # Kết nối database dùng chung với backend
│   ├── errors.py                     # ErrorCode và các exception nghiệp vụ
│   ├── schemas.py                    # Request/response của API
│   │
│   ├── api/                          # Endpoint REST
│   │   ├── dependencies.py           # Kiểm tra X-Service-Key
│   │   └── forecasts.py              # Tạo run, xem run, xem dự báo
│   ├── services/                     # Luồng nghiệp vụ
│   │   ├── forecast_service.py       # Quản lý một lần chạy (khóa chống chạy trùng, trạng thái, lưu kết quả)
│   │   └── forecast_builder.py       # Biến dữ liệu bán hàng thành các điểm dự báo
│   ├── forecasting/                  # Thuật toán dự báo
│   │   ├── arima.py                  # Chọn mô hình ARIMA/naive, hiệu chỉnh sai số
│   │   ├── series.py                 # Gom theo tuần, đổi tuần thành tháng
│   │   └── trend.py                  # Phân loại xu hướng UP / DOWN / STABLE
│   ├── data/
│   │   └── repository.py             # Câu SQL đọc doanh số, ghi run, điểm dự báo, xu hướng
│   └── seed/
│       └── synthetic.py              # Sinh hóa đơn giả lập (mã SYN-)
│
└── tests/                            # Unit test (mock DB) và integration test (cần TEST_DATABASE_URL)
```

Luồng gọi: `api` → `services` → `forecasting` + `data` → database. Tầng trên chỉ gọi tầng dưới.

## API (header `X-Service-Key` bắt buộc, trừ `/health`)

| Method | Path | Mô tả |
|---|---|---|
| `POST` | `/api/forecasts/runs` | Body `{"horizonMonths": 3}` (tùy chọn). Trả `202` + `forecastRunId`. Trả `409 ER005` nếu đang có batch chạy |
| `GET` | `/api/forecasts/runs/{forecastRunId}` | Trạng thái `RUNNING` / `SUCCESS` / `FAILED` |
| `GET` | `/api/forecasts?shopId=&drinkKey=&trend=` | Kết quả mới nhất. Không truyền `shopId` = toàn chuỗi |
| `GET` | `/health` | Kiểm tra service và DB, không cần key |

Response dùng camelCase và envelope `code`/`message` giống backend (`S0001`, `ER002`, `ER004`, `ER005`, `ER008`, `ER500`):

```json
{
  "code": "S0001", "message": "Success", "forecastRunId": "…", "asOf": "2026-12-01",
  "finishedAt": "2026-12-01T02:00:15",
  "items": [{
    "shopId": null, "drinkId": null, "drinkKey": "latte", "drinkName": "Latte",
    "trend": "DOWN", "changePct": -18.4, "model": "AGGREGATED", "backtestWape": null,
    "monthlyRevenues": [
      {"monthStart": "2026-11-01", "valueType": "ACTUAL",   "revenue": 4120000, "isPartial": false},
      {"monthStart": "2026-12-01", "valueType": "FORECAST", "revenue": 3380000, "isPartial": false}
    ]
  }]
}
```

## Tích hợp backend (đã làm)

FE không gọi thẳng service AI. Backend (`coffee-shop-be`) có 4 endpoint:

| Endpoint | Controller | Quyền | Mô tả |
|---|---|---|---|
| `POST forecasts/trends` | `GetForecastTrendsController` | OWNER, MANAGER | Danh sách xu hướng theo món, chi nhánh |
| `POST forecasts/monthly-revenues` | `GetForecastMonthlyRevenuesController` | OWNER, MANAGER | Doanh thu thực tế/dự báo theo tháng cho biểu đồ đường |
| `GET forecasts/status` | `GetForecastStatusController` | OWNER, MANAGER | Trạng thái và thời điểm cập nhật của lần chạy mới nhất |
| `POST forecast-run/create` | `CreateForecastRunController` | OWNER | Gọi `POST /api/forecasts/runs` của AI, tối thiểu cách nhau 30 phút |

- 3 endpoint đọc dùng MyBatis đọc thẳng các bảng dự báo, **không gọi AI**, nên dashboard vẫn chạy
  khi service AI tắt.
- Phân quyền chi nhánh dùng lại `RevenueFilterResolver.resolveTargetShopId`: MANAGER bị khóa vào
  chi nhánh của mình và không thấy số toàn chuỗi. Service AI **không phân quyền người dùng**.
- `ForecastAiClient` (`RestClient`) gửi `X-Service-Key` = biến `AI_API_KEY` của backend (trùng
  `API_KEY` ở đây). AI trả 409 → backend `409 ER005`, lỗi khác → `503 ER503`.
- Lịch chạy: `ForecastRunScheduler` chạy theo `AI_SCHEDULE_CRON` (mặc định `0 0 2-23 * * *`,
  Asia/Ho_Chi_Minh, đặt `-` để tắt): mỗi giờ kiểm tra, gọi `POST /runs` khi tháng chưa có lần chạy
  thành công (lần đầu 02:00 ngày 1, lỡ thì chạy bù). Có thể thay bằng cron hạ tầng chạy
  `python -m app.cli train`.
- FE: trang `src/pages/forecasts/` (`ForecastsPage.tsx`).

## Vận hành

- `DATABASE_URL` phải dùng port **5432** (direct hoặc session pooler). Transaction pooler 6543 làm
  hỏng advisory lock chống chạy trùng.
- Nên tạo user DB riêng: chỉ `SELECT` trên các bảng nghiệp vụ, toàn quyền trên 3 bảng dự báo
  (riêng lệnh seed cần thêm quyền `INSERT/DELETE` trên `invoices` và `invoice_details`).
- Mỗi batch là một transaction: lỗi giữa chừng thì dashboard vẫn đọc batch thành công gần nhất. Chỉ giữ 12 batch gần nhất (`KEEP_RUNS`).
- Batch chạy trong process của API (`BackgroundTasks`), nên chạy **1 worker uvicorn**.

## Test

```bash
bash scripts/run-test.sh                                                  # unit test
TEST_DATABASE_URL=postgresql+psycopg2://…/empty_db bash scripts/run-test.sh   # thêm integration test
```

Sau khi chạy, báo cáo coverage (`htmlcov/index.html`) tự mở trên trình duyệt, giống JaCoCo bên backend.

Unit test mock DB (giống cách BE mock mapper), nên **không cần DB vẫn đạt 100%**. Coverage dưới
100% thì script trả lỗi.

| Cách chạy | Test | Coverage |
|---|---|---|
| `bash scripts/run-test.sh` | 80 unit test, bỏ qua 12 integration | 100% (bắt buộc) |
| Có `TEST_DATABASE_URL` | 92 test (unit + integration trên DB thật) | 100% (bắt buộc) |

Integration test dựng schema từ chính các file Flyway của backend, nên nếu backend đổi bảng làm
gãy query thì test sẽ báo lỗi. Bắt buộc dùng **database trống, dùng một lần**.
