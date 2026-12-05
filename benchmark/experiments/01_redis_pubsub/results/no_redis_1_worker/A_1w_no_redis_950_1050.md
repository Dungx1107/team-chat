# Kịch bản & môi trường đo: A_1w_no_redis_950_1050

- Ngày đo: 2026-12-04T05:24:10+00:00 · commit: b744184+dirty
- Biến thể: **A_1w_no_redis_950_1050** · worker backend (khai báo): **1** · ghi chú: -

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
| 1000 | 1000 | 20 | 100 | 100.0 | 5000.0 | 6.0 | 300 |
| 1050 | 1050 | 21 | 105 | 105.0 | 5250.0 | 6.0 | 300 |

## Tài nguyên đã cấp
- Host: Linux-7.0.0-44-generic-x86_64-with-glibc2.43 · 12 nhân logic · 24.4 GB RAM
- Docker: 12 CPU · 24.4 GB RAM · Locust/máy phát tải: 4 tiến trình (chung máy)
- `teamchat_bench_backend`: cpu_limit=None mem_limit_mb=None cmd=['sh', '-c', 'uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1'] env=['STORAGE_BACKEND=local', 'CACHE_ENABLED=true', 'CACHE_BACKEND=redis', 'DB_POOL_SIZE=20', 'DB_MAX_OVERFLOW=30', 'CACHE_TTL_SECONDS=60']
- `teamchat_bench_db`: cpu_limit=None mem_limit_mb=None cmd=['postgres', '-c', 'shared_preload_libraries=pg_stat_statements', '-c', 'pg_stat_statements.track=all', '-c', 'max_connections=300'] env=[]
- `teamchat_bench_redis`: cpu_limit=None mem_limit_mb=None cmd=['redis-server'] env=[]

## Kết quả theo mức

| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 950 | 94.7 | 54.3 ms | 0.46% | 100.0% | 0.0% | 0.0% | 99.7% | 14.3 | 48.1 | 85.9 | 1.4 | 0/0 | ổn |
| 1000 | 0.0 | - ms | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% | - | - | - | - | 27/0 | NGHẼN |

## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)

| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |
|---|---|---|---|---|---|---|---|
| 950 | teamchat_bench_backend | 70.4% | 80.4% | 162.4 | 162.9 | 28.0 | 200.0 |
| 950 | teamchat_bench_db | 21.4% | 25.4% | 93.1 | 93.5 | 18.0 | 12.3 |
| 950 | teamchat_bench_redis | 1.1% | 1.3% | 6.1 | 6.8 | 0.59 | 0.33 |
| 950 | host | 11.8% | 13.2% | 10741.3 | 10755.9 | 0.0 | 0.0 |
| 1000 | teamchat_bench_backend | 3.3% | 4.7% | 161.1 | 161.7 | 3.0 | 0.0 |
| 1000 | teamchat_bench_db | 0.8% | 2.2% | 92.6 | 93.5 | 0.0 | 0.0 |
| 1000 | teamchat_bench_redis | 0.8% | 1.0% | 4.6 | 4.9 | 0.0 | 0.0 |
| 1000 | host | 3.6% | 4.1% | 10675.2 | 10680.2 | 0.0 | 0.0 |

## Redis trong cửa sổ đo

| User | Lệnh | Byte vào (MB) | Byte ra (MB) |
|---|---|---|---|
| 950 | 6019 | 0.28 | 0.03 |
| 1000 | 2 | 0.0 | 0.0 |

## Kết nối PostgreSQL (pg_stat_activity)

| User | Trước mức | Sau mức |
|---|---|---|
| 950 | 21 | 21 |
| 1000 | 21 | 21 |

> **Chẩn đoán (950 user):** Nội dung tin xuất hiện trong 2 loại event {'message.created': 164050, 'room.summary_updated': 164050}: đây là các event KHÁC nhau cùng mang nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.
