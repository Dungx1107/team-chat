# Báo cáo thực nghiệm cải tiến kiến trúc realtime bằng Redis Pub/Sub

## Tóm tắt điều hành

Thực nghiệm đánh giá ba cấu hình: một worker không Pub/Sub (A), bốn worker không Pub/Sub (B), và bốn worker có Redis Pub/Sub (C). Mục tiêu của Redis ở đây không phải lưu tin nhắn hay thay PostgreSQL, mà là chuyển sự kiện đã được worker nhận request xử lý tới các worker khác đang giữ WebSocket của thành viên cùng phòng.

Ở tải `stress`, A xử lý ổn định tới 900 kết nối đồng thời (90,67 POST/s); B có thể xử lý POST nhưng mất phần lớn fan-out liên worker, chỉ giao được 14,67–28,76% lượt nhận tại các mức đo; C khôi phục fan-out đầy đủ và duy trì tới 3.000 user với 100% delivery, 0% duplicate, 296,2 POST/s và e2e p95 80,2 ms. Mốc 3.500 user đã có dấu hiệu nghẽn, còn 4.000 user thất bại hoàn toàn. Kết quả là bằng chứng thực nghiệm trên cấu hình cụ thể, không phải cam kết SLA hay bảo đảm giao nhận của Redis Pub/Sub.

## 1. Kiến trúc và điểm nghẽn của cấu hình ban đầu

### 1.1. Luồng kiến trúc

Backend được xây dựng trên FastAPI/Uvicorn, SQLAlchemy và PostgreSQL. WebSocket (`/ws`) kết nối thẳng tới backend; mỗi tiến trình `ConnectionManager` giữ các socket và danh sách thành viên phòng của riêng tiến trình đó. Redis đảm nhiệm hai vai trò tách biệt: Redis Pub/Sub đồng bộ sự kiện realtime giữa worker; Redis cache phục vụ cache-aside cho dữ liệu phòng. Trong môi trường benchmark, PostgreSQL và Redis là container riêng, còn tin nhắn vẫn được ghi bền vào PostgreSQL.

```mermaid
flowchart LR
    C[Trình duyệt / client] -->|POST và WebSocket| LB[Backend FastAPI / Uvicorn]
    LB --> W1[Worker A\nConnectionManager cục bộ]
    LB --> W2[Worker B\nConnectionManager cục bộ]
    W1 -->|ghi / đọc| PG[(PostgreSQL)]
    W2 -->|ghi / đọc| PG
    W1 <-->|teamchat.events| R[(Redis Pub/Sub)]
    W2 <-->|teamchat.events| R
    W1 --> S1[WebSocket đang nối Worker A]
    W2 --> S2[WebSocket đang nối Worker B]
    W1 -. Cache-aside riêng .-> R
```

Sơ đồ chỉ thể hiện thành phần cần cho thực nghiệm. Đây không phải sơ đồ khẳng định mọi API request đều đi qua một load balancer; phép đo gọi trực tiếp backend benchmark ở cổng 8001 và không đặt Nginx/TURN ở phía trước.

### 1.2. Giới hạn mở rộng với một worker

Trong một Uvicorn worker, `ConnectionManager` có một bản đồ socket/phòng trong RAM và chỉ worker đó có thể gửi trực tiếp tới các WebSocket trong bản đồ. Worker đơn tránh lỗi phân mảnh trạng thái liên tiến trình, nhưng năng lực nhận WebSocket, xử lý event loop, fan-out và các request HTTP vẫn bị giới hạn bởi một tiến trình backend. Thực nghiệm tải đầy đủ ghi nhận:

- 900 user: 90,67 POST/s thành công, 0% lỗi POST, 100% delivery, 0% duplicate; e2e p50/p95/p99 là 13,6/42,9/103,9 ms. CPU backend trung bình 68,0%, tối đa 79,3% (đơn vị báo cáo Docker: 100% tương đương một logical CPU).
- 950 user: 94,7 POST/s và 0,46% lỗi POST; các lỗi đều là `ServerDisconnectedError`.
- 1.000 user: 100% POST lỗi trong phép đo này, 3.088 lỗi `ServerDisconnectedError`, không ghi nhận delivery và 27 WebSocket không kết nối được. Một run khác tại 1.000 user trong `A_1w_no_redis_600_2000` cũng thất bại hoàn toàn, với 24 WebSocket kết nối lỗi.

Một run chẩn đoán riêng tại 960–990 user đổi mô hình từ 50 xuống **10 user/phòng**, dùng 1 sender/phòng thay vì 5; do đó không thể coi đây là cùng tải với các run trên. Trong cấu hình riêng này, 960 user có 2,33% lỗi POST (67 `ServerDisconnectedError`), 970 user có 57,75% lỗi (1.681 `ServerDisconnectedError`) và công cụ dừng sau mức lỗi cao. Tỉ lệ delivery báo cáo 100% ở 960/970 chỉ tính các POST thành công; nó không có nghĩa tất cả request được phát đều tới nơi.

Giới hạn file descriptor xấp xỉ 1.024 là một giả thuyết phù hợp với triệu chứng lỗi kết nối ở vùng 1.000 kết nối, nhưng các artefact hiện có **không ghi lại** `RLIMIT_NOFILE` hay số FD của backend nên chưa chứng minh được nguyên nhân. Tương tự, CSV không cho thấy CPU backend đạt 100% ở các mức 900–970 (CPU giảm ở run 970), nên không thể kết luận CPU một nhân đã bão hòa chỉ từ các phép đo này. Kết luận được bảo vệ bởi dữ liệu là worker đơn chạm một giới hạn vận hành đột ngột; cần đo FD, CPU từng process và trạng thái socket để phân biệt nguyên nhân chính xác.

### 1.3. Phân mảnh trạng thái khi chạy bốn worker nhưng không Redis

`ConnectionManager` lưu `_user_sockets`, `_room_users`, `_socket_user` và `_typing` trong bộ nhớ của instance Python. Khi bật `--workers 4`, mỗi worker có instance và bản đồ khác nhau. Nếu người gửi thuộc worker A còn một thành viên của phòng thuộc worker B, broadcast cục bộ của A không thể tìm thấy socket của B. Khi Pub/Sub tắt, `_publish_redis()` thoát mà không gửi sự kiện ra ngoài; số worker tăng nhưng trạng thái realtime không được chia sẻ.

Run B ghi nhận delivery 14,67% ở 50 user, 28,76% ở 200 user và 25,94% ở 600 user (xấp xỉ một phần tư ở các mẫu tải lớn hơn). Tại 600 user, 60,4 POST/s vẫn thành công nhưng chỉ có 783,5 lượt nhận tin logic/s trên 3.000 lượt/s kế hoạch; 74,06% lượt nhận kỳ vọng bị thiếu. Đây là lỗi tính đúng đắn realtime, không chỉ là giảm hiệu năng. Tỉ lệ không luôn đúng chính xác 25% do phân bố socket, nhóm, sender và worker không cố định.

## 2. Cài đặt Redis Pub/Sub trong backend

### 2.1. Cấu hình (`backend/app/config.py` và `docker-compose.bench.yml`)

`Settings` khai báo `REDIS_URL` mặc định `redis://localhost:6379/0` và `ENABLE_REDIS_PUBSUB: bool = True`; `pydantic-settings` nạp biến môi trường (có `.env`). Compose benchmark ghi đè Redis thành `redis://redis:6379/1` để tách DB index khỏi cấu hình khác. Số worker được điều khiển bởi `BENCH_WORKERS` (mặc định 1), còn `BENCH_ENABLE_REDIS_PUBSUB` (mặc định true) điều khiển feature flag. Vì vậy A/B được đo bằng cách bật bốn worker nhưng đặt flag false; C dùng bốn worker và flag true.

`DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30` là giới hạn **mỗi worker** trong `backend/app/infra/db/session.py`; bốn worker có thể mở tới 4 × (20 + 30) = 200 kết nối pool/overflow trong điều kiện cực đại. PostgreSQL benchmark được chạy với `max_connections=300`. Đây là cấu hình trần, không đồng nghĩa mọi phép đo đã dùng hết pool.

### 2.2. Kênh, payload, publish và listener

`ConnectionManager.REDIS_CHANNEL` là kênh chung `teamchat.events`, không phải một channel riêng cho từng room. Mỗi worker tạo `_origin_id` bằng UUID, Redis async client (`redis.asyncio`), PubSub object và task listener. Payload JSON mang đích (`target`), tên event, payload nghiệp vụ, `origin_id` và trường định tuyến như `room_id`, `user_id`, `exclude_user`. Ví dụ cấu trúc room event:

```json
{
  "origin_id": "<worker-uuid>",
  "target": "room",
  "event": "message.created",
  "payload": {"message": {"id": 123, "room_id": 9}},
  "room_id": 9,
  "exclude_user": null
}
```

`_json_default()` chuyển `datetime` thành ISO string; listener giải mã JSON và đóng gói frame WebSocket dạng `{"event": ..., "data": ...}`. `_listen_redis()` xử lý các target `room`, `user` và `user_rooms`, rồi gọi broadcast/send chỉ trên các socket trong worker đang chạy listener. Event `message.created` và `room.summary_updated` là **hai event khác nhau**; event thứ hai chứa bản tin cuối phòng nên có thể mang cùng dấu benchmark, nhưng không phải frame trùng của cùng event.

`broadcast_room_async()` thực hiện fan-out trong worker hiện tại trước, sau đó gọi `_publish_redis()`. Mỗi worker nhận được Pub/Sub đều sẽ fan-out về socket cục bộ của chính nó. Worker nguồn bỏ qua bản tin có `origin_id` trùng ID của mình: socket nguồn đã nhận broadcast cục bộ nên không phát lại khi Redis echo sự kiện. Đây là cơ chế tránh gửi lặp trong luồng bình thường. Các phép đo C ghi nhận duplicate ratio 0,0%; đó là kết quả quan sát trong các run, không phải bảo đảm exactly-once của giao thức.

`publish_to_room()` dùng `_dispatch()` để đưa coroutine vào event loop bằng `asyncio.run_coroutine_threadsafe`. `MessageService` và route POST là đồng bộ, vì vậy call phát event được schedule chứ không được `await` tới khi tất cả WebSocket đã nhận frame. Redis Pub/Sub là kênh transient, không có lưu trữ/replay: khi subscriber rớt hoặc Redis publish thất bại, sự kiện có thể mất. Trong code hiện tại `_publish_redis()` ghi warning khi publish lỗi; exception bên ngoài vòng listener được log rồi listener kết thúc. Không có vòng reconnect tự động trong `_listen_redis()`.

### 2.3. Vòng đời worker và luồng gửi tin nhắn

`backend/app/main.py` dùng event `startup`/`shutdown` của FastAPI. Mỗi worker bind event loop vào `connection_manager`; khi flag bật, `startup()` mở Redis, subscribe kênh và tạo task `_listen_redis()`. Lúc shutdown, listener bị cancel, PubSub unsubscribe/close và Redis client đóng. Đây là lifecycle riêng của từng worker Uvicorn.

Route `send_message()` trong `backend/app/api/routers/messages.py` gọi `MessageService.send_message()`. Service xác thực room/membership, gọi `MessageRepository.create()`; repository `commit()` rồi refresh bản ghi, sau đó service phát `message.created` và `room.summary_updated`. Với C, mỗi event được broadcast tại worker xử lý POST và publish để các worker còn lại fan-out nội bộ. Không thay PostgreSQL bằng Redis và không phát frame từ một listener tập trung duy nhất.

```mermaid
sequenceDiagram
    participant Client as Client gửi
    participant API as Worker A / FastAPI
    participant Svc as MessageService
    participant DB as PostgreSQL
    participant CMA as ConnectionManager A
    participant Redis as Redis Pub/Sub
    participant CMB as ConnectionManager B
    participant WS as WebSocket cục bộ B

    Client->>API: POST /api/rooms/{id}/messages
    API->>Svc: send_message(room_id, user_id, content)
    Svc->>DB: kiểm tra và INSERT message
    DB-->>Svc: COMMIT thành công + message đã nạp
    Svc->>CMA: publish_to_room(message.created)
    Svc->>CMA: publish_to_room(room.summary_updated)
    CMA->>CMA: schedule coroutine trên event loop
    CMA->>CMA: broadcast tới WebSocket worker A
    CMA->>Redis: PUBLISH teamchat.events (mỗi event)
    Redis-->>CMA: event có origin_id của A
    CMA->>CMA: bỏ qua echo nguồn
    Redis-->>CMB: event của A
    CMB->>WS: fan-out tới WebSocket worker B
    API-->>Client: HTTP 201 + MessageResponse
```

## 3. Hạ tầng và phương pháp benchmark

### 3.1. Môi trường tách biệt

`docker-compose.bench.yml` khai báo project `team-chat-bench` riêng, cổng backend mặc định 8001, DB cổng 5433 và Redis cổng 6380 ở host. Database là `postgres:16-alpine`, Redis là `redis:7-alpine`. Benchmark không đọc `.env` production, dùng JWT secret riêng và `STORAGE_BACKEND=local`; không có Nginx/TURN ở đường đo. Kết quả ghi host Linux, 12 logical CPU, 24,4 GB RAM; Docker được báo cáo có 12 CPU và 24,4 GB RAM. Compose không đặt giới hạn CPU/RAM riêng cho ba container (`cpu_limit=None`, `mem_limit_mb=None` trong artefact), vì thế đây là phép đo trên máy dùng chung, không phải quota container được cô lập.

### 3.2. Seed và nhóm tải

`benchmark/shared/seed_data.py` mặc định tạo 40 nhóm × 50 user = 2.000 user, 10 phòng/nhóm (400 phòng), 20.000 membership, 250 tin/phòng và 5 attachment/phòng. Seeder reset DB benchmark, dùng random seed cố định 42 và tạo `tokens.csv`, `users.csv`, `seed_info.json`; user nằm liên tục theo nhóm để mỗi mức N dùng N user đầu. Các JSON A/B/C thường xác nhận seed 2.000 user.

Để chạy C high tới 4.500 user, kết quả `C_4w_redis_high.json` ghi rõ cấu hình seed 100 nhóm × 50 = 5.000 user, 1.000 phòng, 50.000 membership, 250.000 tin và 5.000 attachment. Điều này tương ứng chạy seeder với `--groups 100`; mặc định trong source vẫn là `groups=40`. Thư mục `benchmark/shared/data/` tại thời điểm kiểm tra chỉ có `.gitkeep`, nên artefact token sinh không nằm trong working tree; số lượng 5.000 được xác nhận từ metadata JSON của run.

### 3.3. Kịch bản stress và cách đo

Preset `stress` trong `benchmark/bench_pubsub.py` đặt `rooms_per_group=1`, `senders_per_room=5`, `msgs_per_sender_min=60`, `group_size=50`. Mỗi nhóm 50 user cùng mở WebSocket và join một phòng; 5 sender/phòng phát theo Poisson open-loop, mỗi sender 1 POST/s, tương đương 5 POST/s/phòng. 45 thành viên còn lại chỉ đóng vai trò nhận; cấu hình thực tế có `exclude_sender=false`, nên sender cũng nhận echo của tin mình gửi. Toàn hệ thống tương đương 6 POST/phút/user trung bình.

Một POST hợp lệ kỳ vọng tạo một lượt `message.created` tới mỗi 50 subscriber, tức 50 lượt nhận tin logic; service đồng thời phát `room.summary_updated`, cũng fan-out tới phòng và tạo thêm tối đa 50 frame event khác. Ở 3.000 user, kế hoạch là 300 POST/s × 50 = 15.000 lượt nhận `message.created`/s và thêm một lớp summary event cùng quy mô. Chỉ số `delivery.delivered_per_s` trong JSON là lượt nhận tin logic có dấu, không phải tổng wire frame của cả hai event. Vì vậy bảng kết quả ghi rõ đây là message delivery throughput; không cộng đôi rồi gọi là số đo frame/s.

`bench_pubsub.py` giữ tải vòng hở (server chậm không làm giảm tốc độ phát), đánh dấu nội dung `bench|run|room|sender|seq|time`, mở WS, subscribe phòng và đếm các receiver kỳ vọng/nhận được/trùng. Các lần đo stress dùng warmup 5 giây, hold 20–30 giây, drain 5 giây, rest 10–15 giây. Run cũ `A_1w_no_redis.json` là preset `chat`, 10 giây warmup/60 giây hold/10 giây drain, nên không gộp số liệu nó với stress. Các phép đo ban đầu dùng 4 generator processes; C high tăng lên 8. Generator được chia process để tránh trở thành nút thắt; `generator_saturated` được đánh dấu khi p99 event-loop lag >100 ms. JSON các run chính ghi generator không saturated. Script khuyến nghị `ulimit -n 65535` cho **máy phát tải** khi đo 1.000+ kết nối; nó kiểm tra RLIMIT của generator, không tự cấu hình hay đo RLIMIT trong container backend.

Ngưỡng bão hòa trong benchmark: e2e p95 >1.000 ms, delivery <99%, lỗi POST >1% hoặc lỗi/ngắt WS. Bất kỳ bảng e2e nào tại mức delivery thấp chỉ mô tả các frame đã nhận, không đại diện cho trải nghiệm của toàn bộ recipient.

### 3.4. Lệnh thực thi 3 kịch bản benchmark

Toàn bộ các kịch bản đều chạy trên môi trường Docker tách biệt (`docker-compose.bench.yml`) và tăng giới hạn mở file descriptor của tiến trình phát tải (`ulimit -n 65535`).

#### Kịch bản A: 1 Worker, không Redis Pub/Sub (`A_1w_no_redis`)

- **Mục tiêu:** Xác định ngưỡng chịu tải tối đa và điểm sập của tiến trình đơn.
- **Lệnh thực thi:**

```bash
# 1. Khởi động backend với 1 worker, tắt Redis Pub/Sub
BENCH_WORKERS=1 BENCH_ENABLE_REDIS_PUBSUB=false docker compose -f docker-compose.bench.yml up -d --force-recreate

# 2. Chạy đo tải dải quanh ngưỡng bão hòa (700 -> 1000 user)
ulimit -n 65535

python benchmark/bench_pubsub.py --variant A_1w_no_redis --backend-workers 1 \
  --preset stress --event-name message.created --steps 700 800 900 950 1000 \
  --warmup-s 5 --hold-s 30 --drain-s 5 --rest-s 10 \
  --containers teamchat_bench --redis-container teamchat_bench_redis --db-container teamchat_bench_db \
  --out benchmark/experiments/01_redis_pubsub/results/no_redis_1_worker/A_1w_no_redis.json
```

#### Kịch bản B: 4 Workers, không Redis Pub/Sub (`B_4w_no_redis`)

- **Mục tiêu:** Đánh giá hiện tượng phân mảnh trạng thái WebSocket trong RAM giữa 4 tiến trình độc lập, dẫn đến suy giảm tỷ lệ giao nhận tin nhắn liên worker.
- **Lệnh thực thi:**

```bash
# 1. Khởi động backend với 4 workers, vẫn tắt Redis Pub/Sub
BENCH_WORKERS=4 BENCH_ENABLE_REDIS_PUBSUB=false docker compose -f docker-compose.bench.yml up -d --force-recreate

# 2. Chạy đo tỷ lệ giao nhận tin trên các bậc đại diện (50 -> 600 user)
ulimit -n 65535

python benchmark/bench_pubsub.py --variant B_4w_no_redis --backend-workers 4 \
  --preset stress --event-name message.created --steps 50 200 600 \
  --warmup-s 5 --hold-s 30 --drain-s 5 --rest-s 10 \
  --containers teamchat_bench --redis-container teamchat_bench_redis --db-container teamchat_bench_db \
  --out benchmark/experiments/01_redis_pubsub/results/no_redis_4_worker/B_4w_no_redis.json
```

#### Kịch bản C: 4 Workers, bật Redis Pub/Sub (`C_4w_redis` và `C_4w_redis_high`)

- **Mục tiêu:** Kiểm chứng khả năng khôi phục fan-out liên worker và xác định ngưỡng bão hòa mới khi mở rộng dữ liệu seed lên 5.000 user.
- **Lệnh thực thi:**

```bash
# 1. Mở rộng seed lên 5.000 user (100 nhóm x 50 người)
docker compose -f docker-compose.bench.yml run --rm backend python /benchmark/shared/seed_data.py --groups 100 --group-size 50

# 2. Khởi động 4 workers và bật Redis Pub/Sub
BENCH_WORKERS=4 BENCH_ENABLE_REDIS_PUBSUB=true docker compose -f docker-compose.bench.yml up -d --force-recreate

# 3. Chạy đo tải dải trung (950 -> 2000 user)
ulimit -n 65535

python benchmark/bench_pubsub.py --variant C_4w_redis --backend-workers 4 \
  --preset stress --event-name message.created --steps 950 1200 1500 2000 \
  --warmup-s 5 --hold-s 30 --drain-s 5 --rest-s 15 \
  --containers teamchat_bench --redis-container teamchat_bench_redis --db-container teamchat_bench_db \
  --out benchmark/experiments/01_redis_pubsub/results/redis_4_worker/C_4w_redis.json

# 4. Chạy ép tải dải cao (2500 -> 4500 user) với 8 tiến trình phát tải
python benchmark/bench_pubsub.py --variant C_4w_redis_high --backend-workers 4 \
  --preset stress --event-name message.created --steps 2500 3000 3500 4000 4500 \
  --procs 8 --warmup-s 5 --hold-s 20 --drain-s 5 --rest-s 15 \
  --containers teamchat_bench --redis-container teamchat_bench_redis --db-container teamchat_bench_db \
  --out benchmark/experiments/01_redis_pubsub/results/redis_4_worker/C_4w_redis_high.json
```

> **Lưu ý:** Các mức tải và kết quả giao nhận trong từng kịch bản cần được đánh giá dựa trên dữ liệu benchmark thực tế. Không nên mặc định kịch bản B mất chính xác 75% lượt nhận hoặc kịch bản C đạt 100% delivery trước khi thực hiện đo đạc.

## 4. Kết quả và phân tích

### 4.1. Bảng 1 — So sánh ba cấu hình

| Cấu hình | Mức ổn định cao nhất theo dữ liệu | Điểm bắt đầu nghẽn / lỗi | Sập hoàn toàn | POST/s và delivery/s tại mốc tham chiếu | Delivery / duplicate | e2e p50 / p95 / p99 (ms) |
|---|---:|---|---|---|---|---|
| A — 1 worker, Pub/Sub tắt | 900 user | 950 user: 0,46% POST lỗi trong stress 50 người/phòng; run chẩn đoán riêng: 960 user 2,33%, 970 user 57,75% | 1.000 user: 100% POST lỗi; 27 WS không kết nối được trong `A_1w_no_redis_950_1050` | 90,67 POST/s; 4.533,3 lượt nhận `message.created` logic/s ở 900 user | 100,0% / 0,0% ở 900; 100% ở 960/970 chỉ trên POST thành công | 13,6 / 42,9 / 103,9 ở 900 |
| B — 4 worker, Pub/Sub tắt | Không có mức nào đạt yêu cầu ổn định đầy đủ (delivery ≥99%); mức cao nhất thử là 600 user | Mất 71,24–85,33% delivery ở 50–600 user; 600 user vẫn có 0% lỗi POST nhưng delivery chỉ 25,94% | Không có mốc sập HTTP trong các mức thử đến 600; chức năng realtime đã sai từ mức 50 | 60,4 POST/s; 783,5 lượt nhận logic/s ở 600 user (3.000/s kỳ vọng) | 25,94% / 0,0% ở 600; 14,67% tại 50 và 28,76% tại 200 | 8,3 / 13,1 / 19,7 ở 600, chỉ trên frame nhận được |
| C — 4 worker, Redis Pub/Sub bật | 3.000 user | 3.500 user: 2,2% POST lỗi; p95 POST 418,2 ms, e2e p95 379,8 ms | 4.000 user: 100% POST lỗi; 391 WS không kết nối được | 296,2 POST/s; 14.810 lượt nhận logic/s ở 3.000 user; ở 3.500: 340,65 POST/s và 17.032,5 delivery/s trên POST thành công | 100,0% / 0,0% tới 3.500 trên POST đã thành công | 25,7 / 80,2 / 173,4 ở 3.000; 159,4 / 379,8 / 491,6 ở 3.500 |

**Lưu ý so sánh:** Mốc 900 A và 2.000/3.000 C dùng stress 50 user/phòng. Mốc 960–970 là run khác với 10 user/phòng, do đó chỉ minh họa lỗi vùng tải cao, không phải bước nối tiếp cùng một profile. Run 1000 trong A trả 100% lỗi `ServerDisconnectedError`; một run khác ghi 24 thay vì 27 WS lỗi. Ở C mức 3.500, delivery 100% nghĩa là mọi tin đã được benchmark tính là POST thành công đều tới recipient kỳ vọng; 2,2% request POST thất bại không được đưa vào tập logical delivery. Cũng cần lưu ý `message.created` và `room.summary_updated` là hai loại event có nội dung trùng dấu; bộ đo phân biệt chúng và duplicate ratio 0,0% chỉ nói về frame trùng cùng tin logic, không phải tổng hai loại event.

Kết quả B thể hiện hai bài toán độc lập: worker ngang có thể tiếp nhận request và ghi DB nhưng vẫn mất fan-out vì socket ở worker khác; Redis Pub/Sub giải quyết đường truyền sự kiện này. Redis không tăng vô hạn năng lực của backend: ở 3.500 user backend đạt trung bình 432,8% CPU (100% ≈ một core), tối đa 447,4%; DB đạt trung bình 102,8%, tối đa 116,0%. Tỉ lệ đúng thứ tự ở run này giảm còn 94,5% theo JSON/Markdown. Đây là dấu hiệu hàng đợi/xử lý quá tải; số liệu không tách riêng thời gian chờ pool nên tranh chấp DB pool là giả thuyết cần đo thêm, không phải kết luận trực tiếp.

### 4.2. Bảng 2 — Tài nguyên C theo mức tải

CPU được ghi theo chuẩn Docker của công cụ (100% = một CPU). RAM ba container được cộng từ `mem_max_mb` riêng từng container; không phải RAM tổng máy host.

| User | Backend CPU TB / max (%) | Backend RAM max (MB) | PostgreSQL CPU TB / max (%) | PostgreSQL RAM max (MB) | Redis CPU TB / max (%) | Redis RAM max (MB) | Tổng RAM max 3 container (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 2.000 | 194,3 / 215,4 | 561,1 | 44,3 / 48,7 | 101,7 | 3,5 / 3,8 | 7,3 | 670,1 |
| 2.500 | 294,7 / 330,0 | 585,1 | 67,3 / 74,6 | 169,0 | 4,8 / 5,3 | 7,8 | 761,9 |
| 3.000 | 345,2 / 420,5 | 612,4 | 78,6 / 92,9 | 188,2 | 5,3 / 6,0 | 8,5 | **809,1** |
| 3.500 | 432,8 / 447,4 | 667,7 | 102,8 / 116,0 | 251,3 | 5,7 / 6,3 | 9,2 | **928,2** |
| 4.000* | 6,3 / 7,5 | 669,8 | 0,7 / 2,3 | 235,5 | 0,3 / 0,4 | 7,8 | 913,1 |

`*` Mức 4.000 là lần thất bại hoàn toàn; CPU thấp là trung bình trong cửa sổ đo khi request/WS đã rớt, không thể hiểu là hệ thống còn dư năng lực. RAM của ba container vẫn là số đo max trong cửa sổ đo.

Tại 3.000 user, host ghi RAM max 12.011,6 MB trong khi tổng max ba container là 809,1 MB; tại 3.500 user, host max 12.162,8 MB so với 928,2 MB của ứng dụng. Các con số host còn bao gồm hệ điều hành, benchmark generator và tiến trình khác, không thay thế RAM của container. Redis nhẹ trong các run thành công: CPU TB không quá 5,7%, CPU max không quá 6,3%, RAM max dưới 10 MB. Nút thắt đo được ở vùng cao là tải backend/DB, không phải dung lượng RAM Redis.

Ở 3.000 user, 296,2 POST/s gần kế hoạch 300 POST/s; delivery đạt 100%, không duplicate, e2e p95 80,2 ms. Đây là mức tải cao nhất trong bộ dữ liệu đạt đầy đủ tiêu chí không nghẽn. Tại 3.500 user, 2,2% POST lỗi và độ trễ tăng mạnh; backend CPU trung bình 432,8% vượt mức bốn core tương đương, còn DB trung bình 102,8%. Tại 4.000 user, 8.044 POST đều `ServerDisconnectedError`, 391/4.000 WS không kết nối được, không có delivery. Do đó tăng worker và Redis đã chuyển giới hạn khỏi fan-out cục bộ, nhưng chưa giải quyết giới hạn CPU, DB, FD, hay khả năng chịu tải kết nối.

### 4.3. Artefact đã đối chiếu

Phân tích bao gồm mọi bộ JSON/Markdown/CSV trong `benchmark/experiments/01_redis_pubsub/results/`: A `A_1w_no_redis`, `A_1w_no_redis_600_2000`, `A_1w_no_redis_700_900`, `A_1w_no_redis_950_1050`, `A_1w_no_redis_960_990`; B `B_4w_no_redis`; C `C_4w_redis` và `C_4w_redis_high`. Run A đầu tiên dùng preset `chat`, còn các run còn lại dùng stress; các CSV tài nguyên của từng run được đọc để kiểm tra các số CPU/RAM trong bảng, kể cả các mức thất bại.

## 5. Kết luận và đề xuất

Redis Pub/Sub xử lý đúng nút thắt trạng thái cục bộ khi mở rộng ngang: từ bốn worker nhận chỉ khoảng một phần tư fan-out sang bốn worker nhận 100% trong các mức tải thành công được đo. Trên profile stress, mốc không lỗi tăng từ 900 user với một worker lên 3.000 user với bốn worker và Redis, tức **3,33 lần**; duplicate ratio quan sát được là 0,0%. Ở 3.500 user hệ thống đã vượt ngưỡng lỗi 1%, nên 3.000 là mốc ổn định thực nghiệm, không phải khuyến nghị vận hành sát ngưỡng.

Hướng tối ưu tiếp theo:

1. **Đo và cấu hình FD:** thu thập `ulimit -n`, `/proc/<pid>/limits`, số FD/socket trong backend container và generator. Tăng `nofile` của container/backend nếu xác nhận đây là giới hạn; không nhầm việc tăng ulimit trên generator với ulimit của backend.
2. **DB pool và truy vấn:** ghi pool checkout/wait/timeout, thời gian SQL và transaction; điều chỉnh `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` có kiểm soát. Dùng PgBouncer nếu số worker/replica lớn hơn khả năng connection của PostgreSQL; 4 worker hiện có cấu hình cực đại danh nghĩa 200 kết nối pool/overflow trong khi DB benchmark `max_connections=300`.
3. **CPU backend:** profiling đường POST, serialize payload và fan-out; cân nhắc broadcast song song có giới hạn thay vì gửi tuần tự qua từng WebSocket, và phân vùng/horizontal scale theo room khi cần. Tăng worker đơn thuần cũng làm tăng pool DB và trạng thái socket phải đồng bộ.
4. **Tính bền vững event:** Redis Pub/Sub không lưu message, không replay sau khi subscriber mất kết nối, và listener hiện chưa tự reconnect. Nếu cần bảo đảm giao tin khi Redis/worker restart, cân nhắc Redis Streams hoặc broker có persistence, message ID/idempotency, retry và quan sát lag; kiểm thử lỗi Redis, restart worker, reconnect và fan-out khi triển khai nhiều node.
5. **Benchmark lại có thể tái lập:** lưu cùng commit, seed metadata, lệnh chạy, ulimit của cả generator/backend và giới hạn container; giữ cùng profile fan-out khi so sánh. Dùng các run ngắn để xác nhận generator không bão hòa trước khi tăng tải; báo cáo riêng logical delivery, frame từng event, lỗi POST và tài nguyên host/container.

## Nguồn trong repository

- Backend: `backend/app/config.py`, `backend/app/infra/realtime/connection_manager.py`, `backend/app/infra/cache/redis_cache.py`, `backend/app/main.py`, `backend/app/api/routers/messages.py`, `backend/app/api/routers/ws.py`, `backend/app/services/message_service.py`, `backend/app/repositories/message_repo.py`, `backend/app/api/dependencies.py`, `backend/app/infra/db/session.py`, `backend/app/queries/cache_invalidation.py`.
- Môi trường và công cụ: `docker-compose.bench.yml`, `benchmark/shared/seed_data.py`, `benchmark/bench_pubsub.py`.
- Kết quả: `benchmark/experiments/01_redis_pubsub/results/{no_redis_1_worker,no_redis_4_worker,redis_4_worker}/`.
