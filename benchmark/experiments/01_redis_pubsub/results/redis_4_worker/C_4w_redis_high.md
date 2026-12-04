# Kịch bản & môi trường đo: C_4w_redis_high

- Ngày đo: 2026-12-04T06:51:52+00:00 · commit: b744184+dirty
- Biến thể: **C_4w_redis_high** · worker backend (khai báo): **4** · ghi chú: -

## Mô hình tải
- Preset: `stress` — ép tải: 5 người gửi/phòng, 1 tin/giây/người (như kịch bản send cũ, nhưng có nhận qua WS)
- Mỗi user mở **1 WebSocket** và subscribe **1 phòng** của nhóm; nhóm 50 người ⇒ mỗi tin tới 50 người nhận
- Mỗi phòng có **5 người gửi**, mỗi người **60 tin/phút** (Poisson, vòng hở = không chờ server trả lời); người còn lại chỉ nhận
- Thời gian: kết nối 100/s → warmup 5.0s (không tính) → đo 20.0s → chờ nhận nốt 5.0s; nghỉ 15.0s giữa các mức
- Tin nhắn có dấu `bench|run|phòng|người gửi|seq|giờ` để dò trong frame WS; POST timeout 30s
- Ngưỡng 'nghẽn': e2e p95 > 1000 ms, hoặc nhận < 99%, hoặc POST lỗi > 1.0%, hoặc WS lỗi/ngắt

## Tải kế hoạch theo mức

| User | WS | Phòng hoạt động | Người gửi | POST/s | Frame nhận/s | Tin gửi/người/phút (TB mọi user) | Frame nhận/user/phút |
|---|---|---|---|---|---|---|---|
| 2500 | 2500 | 50 | 250 | 250.0 | 12500.0 | 6.0 | 300 |
| 3000 | 3000 | 60 | 300 | 300.0 | 15000.0 | 6.0 | 300 |
| 3500 | 3500 | 70 | 350 | 350.0 | 17500.0 | 6.0 | 300 |
| 4000 | 4000 | 80 | 400 | 400.0 | 20000.0 | 6.0 | 300 |
| 4500 | 4500 | 90 | 450 | 450.0 | 22500.0 | 6.0 | 300 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 8 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4'] env=['DB_MAX_OVERFLOW=30', 'CACHE_BACKEND=redis', 'CACHE_TTL_SECONDS=60', 'DB_POOL_SIZE=20', 'CACHE_ENABLED=true', 'STORAGE_BACKEND=local']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2500 | 252.8 | 63.1 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.2% | 19.6 | 59.3 | 123.4 | 7.0 | 0/0 | ổn |
| 3000 | 296.2 | 86.1 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.1% | 25.7 | 80.2 | 173.4 | 10.7 | 0/0 | ổn |
| 3500 | 340.65 | 418.2 ms | 2.2% | 100.0% | 0.0% | 0.0% | 94.5% | 159.4 | 379.8 | 491.6 | 106.9 | 0/0 | NGHẼN |
| 4000 | 0.0 | - ms | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% | - | - | - | - | 391/0 | NGHẼN |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 2500 | teamchat_bench_backend | 294.7% | 330.0% | 583.9 | 585.1 | 79.1 | 360.0 |
| 2500 | teamchat_bench_db | 67.3% | 74.6% | 162.8 | 169.0 | 30.8 | 21.61 |
| 2500 | teamchat_bench_redis | 4.8% | 5.3% | 7.1 | 7.8 | 10.53 | 31.8 |
| 2500 | host | 45.4% | 51.1% | 11753.8 | 11826.9 | 0.0 | 0.0 |
| 3000 | teamchat_bench_backend | 345.2% | 420.5% | 610.3 | 612.4 | 92.0 | 416.0 |
| 3000 | teamchat_bench_db | 78.6% | 92.9% | 178.4 | 188.2 | 35.6 | 25.0 |
| 3000 | teamchat_bench_redis | 5.3% | 6.0% | 8.1 | 8.5 | 12.1 | 37.2 |
| 3000 | host | 48.4% | 57.2% | 11883.4 | 12011.6 | 0.0 | 0.0 |
| 3500 | teamchat_bench_backend | 432.8% | 447.4% | 658.0 | 667.7 | 103.0 | 480.0 |
| 3500 | teamchat_bench_db | 102.8% | 116.0% | 244.5 | 251.3 | 41.0 | 28.6 |
| 3500 | teamchat_bench_redis | 5.7% | 6.3% | 8.8 | 9.2 | 13.6 | 42.0 |
| 3500 | host | 61.8% | 63.2% | 12056.6 | 12162.8 | 0.0 | 0.0 |
| 4000 | teamchat_bench_backend | 6.3% | 7.5% | 669.3 | 669.8 | 6.0 | 0.0 |
| 4000 | teamchat_bench_db | 0.7% | 2.3% | 235.0 | 235.5 | 0.0 | 0.0 |
| 4000 | teamchat_bench_redis | 0.3% | 0.4% | 7.3 | 7.8 | 0.0 | 0.0 |
| 4000 | host | 4.3% | 5.4% | 11852.7 | 11876.1 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 2500 | 29093 | 10.95 | 41.37 |
| 3000 | 35759 | 13.27 | 50.4 |
| 3500 | 40913 | 15.36 | 58.43 |
| 4000 | 7220 | 1.49 | 5.98 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 2500 | 1 | 52 |
| 3000 | 52 | 56 |
| 3500 | 56 | 73 |
| 4000 | 73 | 73 |

> **Chẩn đoán (2500 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 317150, 'room.summary_updated': 317150}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (3000 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 370650, 'room.summary_updated': 370650}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (3500 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 427150, 'room.summary_updated': 427150}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.
