# Đo queue tin nhắn: B_batch_queue_4w

- Ngày đo: 2026-12-05T06:00:58+00:00 · commit: 0954d35+dirty · ghi chú: Message Queue (Batch=50 + Redis Room Cache), 4 workers
- Queue: **BẬT** · worker backend: **4** · cấu hình: `{'ENABLE_REDIS_PUBSUB': 'true', 'DB_MAX_OVERFLOW': '30', 'ENABLE_MESSAGE_QUEUE': 'true', 'DB_POOL_SIZE': '20', 'MAX_QUEUE_SIZE': '10000', 'RATE_LIMIT_MSG_PER_MINUTE': '100000', 'MESSAGE_CONSUMER_CONCURRENCY': '8'}` · Redis appendonly: `no`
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
| base | 50.3 | 50.3 | 0.0 | 3.1/4.4/5.7 | 9.7/12.3/22.2 | 52.5 | {'202': 1006} |
| burst | 295.7 | 295.7 | 0.0 | 5.8/17.7/27.3 | 16.3/39.8/56.2 | 293.4 | {'202': 8870} |
| recover | 48.9 | 48.9 | 0.0 | 3.1/5.3/6.5 | 10.1/12.8/14.5 | 49.8 | {'202': 977} |

- **DB**: 11387 tin (đã nhận 10853) · MẤT 0 · TRÙNG 0 · ghi trung bình 160.8/s
- **Xả queue**: xong sau 0.8s kể từ hết tải · độ sâu đỉnh 0 (đang xử lý 11, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB 12.1 ms
- **Bộ đếm server**: {'enqueued': 11387, 'processed': 11387, 'latency_ms_sum': 138301, 'latency_count': 11387}
- **Người quan sát**: 2 nối · nhận 10853/10853 · frame trùng 0 · sai thứ tự 50
- **Postgres**: kết nối đỉnh 19 (TB 14.9)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 156.9% | 343.4% | 468.4 |
| load | teamchat_bench_db | 135.1% | 175.2% | 154.6 |
| load | teamchat_bench_redis | 9.0% | 16.2% | 11.0 |
| load | host | 28.2% | 48.6% | 11145.7 |
| drain | teamchat_bench_backend | 34.1% | 34.1% | 467.2 |
| drain | teamchat_bench_db | 109.6% | 109.6% | 153.7 |
| drain | teamchat_bench_redis | 4.1% | 4.1% | 9.9 |
| drain | host | 14.9% | 14.9% | 11160.4 |

> **Chẩn đoán (100 user):** 50 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.

## 300 người dùng

| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |
|---|---|---|---|---|---|---|---|
| base | 144.7 | 144.7 | 0.0 | 3.5/7.8/10.7 | 11.4/18.1/23.0 | 146.6 | {'202': 2893} |
| burst | 879.7 | 879.7 | 0.0 | 241.4/365.4/433.8 | 433.0/607.1/679.4 | 871.1 | {'202': 26392} |
| recover | 148.9 | 148.9 | 0.0 | 3.6/9.1/81.5 | 11.0/19.5/103.6 | 159.6 | {'202': 2978} |

- **DB**: 33742 tin (đã nhận 32263) · MẤT 0 · TRÙNG 0 · ghi trung bình 475.7/s
- **Xả queue**: xong sau 0.9s kể từ hết tải · độ sâu đỉnh 35 (đang xử lý 322, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB 204.2 ms
- **Bộ đếm server**: {'enqueued': 33742, 'processed': 33742, 'latency_ms_sum': 6891297, 'latency_count': 33742}
- **Người quan sát**: 6 nối · nhận 32257/32263 · frame trùng 0 · sai thứ tự 2952
- **Postgres**: kết nối đỉnh 25 (TB 21.3)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 264.0% | 427.1% | 550.6 |
| load | teamchat_bench_db | 203.2% | 248.1% | 177.6 |
| load | teamchat_bench_redis | 14.7% | 27.2% | 27.8 |
| load | host | 45.5% | 67.5% | 11366.3 |

> **Chẩn đoán (300 user):** 2952 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.

## 500 người dùng

| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |
|---|---|---|---|---|---|---|---|
| base | 244.8 | 244.8 | 0.0 | 5.5/14.8/22.8 | 15.6/34.0/49.1 | 246.5 | {'202': 4895} |
| burst | 1471.8 | 1092.8 | 25.75 | 1814.9/20837.7/27150.8 | 9183.4/21664.2/32703.5 | 641.0 | {'202': 32785, '503': 143, 'timeout': 2437, 'ServerDisconnectedError': 8790} |
| recover | 244.2 | 214.5 | 12.16 | 156.1/717.5/1760.7 | 273.9/6267.9/7392.3 | 887.3 | {'503': 169, '202': 4290, 'ServerDisconnectedError': 425} |

- **DB**: 44422 tin (đã nhận 41970) · MẤT 0 · TRÙNG 0 · ghi trung bình 630.7/s
- **Xả queue**: xong sau 0.4s kể từ hết tải · độ sâu đỉnh 9896 (đang xử lý 852, hẹn giờ 0) · danh sách chết 0 · độ trễ enqueue→ghi TB 4459.7 ms
- **Bộ đếm server**: {'enqueued': 44422, 'processed': 44422, 'latency_ms_sum': 198108675, 'latency_count': 44422, 'rejected_full': 312}
- **Người quan sát**: 10 nối · nhận 41751/41970 · frame trùng 0 · sai thứ tự 7221
- **Postgres**: kết nối đỉnh 32 (TB 28.9)
- **Sự cố**: không

| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |
|---|---|---|---|---|
| load | teamchat_bench_backend | 364.0% | 432.4% | 705.0 |
| load | teamchat_bench_db | 243.3% | 266.1% | 215.5 |
| load | teamchat_bench_redis | 18.2% | 25.7% | 32.7 |
| load | host | 60.4% | 80.7% | 12478.0 |

> **Chẩn đoán (500 user):** 7221 frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.
