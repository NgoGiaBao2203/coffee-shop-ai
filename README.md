# coffee-shop-ai — Dự báo doanh thu theo mặt hàng

Service Python độc lập. Đọc dữ liệu bán hàng từ cùng database PostgreSQL (Supabase) với backend,
huấn luyện ARIMA + XGBoost theo batch, lưu sẵn dự báo 1–6 tháng vào schema `ai`. Backend chỉ đọc
kết quả có sẵn, không huấn luyện khi Owner mở dashboard.

```
FE ──X-USER-ID──▶ BE (Spring, phân quyền OWNER/MANAGER) ──X-API-KEY──▶ AI service ──▶ schema ai.*
                                                                         │
                                                  đọc (chỉ SELECT) invoices, drinks, ...
```

## Nghiệp vụ

| Quy tắc | Cách làm |
|---|---|
| Doanh thu | Giống `GetRevenueMapper`: hóa đơn `status = 1` (đã thanh toán), bỏ hóa đơn/chi nhánh/chi tiết đã xóa mềm, `SUM(quantity * unit_price)` |
| Mặt hàng | Mỗi chi nhánh có bản ghi `drinks` riêng, nên món được gộp theo tên chuẩn hóa (`item_key`: chữ thường, bỏ khoảng trắng thừa). Các size S/M/L được cộng chung |
| Món được dự báo | Chỉ món đang bán (`status = 1`, chưa xóa). Món đã ngừng bán vẫn tính vào lịch sử toàn chuỗi |
| Toàn chuỗi | Bằng tổng dự báo các chi nhánh, nên số liệu trên dashboard luôn cộng khớp |
| Xu hướng | So doanh thu trung bình mỗi ngày của kỳ dự báo với 8 tuần gần nhất: tăng > 5% là `UP`, giảm > 5% là `DOWN`, còn lại `STABLE`. Dưới 12 tuần dữ liệu là `INSUFFICIENT_DATA` (ngưỡng đổi bằng `TREND_THRESHOLD_PCT`) |
| Tháng | Dự báo bắt đầu từ tháng kế tiếp. Tháng đang chạy và tháng đầu tiên có bán hàng là `isPartial = true`, FE nên vẽ nét đứt hoặc ghi chú để Owner không hiểu nhầm là sụt giảm |

## Mô hình

Chuỗi được tính theo **tuần**, vì 6 tháng chỉ có 6 điểm dữ liệu theo tháng, quá ít để mô hình học
được. Kết quả tuần sau đó được quy đổi về từng tháng theo số ngày.

1. **ARIMA** cho từng món: chọn giữa `(0,1,0)`, `(0,1,1)`, `(1,1,0)`, có hoặc không có drift, theo AICc.
2. **XGBoost** dùng chung cho mọi món: học phần sai số ARIMA bỏ sót từ các đặc trưng tăng trưởng
   gần nhất. Mức hiệu chỉnh bị giới hạn ±20% và giảm dần qua các tuần xa hơn.
3. **Backtest:** giấu 8 tuần gần nhất (4 tuần nếu dữ liệu ngắn) rồi chấm điểm NAIVE, ARIMA và
   HYBRID theo WAPE. Mỗi món dùng mô hình thắng và lưu điểm `backtestWape` để Owner biết độ tin cậy.

Đo trên dữ liệu giả lập (36 món x 5 lần chạy, 8 tuần ẩn): WAPE 12,8% so với 16,8% của
trung bình 4 tuần. Một batch 36 món mất khoảng 15 giây.

## Chạy local

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # điền DATABASE_URL và API_KEY (openssl rand -hex 32)

python -m app.cli init-db         # tạo schema ai (chạy lại nhiều lần không sao)
python -m app.cli seed            # xem trước, chưa ghi gì
python -m app.cli seed --confirm  # nạp 6 tháng hóa đơn giả lập
python -m app.cli train           # huấn luyện một lần
uvicorn app.main:app --reload     # http://localhost:8000/docs
```

Docker: `docker compose up -d --build`. Port chỉ mở cho `127.0.0.1`, vì service này chỉ dùng nội bộ.

### Lưu ý về dữ liệu giả lập

- Cần có sẵn chi nhánh, món và giá (`drink_details`) tạo từ app. Seed **không tự tạo món**.
- Hóa đơn giả có mã `SYN-...` và **sẽ hiện trên màn Hóa đơn và Doanh thu**. Chỉ seed vào DB dev/demo.
- Mỗi hóa đơn giả được ghi vào `ai.seeded_invoices`. `purge-seed --confirm` chỉ xóa đúng các hóa
  đơn đó cùng các lần dự báo cũ, không đụng hóa đơn thật.
- `APP_ENV=production` sẽ chặn lệnh `seed`.

## API (header `X-API-KEY` bắt buộc)

| Method | Path | Mô tả |
|---|---|---|
| `POST` | `/api/v1/forecasts/runs` | Body `{"horizonMonths": 3}` (tùy chọn). Trả `202` + `runId`. Trả `409 ER005` nếu đang có batch chạy |
| `GET` | `/api/v1/forecasts/runs/{runId}` | Trạng thái `RUNNING` / `SUCCESS` / `FAILED` |
| `GET` | `/api/v1/forecasts?shopId=&itemKey=&trend=` | Kết quả mới nhất. Không truyền `shopId` = toàn chuỗi |
| `GET` | `/health` | Kiểm tra service và DB |

Response dùng camelCase và envelope `code`/`message` giống backend (`S0001`, `ER002`, `ER004`, `ER005`, `ER008`, `ER500`):

```json
{
  "code": "S0001", "message": "Success", "runId": "…", "asOf": "2026-12-01",
  "items": [{
    "shopId": null, "drinkId": null, "itemKey": "latte", "drinkName": "Latte",
    "trend": "DOWN", "changePct": -18.4, "model": "AGGREGATED", "backtestWape": null,
    "points": [
      {"month": "2026-11-01", "kind": "ACTUAL",   "revenue": 4120000, "isPartial": false},
      {"month": "2027-01-01", "kind": "FORECAST", "revenue": 3380000, "isPartial": false}
    ]
  }]
}
```

## Tích hợp backend (việc tiếp theo, chưa làm)

Theo convention của `coffee-shop-be`:

- `GetForecastController` → `forecasts` (`POST`, `@PreAuthorize(Authority.OWNER_OR_MANAGER)`),
  `CreateForecastRunController` → `forecast-run/create` (`Authority.OWNER`).
- Phân quyền chi nhánh dùng lại `RevenueFilterResolver.resolveTargetShopId`: MANAGER bị khóa vào
  chi nhánh của mình. Service AI **không phân quyền người dùng**, nên FE không được gọi thẳng vào nó.
- Gọi bằng `RestClient`, truyền `X-API-KEY` qua biến môi trường `AI_API_KEY`, đặt timeout ngắn.
  Nếu AI service lỗi thì dashboard vẫn chạy, chỉ trả về "chưa có dự báo".
- Lịch chạy: `@Scheduled(cron = "0 0 2 1 * *", zone = "Asia/Ho_Chi_Minh")` gọi `POST /runs` mỗi
  tháng, hoặc dùng cron của hạ tầng chạy `python -m app.cli train`.
- FE: trang `src/pages/forecast/` (theo `AGENTS.md`), biểu đồ đường thực tế/dự báo, tag xu hướng.

## Vận hành

- `DATABASE_URL` phải dùng port **5432** (direct hoặc session pooler). Transaction pooler 6543 làm
  hỏng advisory lock chống chạy trùng.
- Nên tạo user DB riêng: chỉ `SELECT` trên các bảng nghiệp vụ, toàn quyền trên schema `ai`
  (riêng lệnh seed cần thêm quyền `INSERT/DELETE` trên `invoices` và `invoice_details`).
- Mỗi batch là một transaction: lỗi giữa chừng thì dashboard vẫn đọc batch thành công gần nhất. Chỉ giữ 12 batch gần nhất (`KEEP_RUNS`).
- Batch chạy trong process của API (`BackgroundTasks`), nên chạy **1 worker uvicorn**.

## Test

```bash
pytest                                              # unit test
TEST_DATABASE_URL=postgresql+psycopg2://…/empty_db pytest   # thêm integration test
```

Integration test dựng schema từ chính các file Flyway của backend, nên nếu backend đổi bảng làm
gãy query thì test sẽ báo lỗi. Bắt buộc dùng **database trống, dùng một lần**.
