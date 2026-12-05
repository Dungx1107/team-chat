# Kịch bản & môi trường đo: A_1w_no_redis_700_900

- Ngày đo: 2026-12-04T05:19:58+00:00 · commit: b744184+dirty
- Biến thể: **A_1w_no_redis_700_900** · worker backend (khai báo): **1** · ghi chú: -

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
| 700 | 700 | 14 | 70 | 70.0 | 3500.0 | 6.0 | 300 |
| 800 | 800 | 16 | 80 | 80.0 | 4000.0 | 6.0 | 300 |
| 900 | 900 | 18 | 90 | 90.0 | 4500.0 | 6.0 | 300 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 4 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1'] env=['STORAGE_BACKEND=local', 'CACHE_ENABLED=true', 'CACHE_BACKEND=redis', 'DB_POOL_SIZE=20', 'DB_MAX_OVERFLOW=30', 'CACHE_TTL_SECONDS=60']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 700 | 73.33 | 47.0 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.8% | 13.1 | 42.8 | 132.0 | 1.5 | 0/0 | ổn |
| 800 | 83.77 | 42.7 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.9% | 13.4 | 39.2 | 61.5 | 1.4 | 0/0 | ổn |
| 900 | 90.67 | 47.0 ms | 0.0% | 100.0% | 0.0% | 0.0% | 99.8% | 13.6 | 42.9 | 103.9 | 1.4 | 0/0 | ổn |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 700 | teamchat_bench_backend | 60.1% | 70.1% | 160.2 | 162.3 | 22.3 | 158.0 |
| 700 | teamchat_bench_db | 18.3% | 21.0% | 88.2 | 88.6 | 13.9 | 9.8 |
| 700 | teamchat_bench_redis | 1.1% | 1.3% | 6.4 | 6.9 | 0.54 | 0.3 |
| 700 | host | 10.8% | 15.2% | 10656.6 | 10697.5 | 0.0 | 0.0 |
| 800 | teamchat_bench_backend | 64.5% | 78.3% | 160.3 | 160.9 | 25.0 | 178.0 |
| 800 | teamchat_bench_db | 19.3% | 21.6% | 90.0 | 90.5 | 15.7 | 11.0 |
| 800 | teamchat_bench_redis | 1.2% | 1.3% | 6.0 | 6.5 | 0.6 | 0.33 |
| 800 | host | 10.7% | 12.0% | 10679.1 | 10694.2 | 0.0 | 0.0 |
| 900 | teamchat_bench_backend | 68.0% | 79.3% | 161.9 | 162.5 | 27.0 | 188.0 |
| 900 | teamchat_bench_db | 20.5% | 24.6% | 91.6 | 92.4 | 16.8 | 11.9 |
| 900 | teamchat_bench_redis | 1.2% | 1.3% | 6.3 | 6.9 | 0.64 | 0.36 |
| 900 | host | 11.3% | 12.4% | 10708.5 | 10730.2 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 700 | 5160 | 0.24 | 0.02 |
| 800 | 5872 | 0.27 | 0.03 |
| 900 | 6430 | 0.3 | 0.03 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 700 | 21 | 21 |
| 800 | 21 | 21 |
| 900 | 21 | 21 |

> **Chẩn đoán (700 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 126900, 'room.summary_updated': 126900}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (800 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 144750, 'room.summary_updated': 144750}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (900 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 158450, 'room.summary_updated': 158450}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.
