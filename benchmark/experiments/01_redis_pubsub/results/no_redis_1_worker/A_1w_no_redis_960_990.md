# Kịch bản & môi trường đo: A_1w_no_redis_960_990

- Ngày đo: 2026-12-04T05:27:02+00:00 · commit: b744184+dirty
- Biến thể: **A_1w_no_redis_960_990** · worker backend (khai báo): **1** · ghi chú: -

## Mô hình tải
- Preset: `stress` — ép tải: 5 người gửi/phòng, 1 tin/giây/người (như kịch bản send cũ, nhưng có nhận qua WS)
- Mỗi user mở **1 WebSocket** và subscribe **1 phòng** của nhóm; nhóm 10 người ⇒ mỗi tin tới 10 người nhận
- Mỗi phòng có **1 người gửi**, mỗi người **60 tin/phút** (Poisson, vòng hở = không chờ server trả lời); người còn lại chỉ nhận
- Thời gian: kết nối 100/s → warmup 5.0s (không tính) → đo 30.0s → chờ nhận nốt 5.0s; nghỉ 15.0s giữa các mức
- Tin nhắn có dấu `bench|run|phòng|người gửi|seq|giờ` để dò trong frame WS; POST timeout 30s
- Ngưỡng 'nghẽn': e2e p95 > 1000 ms, hoặc nhận < 99%, hoặc POST lỗi > 1.0%, hoặc WS lỗi/ngắt

## Tải kế hoạch theo mức

| User | WS | Phòng hoạt động | Người gửi | POST/s | Frame nhận/s | Tin gửi/người/phút (TB mọi user) | Frame nhận/user/phút |
|---|---|---|---|---|---|---|---|
| 960 | 960 | 96 | 96 | 96.0 | 960.0 | 6.0 | 60 |
| 970 | 970 | 97 | 97 | 97.0 | 970.0 | 6.0 | 60 |
| 980 | 980 | 98 | 98 | 98.0 | 980.0 | 6.0 | 60 |
| 990 | 990 | 99 | 99 | 99.0 | 990.0 | 6.0 | 60 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 4 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1'] env=['STORAGE_BACKEND=local', 'CACHE_ENABLED=true', 'CACHE_BACKEND=redis', 'DB_POOL_SIZE=20', 'DB_MAX_OVERFLOW=30', 'CACHE_TTL_SECONDS=60']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 960 | 93.77 | 38.6 ms | 2.33% | 100.0% | 0.0% | 0.0% | 99.5% | 13.2 | 34.7 | 49.3 | 0.8 | 0/0 | NGHẼN |
| 970 | 41.0 | 30.0 ms | 57.75% | 100.0% | 0.0% | 0.0% | 99.6% | 9.1 | 27.0 | 35.1 | 1.2 | 0/0 | NGHẼN |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 960 | teamchat_bench_backend | 71.0% | 80.3% | 162.0 | 162.9 | 27.0 | 190.0 |
| 960 | teamchat_bench_db | 21.2% | 26.2% | 94.2 | 95.0 | 17.0 | 12.4 |
| 960 | teamchat_bench_redis | 1.1% | 1.3% | 6.4 | 6.8 | 0.66 | 0.37 |
| 960 | host | 12.8% | 14.2% | 10726.0 | 10791.4 | 0.0 | 0.0 |
| 970 | teamchat_bench_backend | 37.1% | 49.8% | 161.5 | 162.2 | 13.0 | 90.0 |
| 970 | teamchat_bench_db | 10.9% | 12.8% | 94.8 | 97.7 | 7.0 | 6.0 |
| 970 | teamchat_bench_redis | 0.9% | 1.2% | 5.8 | 6.6 | 0.32 | 0.16 |
| 970 | host | 8.0% | 9.4% | 10636.7 | 10680.5 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 960 | 6694 | 0.31 | 0.03 |
| 970 | 2921 | 0.13 | 0.01 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 960 | 21 | 21 |
| 970 | 21 | 21 |

> **Chẩn đoán (960 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 163780, 'room.summary_updated': 163780}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.

> **Chẩn đoán (970 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 70010, 'room.summary_updated': 70010}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.
