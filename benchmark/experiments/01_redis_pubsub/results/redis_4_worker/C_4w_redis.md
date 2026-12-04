# Kịch bản & môi trường đo: C_4w_redis

- Ngày đo: 2026-12-04T06:39:24+00:00 · commit: b744184+dirty
- Biến thể: **C_4w_redis** · worker backend (khai báo): **4** · ghi chú: -

## Mô hình tải
- Preset: `stress` — ép tải: 5 người gửi/phòng, 1 tin/giây/người (như kịch bản send cũ, nhưng có nhận qua WS)
- Mỗi user mở **1 WebSocket** và subscribe **1 phòng** của nhóm; nhóm 50 người ⇒ mỗi tin tới 50 người nhận
- Mỗi phòng có **5 người gửi**, mỗi người **60 tin/phút** (Poisson, vòng hở = không chờ server trả lời); người còn lại chỉ nhận
- Thời gian: kết nối 100/s → warmup 5.0s (không tính) → đo 30.0s → chờ nhận nốt 5.0s; nghỉ 15.0s giữa các mức
- Tin nhắn có dấu `bench|run|phòng|người gửi|seq|giờ` để dò trong frame WS; POST timeout 30s
- Ngưỡng 'nghẽn': e2e p95 > 1000 ms, hoặc nhận < 99%, hoặc POST lỗi > 1.0%, hoặc WS lỗi/ngắt

## Tải kế hoạch theo mức

| User | WS | Phòng hoạt động | Người gửi | POST/s | Frame nhận/s | Tin gửi/người/phút (TB mọi user) | Frame nhận/user/phút |
|---|---|---|---|---|---|---|---|
| 950 | 950 | 19 | 95 | 95.0 | 4750.0 | 6.0 | 300 |
| 1200 | 1200 | 24 | 120 | 120.0 | 6000.0 | 6.0 | 300 |
| 1500 | 1500 | 30 | 150 | 150.0 | 7500.0 | 6.0 | 300 |
| 2000 | 2000 | 40 | 200 | 200.0 | 10000.0 | 6.0 | 300 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 4 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4'] env=['CACHE_ENABLED=true', 'STORAGE_BACKEND=local', 'CACHE_BACKEND=redis', 'DB_POOL_SIZE=20', 'DB_MAX_OVERFLOW=30', 'CACHE_TTL_SECONDS=60']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 950 | 97.4 | 24.7 ms | 0.0% | 100.0% | 0.0% | 0.0% | 100.0% | 9.9 | 23.5 | 32.0 | 3.1 | 0/0 | ổn |
| 1200 | 121.1 | 18.7 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.9% | 10.1 | 17.6 | 30.1 | 3.1 | 0/0 | ổn |
| 1500 | 150.1 | 20.9 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.8% | 10.8 | 19.4 | 27.7 | 3.2 | 0/0 | ổn |
| 2000 | 196.77 | 26.3 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.7% | 12.4 | 24.5 | 34.4 | 3.7 | 0/0 | ổn |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 950 | teamchat_bench_backend | 96.3% | 108.1% | 504.4 | 505.0 | 47.5 | 212.0 |
| 950 | teamchat_bench_db | 22.3% | 24.3% | 69.4 | 74.3 | 17.15 | 12.85 |
| 950 | teamchat_bench_redis | 2.1% | 2.4% | 5.8 | 6.4 | 6.78 | 18.86 |
| 950 | host | 15.1% | 16.3% | 10996.7 | 11036.1 | 0.0 | 0.0 |
| 1200 | teamchat_bench_backend | 116.4% | 140.2% | 525.1 | 525.8 | 58.8 | 264.0 |
| 1200 | teamchat_bench_db | 26.4% | 29.5% | 77.6 | 79.8 | 21.3 | 16.0 |
| 1200 | teamchat_bench_redis | 2.4% | 2.7% | 6.1 | 6.6 | 8.3 | 23.4 |
| 1200 | host | 17.8% | 20.7% | 11114.4 | 11189.0 | 0.0 | 0.0 |
| 1500 | teamchat_bench_backend | 147.9% | 175.0% | 546.3 | 546.7 | 72.0 | 327.0 |
| 1500 | teamchat_bench_db | 33.9% | 40.8% | 87.7 | 90.5 | 26.6 | 19.8 |
| 1500 | teamchat_bench_redis | 2.9% | 3.2% | 6.6 | 7.0 | 10.1 | 29.2 |
| 1500 | host | 21.7% | 25.0% | 11172.5 | 11239.1 | 0.0 | 0.0 |
| 2000 | teamchat_bench_backend | 194.3% | 215.4% | 560.4 | 561.1 | 94.0 | 430.0 |
| 2000 | teamchat_bench_db | 44.3% | 48.7% | 98.2 | 101.7 | 35.6 | 25.8 |
| 2000 | teamchat_bench_redis | 3.5% | 3.8% | 6.6 | 7.3 | 13.0 | 38.0 |
| 2000 | host | 28.8% | 31.5% | 11261.8 | 11322.0 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 950 | 15761 | 5.85 | 22.13 |
| 1200 | 18965 | 7.2 | 27.26 |
| 1500 | 23735 | 9.04 | 34.28 |
| 2000 | 31793 | 12.04 | 45.68 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 950 | 5 | 15 |
| 1200 | 15 | 17 |
| 1500 | 17 | 20 |
| 2000 | 20 | 23 |

> **Chẩn đoán (950 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 168400, 'room.summary_updated': 168400}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (1200 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 210050, 'room.summary_updated': 210050}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (1500 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 262800, 'room.summary_updated': 262800}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (2000 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 345450, 'room.summary_updated': 345450}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.
