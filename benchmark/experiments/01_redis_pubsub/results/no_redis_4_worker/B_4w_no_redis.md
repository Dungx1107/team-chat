# Kịch bản & môi trường đo: B_4w_no_redis

- Ngày đo: 2026-12-04T06:19:43+00:00 · commit: b744184+dirty
- Biến thể: **B_4w_no_redis** · worker backend (khai báo): **4** · ghi chú: -

## Mô hình tải
- Preset: `stress` — ép tải: 5 người gửi/phòng, 1 tin/giây/người (như kịch bản send cũ, nhưng có nhận qua WS)
- Mỗi user mở **1 WebSocket** và subscribe **1 phòng** của nhóm; nhóm 50 người ⇒ mỗi tin tới 50 người nhận
- Mỗi phòng có **5 người gửi**, mỗi người **60 tin/phút** (Poisson, vòng hở = không chờ server trả lời); người còn lại chỉ nhận
- Thời gian: kết nối 100/s → warmup 5.0s (không tính) → đo 30.0s → chờ nhận nốt 5.0s; nghỉ 10.0s giữa các mức
- Tin nhắn có dấu `bench|run|phòng|người gửi|seq|giờ` để dò trong frame WS; POST timeout 30s
- Ngưỡng 'nghẽn': e2e p95 > 1000 ms, hoặc nhận < 99%, hoặc POST lỗi > 1.0%, hoặc WS lỗi/ngắt

## Tải kế hoạch theo mức

| User | WS | Phòng hoạt động | Người gửi | POST/s | Frame nhận/s | Tin gửi/người/phút (TB mọi user) | Frame nhận/user/phút |
|---|---|---|---|---|---|---|---|
| 50 | 50 | 1 | 5 | 5.0 | 250.0 | 6.0 | 300 |
| 200 | 200 | 4 | 20 | 20.0 | 1000.0 | 6.0 | 300 |
| 600 | 600 | 12 | 60 | 60.0 | 3000.0 | 6.0 | 300 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 4 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4'] env=['DB_POOL_SIZE=20', 'STORAGE_BACKEND=local', 'CACHE_ENABLED=true', 'CACHE_BACKEND=redis', 'DB_MAX_OVERFLOW=30', 'CACHE_TTL_SECONDS=60']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 50 | 4.3 | 66.1 ms | 0.0% | 14.7% | 85.3% | 0.0% | 100.0% | 40.6 | 65.1 | 92.1 | 0.6 | 0/0 | NGHẼN |
| 200 | 17.37 | 69.0 ms | 0.0% | 28.8% | 71.2% | 0.0% | 99.3% | 8.6 | 66.5 | 82.3 | 0.8 | 0/0 | NGHẼN |
| 600 | 60.4 | 14.1 ms | 0.0% | 25.9% | 74.1% | 0.0% | 100.0% | 8.3 | 13.1 | 19.7 | 0.5 | 0/0 | NGHẼN |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 50 | teamchat_bench_backend | 4.6% | 9.3% | 456.8 | 457.9 | 0.74 | 1.97 |
| 50 | teamchat_bench_db | 2.1% | 4.1% | 43.7 | 45.1 | 0.7 | 0.54 |
| 50 | teamchat_bench_redis | 0.5% | 1.0% | 5.4 | 6.0 | 0.04 | 0.02 |
| 50 | host | 3.1% | 4.7% | 10731.8 | 10759.8 | 0.0 | 0.0 |
| 200 | teamchat_bench_backend | 14.4% | 27.0% | 469.6 | 470.7 | 3.16 | 11.96 |
| 200 | teamchat_bench_db | 5.3% | 10.1% | 56.9 | 57.6 | 2.81 | 2.1 |
| 200 | teamchat_bench_redis | 0.6% | 0.9% | 5.7 | 6.3 | 0.16 | 0.07 |
| 200 | host | 4.5% | 5.6% | 10785.8 | 10813.8 | 0.0 | 0.0 |
| 600 | teamchat_bench_backend | 38.5% | 56.3% | 489.7 | 490.6 | 11.71 | 42.5 |
| 600 | teamchat_bench_db | 13.0% | 17.9% | 70.9 | 72.1 | 10.8 | 7.93 |
| 600 | teamchat_bench_redis | 0.9% | 1.1% | 6.0 | 6.6 | 0.53 | 0.24 |
| 600 | host | 8.4% | 12.5% | 10882.1 | 10940.7 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 50 | 341 | 0.02 | 0.0 |
| 200 | 1320 | 0.06 | 0.01 |
| 600 | 4254 | 0.2 | 0.02 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 50 | 5 | 6 |
| 200 | 6 | 10 |
| 600 | 10 | 15 |

> **Chẩn đoán (50 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 1168, 'room.summary_updated': 1168}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (50 user):** Tỉ lệ nhận thấp ổn định: nếu chạy nhiều worker mà không có Redis, mỗi tin chỉ tới người cùng worker (~1/số worker).

> **Chẩn đoán (200 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 9216, 'room.summary_updated': 9216}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (200 user):** Tỉ lệ nhận thấp ổn định: nếu chạy nhiều worker mà không có Redis, mỗi tin chỉ tới người cùng worker (~1/số worker).

> **Chẩn đoán (600 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 27153, 'room.summary_updated': 27153}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (600 user):** Tỉ lệ nhận thấp ổn định: nếu chạy nhiều worker mà không có Redis, mỗi tin chỉ tới người cùng worker (~1/số worker).
