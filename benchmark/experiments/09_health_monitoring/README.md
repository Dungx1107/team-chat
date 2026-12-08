# 10: Health Endpoint Monitoring, Fail-fast và Graceful Degradation

Ngày đo: 03–05/12/2026 · Người đo: Dat
Bản trước: `main` tại `8bf32cc`. Bản sau: nhánh `health-monitoring` (chưa commit lúc đo).
Bảng đầy đủ: [report_summary.md](results/report_summary.md), sinh bằng `summarize.py`.

## Tóm tắt

| Sự cố (500 người dùng) | Bản gốc | Bản cải tiến |
|---|---|---|
| **DB treo** (mạng tới DB mất hết gói tin trong 60 s) | Lỗi lan rộng: `/health` không dùng DB cũng chậm tới 30 s (p50 25 s); 392 request phải chờ quá 5 s; DB sống lại rồi vẫn cần **85 s** mới hết lỗi | Phát hiện sau **~10 s**, sau đó từ chối ngay bằng 503; `/health` vẫn trả lời trong ~20 ms; 137 request chờ quá 5 s; phục hồi sau **15 s** |
| **LiveKit chết** | Bấm gọi nhóm phải chờ ~2,9 s mới báo lỗi | Báo "tạm thời không khả dụng" sau **34 ms**; giao diện hiện băng thông báo. Chat vẫn chạy 100% ở cả hai bản |
| **Backend treo toàn bộ** | **Không bao giờ tự phục hồi** (100% lỗi tới hết lượt đo) | Docker đánh dấu unhealthy sau ~25 s, autoheal khởi động lại, **phục vụ bình thường sau 45 s**, không còn lỗi |
| **Không có sự cố** | p95 1215 ms | p95 1194 ms: **không tốn thêm** về độ trễ, CPU hay RAM |
| **Quá tải 1000 người** (không có sự cố) | | **0 lần báo nhầm "DB down"**: monitor không chặn nhầm request nào |

Ở **800 người** (sát ngưỡng), DB treo: bản gốc 620 request chờ quá 5 s và sau sự cố chỉ ~14
giao dịch DB/s; bản cải tiến 187 request, chạy lại ~102 giao dịch/s, phục hồi vẫn sau **15 s**.

Đánh đổi chính: sau khi DB sống lại, bản cải tiến còn **từ chối thêm ~10 s** (phải thấy DB tốt
2 lần liên tiếp mới mở lại). Với 200 người dùng, bản gốc phục hồi ngay còn bản cải tiến mất 10 s.

## 1. Thiết kế

```
               ┌──────────── HealthMonitor (nền, mỗi 5 s, mỗi phép thử tối đa 2 s, song song) ───┐
               │  database (bắt buộc)  redis  storage  livekit  group_reconciler                  │
               │  2 lần liên tiếp cùng kết quả mới đổi trạng thái (hysteresis)                    │
               └──────────────┬───────────────────────────────────────────────────────────────────┘
                              │ chỉ ĐỌC trạng thái, không I/O
   request ─► CORS ─► FailFast ─► Auth ─► RateLimit ─► router ─► guard theo chức năng ─► ...
                     DB down: 503                              livekit/storage down: 503 riêng chức năng đó
   Docker healthcheck ─► /health/live ─► autoheal khởi động lại container treo
   Frontend ─► /health/ready mỗi 15 s ─► băng thông báo thành phần đang lỗi
```

| Pattern | Áp dụng |
|---|---|
| Health Endpoint Monitoring | `/health/live` (tiến trình còn sống), `/health/ready` (trạng thái từng thành phần) |
| Fail-fast | `FailFastMiddleware`: DB (thành phần bắt buộc) down thì trả 503 + `Retry-After` ngay, không chờ |
| Graceful Degradation | `require_available(...)` trên từng route: LiveKit down chỉ chặn gọi nhóm, storage down chỉ chặn tải tệp |
| Self-healing | Docker healthcheck + `willfarrell/autoheal` (Docker Compose tự nó không khởi động lại container unhealthy) |
| Ports & Adapters | `IHealthCheck` ở domain; mỗi adapter có phép thử nằm cạnh nó trong `infra/` |

Kèm theo: DB `pool_timeout` 30 s → 10 s, thêm `connect_timeout` 5 s và `tcp_user_timeout` 10 s.

## 2. Điều kiện đo

| | |
|---|---|
| Máy | Laptop Windows 11, Docker Desktop; Locust chạy cùng máy (4 tiến trình) |
| Hệ thống | 4 worker, bể kết nối 20 + 30 mỗi worker, Redis, LiveKit, Postgres local + giả lập độ trễ 90 ms (`tc netem`), bằng độ trễ tới Supabase của nhóm (đã kiểm chứng ở thí nghiệm 03, mục 4.6) |
| Dữ liệu | Seed chung: 2000 user, 400 phòng, 100 000 tin. Seed lại, xóa Redis, dựng lại backend trước **mỗi** lượt |
| Tải | Kịch bản `session` của thí nghiệm 03: 20% người dùng chat chủ động, 80% chủ yếu đọc. ~0,057 request/s mỗi người: 500 người ≈ 27 rps |
| Dòng thời gian | 0–60 s mọi người mở app · 60–180 s chat đều (mốc) · **180 s tạo sự cố**, kéo dài 60 s · đo tới 360 s |
| Đầu dò | Một user riêng gọi mỗi 1–2 s: `/health`, danh sách phòng, gửi tin, gọi nhóm (và `/health/ready` ở bản sau) |
| Tài nguyên | Mỗi ~2 s: CPU/RAM container, số kết nối Postgres, giao dịch DB/s (chỉ có ở H0, H2 500 người và H7 bản sau) |
| Lặp | 3 lần mỗi kịch bản (H7b 1 lần), trước/sau chạy xen kẽ. Báo trung vị (thấp nhất–cao nhất) |

### Kịch bản

| Mã | Sự cố | Cách tạo | Người dùng |
|---|---|---|---|
| H0 | Không | | 200, 500 |
| H2 | DB treo (mạng đứt, không phải DB tắt) | `tc netem loss 100%` trên container DB, 60 s | 200, 500, 800 |
| H5 | LiveKit chết khi có 2 cuộc gọi nhóm (4 người) đang diễn ra | `docker stop` LiveKit, 60 s | 500 |
| H7 | Backend treo toàn bộ | `kill -STOP` mọi tiến trình uvicorn, không gỡ | 500 |
| H7b | Một trong 4 worker treo | `kill -STOP` một worker | 500 |
| H8 | Quá tải, không sự cố: kiểm tra báo động nhầm | | 1000 |

Không đo sự cố khi đang quá tải: khi đó không tách được ảnh hưởng của sự cố với của quá tải.
Mức 800 người (H2, đo thêm 05–06/12) là sát ngưỡng chịu tải: theo đo lặp ở thí nghiệm 03 (mục 4.7),
ngưỡng đạt chuẩn p95 < 3 s nằm ở khoảng 700–900 người (800 người: đạt ở một phần các lần đo), bể
kết nối đã đầy 200/200.

## 3. Kết quả

### 3.1 DB treo (H2)

| | 200: trước | 200: sau | 500: trước | 500: sau | 800: trước | 800: sau |
|---|---|---|---|---|---|---|
| Mốc (trước sự cố): p95 | | | 1 202 ms | 1 201 ms | 3 299 ms | 2 739 ms |
| Phát hiện (log monitor) | | 9,9 s | | 10,4 s | | 8,3 s |
| Lúc sự cố: p95 | 60 010 ms | 5 932 ms | 60 031 ms | 9 078 ms | 60 024 ms | 9 254 ms |
| Lúc sự cố: request chờ quá 5 s | 168 | 47 | 392 | 137 | **620** | **187** |
| Lúc sự cố: request được xử lý mỗi giây | 4,5 | 9,8 | 6,6 | 26,4 | 10,5 | 42,8 |
| `/health` (không dùng DB): p50 / chậm nhất | 39 / 30 003 ms | 15 / 93 ms | **25 310** / 30 032 ms | **20** / 5 116 ms | **30 006** / 30 037 ms | **23** / 8 980 ms |
| Sau sự cố: lỗi | 0,00% | 8,23% | 58,40% | 8,42% | 63,77% | 9,27% |
| Sau sự cố: giao dịch DB/s (mốc) | | | 12,8 (81) | 70,1 (82) | 14,3 (138) | 102,0 (134) |
| Phục hồi (lỗi < 2%) | 0 s | 10 s | **85 s** | **15 s** | **65 s** | **15 s** |

- **Lỗi lan rộng ở bản gốc**: request chờ DB giữ chặt kết nối và luồng xử lý, nên cả `/health` vốn
  không dùng DB cũng chậm theo. Ở 500 người, DB sống lại rồi hệ thống vẫn phải xả hết hàng chờ:
  85 s, trong lúc đó DB chỉ xử lý ~13 giao dịch/s thay vì ~81 bình thường.
- **Ở 800 người (sát ngưỡng)**: bản gốc có 620 request chờ quá 5 s (gấp 3,3 lần bản cải tiến; ở 500
  người là 2,9 lần) và sau khi DB sống lại chỉ chạy ~14 giao dịch/s (10% mức bình thường), bản cải
  tiến chạy lại ngay ~102/s (76%). Thời gian phục hồi của bản gốc (65 s, 65–70) không dài hơn mức
  500 người (85 s, 65–90): hai khoảng chồng nhau nên không kết luận được phục hồi chậm hơn theo tải.
  Bản cải tiến vẫn 15 s ở cả 500 và 800 người. Mốc trước sự cố ở 800 người đã chậm (p95 ~3 s ở cả
  hai bản, CPU máy đo có lúc chạm 100%), nên số ở mức này kém chắc hơn 200 và 500.
- Bản cải tiến vẫn có **~10 s đầu** request bị treo tới hết `pool_timeout` (10 s) trước khi monitor
  xác nhận DB down. Đó là lý do p95 lúc sự cố còn 6–9 s chứ không phải vài chục ms.
- Lỗi "sau sự cố" 8% của bản cải tiến là khoảng **10–15 s vẫn trả 503** sau khi DB đã sống lại,
  do cần 2 lần thử tốt liên tiếp (mỗi 5 s). Ở 200 người, bản gốc phục hồi ngay nên đây là thiệt hại
  thuần. Giảm được bằng cách cho 1 lần thử tốt là đủ để mở lại (chưa đo).
- Gửi tin lúc sự cố: 0–3% thành công ở cả hai bản. Không có DB thì không gửi được; khác ở chỗ bản
  cải tiến báo lỗi ngay thay vì để người dùng chờ 30–60 s.

### 3.2 LiveKit chết (H5, 500 người)

| | Trước | Sau |
|---|---|---|
| Phát hiện | | 11,7 s |
| Bấm gọi nhóm lúc sự cố: p50 | 2 926 ms | **34 ms** |
| Gửi tin, chat: thành công / p95 | 100% / 1 149 ms | 100% / 1 160 ms |

Graceful degradation: chỉ chức năng gọi nhóm bị tắt, phần còn lại không bị ảnh hưởng. Cuộc gọi
đang diễn ra vẫn bị ngắt ở cả hai bản (LiveKit chết thì không giữ được media).

### 3.3 Backend treo (H7, 500 người)

| | Trước | Sau |
|---|---|---|
| Docker đánh dấu unhealthy | không (không có healthcheck) | 25 s |
| Phục hồi (lỗi < 2%) | **không bao giờ** | **45 s** (45–50) |
| Sau sự cố: p95 / lỗi | 60 021 ms / 100% | 1 183 ms / 0,00% |

Lần đo đầu, sau khi khởi động lại còn 3–4% lỗi 500. Nguyên nhân là lỗi có sẵn trong `main`, xem
mục 5. Đã sửa và đo lại; kết quả cũ để ở `results/superseded/migration_deadlock/`.

### 3.4 Chi phí lúc bình thường (H0) và báo động nhầm (H8)

| | H0 500: trước | H0 500: sau | H8 1000: trước | H8 1000: sau |
|---|---|---|---|---|
| p50 / p95 / p99 | 603 / 1215 / 1453 ms | 591 / 1194 / 1356 ms | 690 / 3987 / 5701 ms | 697 / 3668 / 4788 ms |
| Lỗi | 0,00% | 0,00% | 0,01% | 0,02% |
| CPU backend (TB, % một nhân) | 120% | 120% | | |
| RAM backend (max) | 489 MiB | 500 MiB | | |
| DB bị báo down | | 0 | | **0** |
| DB báo degraded (bể kết nối đầy, chậm) | | 0 | | 4 |

- Monitor thêm 1 kết nối DB mỗi worker và ~0,8 truy vấn `SELECT 1`/giây (4 worker × 1 lần/5 s):
  không thấy khác biệt đo được. RAM +11 MiB.
- Ở 1000 người (quá sức chịu ~500 người), monitor thấy DB chậm, bể kết nối đầy và báo **degraded**,
  nhưng **degraded không chặn request**, chỉ down mới chặn. Không có lần nào báo nhầm down.

### 3.5 Điểm mù đã biết: một worker treo (H7b, 1 lần)

Không phát hiện được ở cả hai bản. Docker healthcheck hỏi `/health/live`; 3 worker còn lại vẫn trả
lời nên container vẫn "healthy". Request rơi vào worker treo thì chờ tới timeout. Cần healthcheck
cho từng worker (hoặc mỗi worker một container) mới phát hiện được.

## 4. Đánh đổi và hạn chế của thiết kế

- **~10 s phát hiện**: với chu kỳ 5 s và 2 lần liên tiếp, request trong 10 s đầu vẫn bị treo.
  Rút chu kỳ thì phát hiện nhanh hơn nhưng thử DB nhiều hơn.
- **~10–15 s từ chối thêm** sau khi thành phần sống lại (như trên).
- Fail-fast chỉ giúp người dùng **biết lỗi sớm** và giữ phần không liên quan chạy được; không làm
  chức năng cần DB chạy được khi DB chết. DB không có bản dự phòng.
- Monitor của mỗi worker chạy riêng; 4 worker có thể đổi trạng thái lệch nhau vài giây.
- `/health/ready` công khai (qua nginx) nhưng chỉ ghi tên lỗi, không lộ địa chỉ hay thông tin kết nối.

## 5. Phát hiện cho nhóm

- **Deadlock khi backend khởi động lại lúc đang có tải** (có sẵn trong `main`): mỗi worker chạy lại
  các lệnh `ALTER TABLE` lúc khởi động. `ALTER TABLE` luôn xin khóa độc quyền bảng (kể cả
  `ADD COLUMN IF NOT EXISTS`), nên xung đột với request của worker đã lên trước (124 lần
  `DeadlockDetected` trong một lượt đo). Ảnh hưởng mọi lần deploy hoặc restart khi có người dùng.
  Đã sửa trong nhánh này (`app/infra/db/startup_migrations.py`): một worker chạy tại một thời điểm,
  mỗi lệnh chỉ chạy một lần (ghi vào bảng `startup_migrations`), các câu `ALTER` giữ nguyên.
  Thêm lệnh mới: thêm vào cuối danh sách trong `main.py`.
- **Deadlock giữa gửi tin và tạo cuộc gọi nhóm trong cùng một phòng**: hai thao tác khóa
  `users`/`rooms` theo thứ tự ngược nhau. Đầu dò phải dùng hai user ở hai phòng khác nhau để tránh.
- Client Redis của rate limiter không đặt `socket_timeout`: Redis treo (không phải chết) có thể làm
  request treo theo.

## 6. Hạn chế của phép đo

- Locust và hệ thống chạy cùng một laptop. Hai lượt bị máy làm hỏng (máy tạm dừng, máy bị chiếm tài
  nguyên: Redis, LiveKit cũng chậm bất thường) đã bị loại và đo lại; kết quả hỏng để ở
  `results/invalid/`. Docker Desktop tự tắt hai lần giữa đợt đo; các lượt dở dang không được lưu.
- Số liệu tài nguyên phía Postgres **không thấy** hàng chờ khi mạng tới DB bị cắt (truy vấn không
  tới được DB, chỉ kẹt trong bể kết nối của backend). Bằng chứng lỗi lan rộng là độ trễ `/health`
  và thời gian phục hồi. Muốn thấy hàng chờ cần chỉ số bể kết nối trong backend.
- Sự cố DB chỉ đo kiểu "mạng đứt". DB tắt hẳn (từ chối kết nối ngay) thì bản gốc cũng lỗi nhanh,
  khác biệt sẽ nhỏ hơn.
- Các lượt H2 200, H5, H7b, H8 của bản sau chạy trước khi sửa lỗi migration; phần sửa chỉ ảnh hưởng
  lúc khởi động (trước khi đo) nên không đo lại.
- H7b chỉ 1 lần.

## Chạy lại

```bash
git worktree add ../team-chat-main-wt 8bf32cc          # bản trước
cd benchmark/experiments/09_health_monitoring
python run_all.py --before-repo ../../../../team-chat-main-wt   # bỏ qua lượt đã có kết quả
python summarize.py > results/report_summary.md
```

H5 cần binary `lk` đặt tại `benchmark/experiments/05_group_sfu/bin/lk` và `LIVEKIT_*` trong `.env`. Binary này không có sẵn trong repository; các file kết quả SFU không bao gồm công cụ tạo tải.

## Tệp kết quả (`results/`)

| Tệp | Nội dung |
|---|---|
| `{kịch bản}_u{người}_{before,after}_r{lần}.json` | Mốc thời gian, đầu dò, log monitor, log autoheal, tài nguyên |
| `..._samples.json.gz` | Từng request của Locust |
| `..._locust.log` | Log Locust |
| `run_all.log` | Nhật ký toàn bộ đợt đo |
| `superseded/` | Kết quả đã được thay: H7 trước khi sửa migration; H0, H2 500 người chưa ghi tài nguyên |
| `invalid/` | Hai lượt hỏng do máy |
