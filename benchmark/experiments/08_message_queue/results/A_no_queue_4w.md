# Đo queue tin nhắn: A_no_queue_4w

- Ngày đo: 2026-12-05T05:39:58+00:00 · commit: 0954d35+dirty · ghi chú: No Queue (Sync DB), 4 workers
- Queue: **TẮT** · worker backend: **4** · cấu hình: `{'DB_POOL_SIZE': '20', 'DB_MAX_OVERFLOW': '30', 'MESSAGE_CONSUMER_CONCURRENCY': '8', 'ENABLE_MESSAGE_QUEUE': 'false', 'MAX_QUEUE_SIZE': '10000', 'ENABLE_REDIS_PUBSUB': 'true', 'RATE_LIMIT_MSG_PER_MINUTE': '100000'}` · Redis appendonly: `no`
- Không gây sự cố

## Kịch bản (stress, vòng hở, Poisson)
- 1 người quan sát/nhóm nghe cả phòng, 49 người gửi/nhóm vào phòng nhà; warmup 10s không tính; chờ xả tối đa 180s; POST timeout 30s; dọn dữ liệu đo sau mỗi mức: có

| User | Người gửi | Pha | Giây | Tin/giây/người | Tổng tin/giây (kế hoạch) | Tin/người/phút (TB mọi user) |
|---|---|---|---|---|---|---|
| 100 | 98 | base | 20.0 | 0.5 | 49.0 | 29.4 |
| 100 | 98 | burst | 30.0 | 3.0 | 294.0 | 176.4 |
| 100 | 98 | recover | 20.0 | 0.5 | 49.0 | 29.4 |
| 300 | 294 | base | 20.0 | 0.5 | 147.0 | 29.4 |
| 300 | 294 | burst | 30.0 | 3.0 | 882.0 | 176.4 |
| 300 | 294 | recover | 20.0 | 0.5 | 147.0 | 29.4 |
| 500 | 490 | base | 20.0 | 0.5 | 245.0 | 29.4 |
| 500 | 490 | burst | 30.0 | 3.0 | 1470.0 | 176.4 |
| 500 | 490 | recover | 20.0 | 0.5 | 245.0 | 29.4 |

## 100 người dùng

| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |
|---|---|---|---|---|---|---|---|
| base | 49.8 | 49.8 | 0.0 | 21.6/34.5/40.8 | 20.8/32.5/40.6 | 51.7 | {'201': 995} |
| burst | 294.8 | 294.8 | 0.0 | 13.9/31.8/47.4 | 13.0/29.6/48.6 | 292.8 | {'201': 8845} |
| recover | 50.0 | 50.0 | 0.0 | 18.8/34.3/41.4 | 17.9/32.6/38.8 | 50.4 | {'201': 1000} |

- **DB**: 11325 tin (đã nhận 10840) · MẤT 0 · TRÙNG 0 · ghi trung bình 159.9/s
- **Xả queue**: xong sau 0.8s kể từ hết tải · độ sâu đỉnh 0 (đang xử lý 0, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB None ms
- **Bộ đếm server**: {}
- **Người quan sát**: 2 nối · nhận 10840/10840 · frame trùng 0 · sai thứ tự 47
- **Postgres**: kết nối đỉnh 28 (TB 19.1)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 139.1% | 263.1% | 468.7 |
| load | teamchat_bench_db | 45.0% | 79.0% | 174.0 |
| load | teamchat_bench_redis | 5.7% | 7.9% | 10.6 |
| load | host | 19.1% | 33.5% | 11178.1 |
| drain | teamchat_bench_backend | 42.9% | 42.9% | 467.4 |
| drain | teamchat_bench_db | 16.3% | 16.3% | 174.1 |
| drain | teamchat_bench_redis | 3.7% | 3.7% | 9.4 |
| drain | host | 9.2% | 9.2% | 11168.7 |

> **Chẩn đoán (100 user):** 47 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.

## 300 người dùng

| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |
|---|---|---|---|---|---|---|---|
| base | 151.2 | 151.2 | 0.0 | 10.0/21.0/31.8 | 9.4/19.9/30.7 | 152.9 | {'201': 3023} |
| burst | 882.8 | 668.6 | 24.26 | 2777.5/27567.6/30478.6 | 2642.6/27537.0/30465.1 | 456.2 | {'201': 20058, 'timeout': 4686, 'ServerDisconnectedError': 1739} |
| recover | 141.5 | 97.3 | 31.24 | 290.7/2415.4/2884.3 | 271.9/2316.2/2785.0 | 422.9 | {'201': 1946, 'ServerDisconnectedError': 884} |

- **DB**: 26689 tin (đã nhận 25027) · MẤT 0 · TRÙNG 0 · ghi trung bình 365.1/s
- **Xả queue**: xong sau 3.1s kể từ hết tải · độ sâu đỉnh 0 (đang xử lý 0, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB None ms
- **Bộ đếm server**: {}
- **Người quan sát**: 6 nối · nhận 25008/25027 · frame trùng 0 · sai thứ tự 8210
- **Postgres**: kết nối đỉnh 66 (TB 49.6)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 354.7% | 459.8% | 594.5 |
| load | teamchat_bench_db | 103.0% | 143.2% | 273.0 |
| load | teamchat_bench_redis | 7.7% | 11.6% | 16.8 |
| load | host | 44.5% | 59.3% | 12194.3 |
| drain | teamchat_bench_backend | 15.8% | 15.8% | 585.3 |
| drain | teamchat_bench_db | 2.6% | 2.6% | 270.0 |
| drain | teamchat_bench_redis | 2.5% | 2.5% | 13.9 |
| drain | host | 12.1% | 12.1% | 12132.2 |

> **Chẩn đoán (300 user):** 8210 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.

## 500 người dùng

| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |
|---|---|---|---|---|---|---|---|
| base | 241.9 | 241.9 | 0.0 | 12.5/27.8/42.5 | 11.7/25.8/40.5 | 244.1 | {'201': 4838} |
| burst | 1427.0 | 519.3 | 63.61 | 3686.3/29063.0/30243.3 | 3459.8/29052.2/30231.2 | 341.3 | {'201': 15580, 'timeout': 20846, 'ServerDisconnectedError': 2212, 'ClientConnectorError': 4173} |
| recover | 243.2 | 198.5 | 18.4 | 447.5/2249.5/2489.2 | 420.1/2104.1/2398.8 | 420.1 | {'201': 3970, 'ServerDisconnectedError': 891, 'ClientConnectorError': 4} |

- **DB**: 27196 tin (đã nhận 24388) · MẤT 0 · TRÙNG 0 · ghi trung bình 345.6/s
- **Xả queue**: xong sau 8.7s kể từ hết tải · độ sâu đỉnh 0 (đang xử lý 0, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB None ms
- **Bộ đếm server**: {}
- **Người quan sát**: 10 nối · nhận 24177/24388 · frame trùng 0 · sai thứ tự 6336
- **Postgres**: kết nối đỉnh 66 (TB 66.0)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 353.0% | 454.7% | 596.0 |
| load | teamchat_bench_db | 200.9% | 248.2% | 280.7 |
| load | teamchat_bench_redis | 7.7% | 10.5% | 16.9 |
| load | host | 61.6% | 91.4% | 13036.5 |
| drain | teamchat_bench_backend | 310.0% | 445.5% | 592.2 |
| drain | teamchat_bench_db | 152.2% | 217.7% | 277.3 |
| drain | teamchat_bench_redis | 8.5% | 10.6% | 14.5 |
| drain | host | 44.4% | 62.2% | 13014.7 |

> **Chẩn đoán (500 user):** 6336 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.
