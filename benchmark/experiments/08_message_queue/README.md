# Báo cáo kỹ thuật: Message Queue cho luồng gửi tin nhắn

## Phạm vi và cách đọc số liệu

Tài liệu này đối chiếu mã nguồn hiện tại trong `../../../backend/app`, cấu hình `docker-compose.bench.yml`, bộ phát tải `benchmark/bench_queue.py` và toàn bộ artifact trong `benchmark/experiments/08_message_queue/results/` (Markdown, JSON, CSV tài nguyên và CSV timeline). Các nhận định về tính năng được phân biệt với các kết quả đã quan sát trong benchmark; hai lần đo hiện có không dùng chaos test.

Một số điểm cần đọc đúng trước khi xem kết quả:

- Kết quả ghi nhận `workers_detected = 4`; tuy nhiên `../../../docker-compose.bench.yml` mặc định `BENCH_WORKERS=1`. Lệnh benchmark phải được dựng với `BENCH_WORKERS=4` để tái lập đúng lượt đo.
- `compare_4w.md` lấy latency E2E tổng hợp cho cả ba pha, còn bảng theo pha trong từng báo cáo Markdown lấy latency riêng từng pha. Hai giá trị E2E p95 có thể khác nhau mà không mâu thuẫn.
- `lost` được tính trong `bench_queue.py` là `max(accepted_2xx - db_rows, 0)`. Ở một số lượt, số hàng DB lớn hơn số phản hồi 2xx, vì vậy `lost=0` không chứng minh mọi request lỗi phía client đều không được xử lý; nó chỉ cho biết benchmark không thấy thiếu hàng so với số phản hồi 2xx theo công thức đó.
- JSON/Markdown báo cáo cực đại kết nối PostgreSQL là 28/19/25/32 cho các mức tải A100/B100/B300/B500. Timeline CSV có một số mẫu cuối cao hơn một kết nối (A100=29, B100=20, B300=26); các CSV là mẫu thời gian thô, còn bảng tổng hợp dưới đây dùng các giá trị đã ghi ở JSON/Markdown và `compare_4w.md`.

## Phần 1. Bài toán và kiến trúc tổng quan

### 1.1. Nút thắt của luồng ghi đồng bộ

Khi `ENABLE_MESSAGE_QUEUE=False`, endpoint `POST /api/rooms/{room_id}/messages` gọi `_send_message_sync()` trong `../../../backend/app/api/routers/messages.py`. Service truy vấn phòng và thành viên, kiểm tra nội dung, ghi một tin bằng `MessageRepository.create()`, commit và nạp lại dữ liệu để tạo response. Session được mở/đóng cho từng lần gửi; trong khoảng xử lý DB, request cần một connection và giữ các thao tác DB đồng bộ trong đường phản hồi HTTP.

Mỗi message là một lần ghi/commit riêng, thay vì gom nhiều message trong cùng một câu lệnh bulk insert. Khi tốc độ đến vượt khả năng xử lý của PostgreSQL, request đồng bộ kéo dài và nhiều request đồng thời chờ hoặc giữ connection; pool có thể tăng tới giới hạn overflow rồi các request khác chờ tối đa `pool_timeout=30` giây. Kết quả thực nghiệm cho thấy dấu hiệu này ở 300–500 user: latency POST p95 lên tới hàng chục giây, số connection PostgreSQL đạt 66, và xuất hiện timeout/disconnect. Đây là biểu hiện của tải đồng thời vượt năng lực ghi, không phải bằng chứng rằng mọi hệ thống sẽ cạn pool ở cùng một ngưỡng.

### 1.2. Queue-Based Load Leveling và Batch Processing

Khi bật queue, endpoint xác thực nội dung tại API, kiểm tra phòng/thành viên qua cache (DB chỉ được mở nếu cache hụt) và đưa payload vào Redis. Khi Redis nhận job, API trả `202 Accepted` ngay mà không chờ insert PostgreSQL. Consumer ở background rút nhiều job, kiểm tra lại quyền và dữ liệu liên quan, bulk insert theo batch, sau đó phát sự kiện `message.created` và `room.summary_updated` tới các WebSocket client. Vì vậy `202` có nghĩa là đã được xếp hàng, không đồng nghĩa tin nhắn đã commit xuống DB hoặc đã được WebSocket giao tới người nhận.

```mermaid
flowchart LR
    C[Client POST /api/rooms/{room_id}/messages]
    MW[Authentication / rate-limit middleware]
    API[Messages router]
    RC[Redis room & membership cache]
    LUA[Lua enqueue: kiểm tra giới hạn + LPUSH]
    Q[(Redis queue:messages)]
    CON[Background consumers<br/>semaphore + batch tối đa 50]
    PROC[(processing list theo consumer)]
    DB[(PostgreSQL<br/>bulk INSERT + commit)]
    PUB[Event publisher / Redis Pub/Sub]
    WS[WebSocket clients]

    C --> MW --> API --> RC
    RC -->|cache miss: mở DB để nạp quyền| DB
    RC -->|quyền hợp lệ| LUA
    LUA -->|queue còn chỗ| Q
    Q --> CON
    CON -->|BLMOVE / LMOVE| PROC
    CON -->|validate + create_batch| DB
    DB -->|sau khi ghi thành công| PUB
    PUB --> WS
    LUA -->|queue đầy| R[503 Service Unavailable]
    API -->|đã enqueue| A[202 Accepted]
```

Trong đường gửi queue, endpoint không nhận dependency `get_message_service(db=Depends(get_db))`, nhờ đó tránh tạo session DB tự động cho mọi request. Tuy nhiên cache miss trong kiểm tra phòng/thành viên vẫn mở DB; nếu có `reply_to_id`, `_validate_queued_message_sync()` luôn mở thêm session để kiểm tra tin được reply có thuộc cùng phòng hay không. Vì vậy không nên diễn giải đường queue là “không bao giờ chạm DB tại ingress”.

### 1.3. Độ tin cậy, giới hạn và phạm vi đảm bảo

- **Reliable queue / lease:** queue chính mặc định là `queue:messages`; mỗi worker có list riêng dạng `queue:messages:processing:<consumer_id>`. Worker heartbeat trong sorted set `queue:messages:consumers`. Khi heartbeat quá lease, Lua `reap` chuyển tối đa 5.000 job từ processing list của consumer đã hết hạn về queue chính và tăng `recovered`.
- **Retry và DLQ:** lỗi hạ tầng tăng `attempts`, lưu `last_error`, chuyển job vào sorted set `queue:messages:delayed` với backoff mũ có jitter; khi đạt `MESSAGE_QUEUE_MAX_ATTEMPTS`, job vào `queue:messages:dead`. Consumer định kỳ đưa job đã đến hạn từ `delayed` về queue chính.
- **Idempotency:** Redis tạo `job_id` nếu payload chưa có; consumer ánh xạ id này thành `client_job_id`. `messages.client_job_id` unique nullable và insert dùng `ON CONFLICT DO NOTHING`. Đây là id do server tạo trong code hiện tại, không phải idempotency key do client gửi trong request. DB constraint bảo vệ tình huống xử lý lại cùng một job, nhưng client gửi lại POST sau timeout có thể tạo job id mới.
- **Backpressure:** Lua enqueue kiểm tra `LLEN(queue:messages)` với `MAX_QUEUE_SIZE`; queue đầy thì tăng `rejected_full` và router trả `503`. Kiểm tra chỉ đếm list chờ chính, không cộng job trong processing hoặc delayed; đây không phải giới hạn tổng số job của cả hệ thống.
- **Poison pill isolation:** payload sai JSON/schema bị đưa thẳng vào DLQ. Nếu xử lý cả batch gặp lỗi DB/constraint, consumer thử lại từng job riêng để không làm mất 49 tin hợp lệ cùng batch chỉ vì một tin lỗi; fallback chạy tuần tự từng job nên chính batch đó có thể xử lý chậm hơn. Lỗi nghiệp vụ như mất quyền được ack, đếm `dropped_business` và thông báo `message.failed`; lỗi hạ tầng được retry hoặc đưa DLQ.
- **Tính chất “at-least-once”:** DB commit và đánh dấu `done`/ack Redis là hai hệ thống khác nhau. Mã nguồn mô tả cửa sổ xử lý trùng nếu worker chết sau DB commit nhưng trước khi đánh dấu hoàn tất; unique `client_job_id` làm insert lại không tạo hàng trùng. Việc ghi DB và phát realtime cũng không nằm trong cùng một transaction/outbox.
- **Tính bền vững phụ thuộc Redis:** hai lượt benchmark ghi `Redis appendonly: no`; restart Redis có thể làm mất queue đang nằm trong RAM. Các artifact không chạy chaos test, nên cơ chế crash-recovery là kết luận từ code, không phải kết quả đã chứng minh trong hai lượt benchmark này.

## Phần 2. Cài đặt theo từng file

### 2.1. Cấu hình và tính toán tài nguyên

Các giá trị dưới đây là mặc định đọc từ `../../../backend/app/config.py` hoặc `_cfg()` trong `backend/app/infra/queue/message_queue.py`; biến môi trường có thể ghi đè. Một số lease/retry không khai báo thành thuộc tính `Settings` mà được đọc trực tiếp từ environment.

| Cấu hình | Mặc định / đo được | Vai trò |
|---|---:|---|
| `ENABLE_MESSAGE_QUEUE` | `False` | Chọn nhánh queue hay ghi DB đồng bộ. Benchmark B bật, A tắt. |
| `MESSAGE_QUEUE_NAME` | `queue:messages` | List queue chính. |
| `MESSAGE_PROCESSING_QUEUE_NAME` | `queue:messages:processing` | Tiền tố list processing; mỗi consumer có hậu tố riêng. |
| `MAX_QUEUE_SIZE` | `10000` | Ngưỡng `LLEN` của queue chính; enqueue vượt ngưỡng trả false. |
| `MESSAGE_CONSUMER_CONCURRENCY` | `8` | Số batch xử lý đồng thời tối đa trong mỗi worker. |
| `MESSAGE_CONSUMER_BATCH_SIZE` | `50` (giới hạn `1..500`) | Số job tối đa mỗi batch; compose benchmark không ghi đè nên dùng mặc định. |
| `MESSAGE_QUEUE_LEASE_SECONDS` | `30` giây | Hết heartbeat quá thời hạn thì consumer bị xem là chết; heartbeat chạy khoảng mỗi lease/3. |
| `MESSAGE_QUEUE_MAX_ATTEMPTS` | `5` | Số lần thử tối đa trước khi chuyển DLQ. |
| `MESSAGE_QUEUE_RETRY_BASE_SECONDS` | `1.0` giây | Backoff tăng theo lũy thừa 2, có jitter 0.8–1.2 và trần 30 giây. |
| `MESSAGE_QUEUE_DEAD_NAME` | `<queue>:dead` (mặc định `queue:messages:dead`) | Tên list Dead-Letter Queue. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `20` / `30` mỗi worker | Pool SQLAlchemy và số connection overflow tối đa mỗi process. |
| `pool_timeout` / `pool_pre_ping` / `pool_recycle` | `30s` / bật / `3600s` | Chờ lấy connection, kiểm tra connection sống và tái tạo connection cũ. |
| `RATE_LIMIT_MSG_PER_MINUTE` | `60`; benchmark `100000` | Giới hạn message/user/phút; đặt rất cao trong benchmark để không đo rate limiter. |
| `REDIS_URL`, `ENABLE_REDIS_PUBSUB` | mặc định local Redis, Pub/Sub bật | Redis dùng cho queue, cache và realtime liên worker. |

Ở lượt đo 4 worker, `MESSAGE_CONSUMER_CONCURRENCY=8` tạo tối đa 4 × 8 = 32 slot xử lý batch đang hoạt động. Đây là giới hạn concurrency của consumer, không phải giới hạn pool DB. `session.py` cấu hình tối đa 20 + 30 = 50 connection cho mỗi worker, tức lý thuyết 4 × 50 = 200 connection trong các pool của backend; Postgres benchmark được cấu hình `max_connections=300`. Vì vậy số 32 ở B-500 là cực đại quan sát được trong lượt đo và phù hợp với concurrency consumer, không phải giới hạn cứng toàn backend do DB pool.

### 2.2. Mô hình dữ liệu và migration

| File | Vai trò và logic liên quan |
|---|---|
| `../../../backend/app/infra/db/models.py` | `MessageModel` ánh xạ bảng `messages`; `client_job_id = Column(String(64), unique=True, nullable=True)`. Unique constraint được SQLAlchemy tạo từ thuộc tính `unique=True`; `NULL` vẫn được phép cho luồng message không dùng queue. Có thêm index theo `room_id, created_at` và `room_id, pinned`. |
| `../../../backend/app/domain/models/message.py` | Entity `Message`; kiểm tra nội dung `TEXT`/`SYSTEM` không rỗng và yêu cầu attachment cho loại `FILE`. Entity không chứa `client_job_id`; idempotency được mang qua job payload/repository. |
| `../../../backend/app/domain/interfaces/message_repo.py` | Hợp đồng `create_batch(messages, client_job_ids)` và `load_batch_validation_context(...)` cho repository. |
| `../../../backend/app/main.py` | Nạp metadata và gọi `Base.metadata.create_all(bind=engine)`; các `ALTER TABLE` hiện có chỉ cập nhật một số cột của users/rooms/room_members/calls, không thêm `messages.client_job_id`. |

Trong repository hiện tại không tìm thấy `alembic.ini`, thư mục Alembic hay file migration phiên bản. `create_all()` tạo bảng còn thiếu, nhưng không sửa bảng `messages` đã tồn tại để thêm cột/unique constraint. Do đó môi trường database cũ cần migration/schema update riêng trước khi bật batch insert idempotent; các artifact benchmark không xác nhận tính tương thích với schema cũ.

### 2.3. Redis queue và Lua scripts

File chính là `../../../backend/app/infra/queue/message_queue.py`, lớp `RedisMessageQueue`. Redis yêu cầu Redis >= 6.2 cho `LMOVE`/`BLMOVE`; queue có connection producer và consumer riêng, timeout socket 1/5 giây tương ứng. Lua chạy nguyên tử trên Redis, tránh race giữa kiểm tra và thay đổi nhiều key.

| Script / phương thức | Xử lý |
|---|---|
| `_ENQUEUE_LUA` / `enqueue()` | Đọc `LLEN`, nếu đầy tăng `rejected_full`; nếu còn chỗ tăng `enqueued` và `LPUSH` payload trong cùng script. Lỗi Redis được bọc thành `QueueUnavailable`. |
| `_HEARTBEAT_LUA` / `heartbeat()` | Dùng `TIME` của Redis và ghi consumer/score vào ZSET. |
| `_DEQUEUE_BATCH_LUA` / `dequeue_batch()` | Chờ item đầu bằng `BLMOVE` (một lệnh nguyên tử), sau đó Lua dùng `LMOVE` chuyển tối đa `batch_size-1` item vào processing list. Phần lấy item đầu và phần vét thêm không phải cùng một Lua call. |
| `_BEGIN_LUA` / `begin_batch()` | Kiểm tra key `done`, claim của consumer khác còn heartbeat hay không, rồi cấp claim TTL 300 giây nếu có thể. `begin_batch` pipeline nhiều lần gọi script theo từng job. |
| `_REAP_LUA` / `reap_expired()` | Phát hiện heartbeat quá lease, chuyển job đang xử lý của consumer cũ về queue, cập nhật `recovered`. |
| `_PROMOTE_LUA` / `promote_delayed()` | Chuyển tối đa 200 job đến hạn trong sorted set `delayed` trở lại queue chính. |
| `_RETRY_LUA` / `fail()` / `defer()` | Bỏ payload khỏi processing, đưa payload mới vào ZSET delayed với thời điểm tương lai và tăng counter tương ứng. Backoff lỗi hạ tầng là `min(30, base × 2^(attempts-1)) × uniform(0.8, 1.2)`. |
| `ack()`, `dead_letter()`, `complete_batch()` | `ack()` dùng `LREM`; `dead_letter()` dùng Redis pipeline để bỏ processing, đẩy DLQ và tăng `dead`; `complete_batch()` dùng pipeline `transaction=False` để set done, xóa claim, ack và cộng metrics. Vì vậy không mô tả ack/complete batch là Lua atomic. |
| `release_own()` / `shutdown()` | Khi worker tắt êm, trả job còn nằm trong processing list của chính nó về queue chính. |

Counters được giữ trong hash `<queue>:stats`: `enqueued`, `rejected_full`, `processed`, `retried`, `dead`, `recovered`, `duplicates_skipped`, `dropped_business`, `latency_ms_sum`, `latency_count` (cùng các counter khác phát sinh theo nhánh xử lý). `stats()` tổng hợp queue, processing, delayed, dead, tuổi job cũ và latency trung bình; endpoint `/health` hiện tại trong `main.py` chưa gọi hàm này.

### 2.4. Cache quyền, ghi batch và phát realtime

| File | Vai trò và logic chính |
|---|---|
| `../../../backend/app/queries/room_queries.py` | `verify_room_and_membership_cached()` đọc các key `room_exists:{id}`, `room:{id}:summary`, `user:{id}:rooms`; cache hit xác nhận phòng/thành viên mà không query DB. Khi thiếu một trong dữ liệu cần thiết, mở DB, nạp lại và lưu cache. |
| `../../../backend/app/infra/cache/redis_cache.py` | `RedisCache` dùng prefix `tc:cache:`, JSON encode/decode, TTL, timeout 0.5 giây và circuit breaker 5 giây. Redis lỗi được xem như cache miss, không làm request cache thất bại trực tiếp. |
| `../../../backend/app/api/dependencies.py` | Chọn `RedisCache`, `InMemoryCache` hoặc tắt cache theo settings; tạo `event_publisher` là `RoomCacheInvalidator` bọc `ConnectionManager` nếu cache bật. Nhiều worker cần Redis cache dùng chung, không dùng memory cache riêng process. |
| `../../../backend/app/infra/cache/memory_cache.py` | Cache LRU trong RAM có TTL, lock và giới hạn 50.000 entry; mỗi Uvicorn worker có bản riêng nên chỉ phù hợp chia sẻ trong một process. |
| `../../../backend/app/queries/cache_invalidation.py` | `RoomCacheInvalidator` xóa room summary khi message tạo/sửa/xóa và xóa danh sách phòng người dùng theo sự kiện membership/role; sau đó chuyển tiếp sự kiện tới publisher bên trong. |
| `../../../backend/app/domain/interfaces/event_publisher.py` | Interface tách nghiệp vụ khỏi WebSocket/Redis; có `NullEventPublisher` cho test. |
| `../../../backend/app/infra/realtime/connection_manager.py` | Broadcast nội bộ worker và Redis Pub/Sub liên worker; publish realtime được điều phối vào event loop. Consumer dùng publisher này sau khi message đã được lưu. |

`verify_room_and_membership_cached()` bảo vệ phòng và membership, nhưng cache là cache-aside có TTL và invalidation phụ thuộc publisher. Khi có `reply_to_id`, router kiểm tra quan hệ phòng bằng query trực tiếp trong DB kể cả cache hit. Trong lúc consumer xử lý, service cũng kiểm tra lại phòng, membership, reply và attachment ở DB để không dựa duy nhất vào snapshot cache tại ingress.

### 2.5. Repository, service và consumer

| File | Vai trò và xử lý |
|---|---|
| `../../../backend/app/repositories/message_repo.py` | `create()` thêm/commit một model cho luồng đồng bộ. `create_batch()` xây nhiều row, gọi một PostgreSQL `INSERT ... VALUES (...) ON CONFLICT DO NOTHING ... RETURNING`, commit một lần, rồi truy vấn lại các message được insert và chuyển thành entity. Có thể nạp dữ liệu hydration/nickname bằng các truy vấn tiếp theo; lợi ích là giảm số insert/commit theo từng tin, không có nghĩa toàn bộ xử lý chỉ có đúng một round-trip DB. `load_batch_validation_context()` gom query phòng, membership, reply, attachment (tối đa bốn SELECT; message thông thường cần hai SELECT đầu). |
| `../../../backend/app/services/message_service.py` | `send_messages_batch(items)` gom context xác thực cho cả batch, loại lỗi nghiệp vụ từng item, tạo entity hợp lệ, gọi `create_batch()` với `client_job_ids`; chỉ tin thực sự được insert mới phát `message.created`, rồi phát `room.summary_updated` một lần mỗi phòng. Trả về `created_messages` và `rejected_items`. |
| `../../../backend/app/services/message_consumer.py` | `_persist_and_publish_batch_sync()` mở `SessionLocal`, gọi service và đóng session. `_process_batch()` parse/schema-check payload, chống trùng trong lô, xin claim, ghi batch; nếu batch gặp lỗi hạ tầng thì retry từng job riêng, ack lỗi nghiệp vụ và báo `message.failed`, hoàn tất job thành công bằng `complete_batch()`. |
| `../../../backend/app/infra/db/session.py` | Tạo SQLAlchemy engine/pool và `SessionLocal`; consumer tạo session cho batch thay vì session cho từng message. |

`run_message_consumer_worker()` lấy semaphore trước khi dequeue, rút batch đến `MESSAGE_CONSUMER_BATCH_SIZE`, giới hạn số batch đồng thời theo `MESSAGE_CONSUMER_CONCURRENCY`, heartbeat và chạy vòng maintenance cho delayed/reclaim. Lỗi Redis khi dequeue được retry với backoff 0,5–5 giây. Khi hủy consumer, worker đợi tác vụ đang chạy tối đa 20 giây rồi trả job còn giữ về queue.

### 2.6. API và vòng đời ứng dụng

| File | Vai trò |
|---|---|
| `../../../backend/app/api/schemas/message.py` | `MessageCreateRequest` giới hạn nội dung 1–4000 ký tự và nhận `reply_to_id`; request hiện không nhận idempotency key từ client. |
| `../../../backend/app/api/routers/messages.py` | Endpoint phân nhánh theo `ENABLE_MESSAGE_QUEUE`: bật thì validate, enqueue và trả `MessageQueuedResponse` với HTTP 202; queue đầy trả 503. Tắt thì `_send_message_sync()` ghi DB và trả `MessageResponse` với HTTP 201. Endpoint chỉ inject `get_current_user_id`, không inject service/session DB. |
| `../../../backend/app/api/middlewares/auth_middleware.py` | Xác thực request trước khi tới router và đặt user id đã xác thực trên request state, từ đó `get_current_user_id` không cần query DB tại endpoint. |
| `../../../backend/app/api/middlewares/rate_limit_middleware.py` | Áp dụng giới hạn message theo user trên đường POST; benchmark nâng `RATE_LIMIT_MSG_PER_MINUTE` lên 100000 để phép đo tập trung vào queue/backend. |
| `../../../backend/app/main.py` | Startup bind event loop, khởi động Redis Pub/Sub và nếu queue bật thì khởi tạo `message_queue` rồi tạo task consumer. Shutdown hủy consumer, chờ graceful shutdown, đóng Redis queue và realtime connection manager. Cơ chế được đăng ký bằng startup/shutdown event của FastAPI. |

Một điểm cần lưu ý khi triển khai lỗi hạ tầng: `enqueue()` ném `QueueUnavailable` khi Redis lỗi, nhưng nhánh `send_message()` hiện chỉ chuyển `ValueError`/`PermissionError` thành HTTP 400/403 và không bắt `QueueUnavailable`. Vì thế code hiện tại không thực hiện fallback DB hay trả 503 có chủ đích cho lỗi Redis; chỉ trường hợp queue đầy được ánh xạ rõ ràng sang 503.

## Phần 3. Thiết lập thực nghiệm

### 3.1. Môi trường benchmark

`../../../docker-compose.bench.yml` dùng Compose project `team-chat-bench` để cô lập khỏi cấu hình production: PostgreSQL local `teamchat_bench_db` (Postgres 16, DB `teamchat_bench`, `max_connections=300`, volume `bench_pgdata`), Redis 7 `teamchat_bench_redis` (dùng database Redis 1), và backend `teamchat_bench_backend`. Backend gọi trực tiếp cổng host 8001, không qua Nginx/TURN; storage là local volume `bench_uploads`, JWT dùng secret riêng benchmark và compose không đọc `.env` production.

Lệnh Uvicorn trong compose là `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${BENCH_WORKERS:-1}`. Kết quả A/B trong thư mục results xác nhận 4 worker. Cả hai lượt cùng `DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30`, `MESSAGE_CONSUMER_CONCURRENCY=8`, Redis Pub/Sub bật, `MAX_QUEUE_SIZE=10000`, `RATE_LIMIT_MSG_PER_MINUTE=100000`; B bật queue còn A tắt. `CACHE_ENABLED` mặc định compose là true, `CACHE_BACKEND=redis`, TTL mặc định 60 giây. Batch size là 50 theo default của ứng dụng.

`bench_queue.py` chỉ cho chạy nếu tên container/database có `bench`, xác nhận Redis và trạng thái queue, và đối chiếu `--expect-queue`. Sau mỗi mức tải công cụ dọn dữ liệu benchmark và khóa queue, trừ khi bật `--keep-data`; do đó không dùng database production cho phép đo.

### 3.2. Workload

Đây là stress test vòng hở (open-loop): mỗi sender phát request theo phân phối Poisson độc lập, không chờ phản hồi trước khi lên lịch request tiếp theo. Mỗi nhóm 50 user có 49 sender POST vào phòng của họ và một observer mở WebSocket nghe các phòng trong nhóm. Các mức 100/300/500 user tương ứng 2/6/10 nhóm, 98/294/490 sender và 2/6/10 observer.

| Pha | Thời lượng | Rate mỗi sender | Tổng dự kiến ở 100 users | 300 users | 500 users |
|---|---:|---:|---:|---:|---:|
| `base` | 20 giây | 0,5 message/giây | 49/s | 147/s | 245/s |
| `burst` | 30 giây | 3,0 message/giây | 294/s | 882/s | 1.470/s |
| `recover` | 20 giây | 0,5 message/giây | 49/s | 147/s | 245/s |

Mức tải toàn lượt có warmup 10 giây không tính; chờ drain tối đa 180 giây; timeout POST 30 giây. Đây là ba mức stress, không phải cấu hình tải production dự báo.

### 3.3. Chỉ số và định nghĩa

- `Offered/s`: tổng lần POST đã phát trong pha chia thời lượng pha; `Accepted 2xx/s`: phản hồi HTTP 200/201/202 chia thời lượng. Trong các lượt này A dùng 201, B dùng 202.
- `Error %`: phần trăm POST không có status 2xx; status phân loại có thể là HTTP `503`, `timeout`, `ServerDisconnectedError`, `ClientConnectorError` và các lỗi khác.
- `POST p50/p95/p99`: latency của các request 2xx có thời điểm phản hồi; request timeout/disconnect không có latency trong phân vị accepted.
- `E2E p50/p95/p99`: từ lúc gửi POST đến lúc observer nhận WebSocket frame tương ứng. Bảng theo pha chỉ tính message 2xx có frame quan sát được; E2E tổng hợp ở `compare_4w.md` lấy các frame nhận được trên cả lượt.
- `Persisted/s` theo pha là ước tính từ mẫu sequence PostgreSQL mỗi giây. `Ghi DB/s (TB)` trong so sánh là tổng số row benchmark đếm chính xác chia khoảng thời gian đến khi drain hoàn tất.
- Độ sâu queue, processing, delayed, dead và số connection DB được lấy mẫu khoảng mỗi giây; tài nguyên container được lấy mẫu khoảng mỗi hai giây (`--res-interval` mặc định 2). Vì thế đây là cực đại theo mẫu, không nhất thiết bắt được đỉnh tức thời.
- Integrity gồm số row DB, số message accepted theo response, `lost`, `duplicates`, dead queue; observer có số frame nhận, frame trùng và frame sai thứ tự. Đây là các kiểm tra khác nhau: row DB tồn tại không đồng nghĩa mọi WebSocket frame đều được giao.

## Phần 4. Kết quả thực nghiệm và so sánh

### 4.1. A — ghi DB đồng bộ, queue tắt, 4 workers

`POST` và `E2E` theo thứ tự p50/p95/p99, đơn vị ms. `Persisted/s` là ước tính theo pha; status là số lượng kết quả chính xác trong pha.

| Users | Pha | Offered/s | Accepted 2xx/s | Error % | POST p50/p95/p99 | E2E p50/p95/p99 | Persisted/s | Status |
|---:|---|---:|---:|---:|---|---|---:|---|
| 100 | base | 49.8 | 49.8 | 0.00 | 21.6/34.5/40.8 | 20.8/32.5/40.6 | 51.7 | `201: 995` |
| 100 | burst | 294.8 | 294.8 | 0.00 | 13.9/31.8/47.4 | 13.0/29.6/48.6 | 292.8 | `201: 8845` |
| 100 | recover | 50.0 | 50.0 | 0.00 | 18.8/34.3/41.4 | 17.9/32.6/38.8 | 50.4 | `201: 1000` |
| 300 | base | 151.2 | 151.2 | 0.00 | 10.0/21.0/31.8 | 9.4/19.9/30.7 | 152.9 | `201: 3023` |
| 300 | burst | 882.8 | 668.6 | 24.26 | 2777.5/27567.6/30478.6 | 2642.6/27537.0/30465.1 | 456.2 | `201: 20058`; timeout 4686; disconnect 1739 |
| 300 | recover | 141.5 | 97.3 | 31.24 | 290.7/2415.4/2884.3 | 271.9/2316.2/2785.0 | 422.9 | `201: 1946`; disconnect 884 |
| 500 | base | 241.9 | 241.9 | 0.00 | 12.5/27.8/42.5 | 11.7/25.8/40.5 | 244.1 | `201: 4838` |
| 500 | burst | 1427.0 | 519.3 | 63.61 | 3686.3/29063.0/30243.3 | 3459.8/29052.2/30231.2 | 341.3 | `201: 15580`; timeout 20846; disconnect 2212; connector error 4173 |
| 500 | recover | 243.2 | 198.5 | 18.40 | 447.5/2249.5/2489.2 | 420.1/2104.1/2398.8 | 420.1 | `201: 3970`; disconnect 891; connector error 4 |

### 4.2. B — Batch Queue=50 + Redis Room Cache, 4 workers

| Users | Pha | Offered/s | Accepted 2xx/s | Error % | POST p50/p95/p99 | E2E p50/p95/p99 | Persisted/s | Status |
|---:|---|---:|---:|---:|---|---|---:|---|
| 100 | base | 50.3 | 50.3 | 0.00 | 3.1/4.4/5.7 | 9.7/12.3/22.2 | 52.5 | `202: 1006` |
| 100 | burst | 295.7 | 295.7 | 0.00 | 5.8/17.7/27.3 | 16.3/39.8/56.2 | 293.4 | `202: 8870` |
| 100 | recover | 48.9 | 48.9 | 0.00 | 3.1/5.3/6.5 | 10.1/12.8/14.5 | 49.8 | `202: 977` |
| 300 | base | 144.7 | 144.7 | 0.00 | 3.5/7.8/10.7 | 11.4/18.1/23.0 | 146.6 | `202: 2893` |
| 300 | burst | 879.7 | 879.7 | 0.00 | 241.4/365.4/433.8 | 433.0/607.1/679.4 | 871.1 | `202: 26392` |
| 300 | recover | 148.9 | 148.9 | 0.00 | 3.6/9.1/81.5 | 11.0/19.5/103.6 | 159.6 | `202: 2978` |
| 500 | base | 244.8 | 244.8 | 0.00 | 5.5/14.8/22.8 | 15.6/34.0/49.1 | 246.5 | `202: 4895` |
| 500 | burst | 1471.8 | 1092.8 | 25.75 | 1814.9/20837.7/27150.8 | 9183.4/21664.2/32703.5 | 641.0 | `202: 32785`; `503: 143`; timeout 2437; disconnect 8790 |
| 500 | recover | 244.2 | 214.5 | 12.16 | 156.1/717.5/1760.7 | 273.9/6267.9/7392.3 | 887.3 | `202: 4290`; `503: 169`; disconnect 425 |

### 4.3. So sánh pha tải đỉnh và integrity toàn lượt

Bảng sau dùng `compare_4w.md`; E2E là phân vị tổng hợp cho cả lượt, không phải chỉ riêng pha burst.

| Users | Biến thể | Offered/s | Accepted/s | Error % | POST p95 ms | E2E p95/p99 ms (toàn lượt) | DB ghi TB/s | Drain s | Queue đỉnh | Lost/dup/dead | PG conn đỉnh | Backend CPU TB |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|
| 100 | A_no_queue_4w | 294.8 | 294.8 | 0.00 | 31.8 | 30.8/46.1 | 159.9 | 0.8 | 0 | 0/0/0 | 28 | 139.1% |
| 100 | B_batch_queue_4w | 295.7 | 295.7 | 0.00 | 17.7 | 38.1/54.2 | 160.8 | 0.8 | 0 | 0/0/0 | 19 | 156.9% |
| 300 | A_no_queue_4w | 882.8 | 668.6 | 24.26 | 27567.6 | 26431.3/30445.7 | 365.1 | 3.1 | 0 | 0/0/0 | 66 | 354.7% |
| 300 | B_batch_queue_4w | 879.7 | 879.7 | 0.00 | 365.4 | 596.8/671.2 | 475.7 | 0.9 | 35 | 0/0/0 | 25 | 264.0% |
| 500 | A_no_queue_4w | 1427.0 | 519.3 | 63.61 | 29063.0 | 28338.9/29996.1 | 345.6 | 8.7 | 0 | 0/0/0 | 66 | 353.0% |
| 500 | B_batch_queue_4w | 1471.8 | 1092.8 | 25.75 | 20837.7 | 21257.2/32231.4 | 630.7 | 0.4 | 9896 | 0/0/0 | 32 | 364.0% |

| Users / biến thể | Row DB / accepted 2xx | Lost / duplicate | Queue đỉnh / processing đỉnh / delayed / dead | Queue enqueue→persist TB | Observer nhận / expected | Frame out-of-order | PG conn TB / đỉnh | Consumer counters trong lượt |
|---|---:|---|---|---:|---:|---:|---:|---|
| A / 100 | 11325 / 10840 | 0 / 0 | 0 / 0 / 0 / 0 | — | 10840 / 10840 | 47 | 19.1 / 28 | Không có queue |
| A / 300 | 26689 / 25027 | 0 / 0 | 0 / 0 / 0 / 0 | — | 25008 / 25027 | 8210 | 49.6 / 66 | Không có queue |
| A / 500 | 27196 / 24388 | 0 / 0 | 0 / 0 / 0 / 0 | — | 24177 / 24388 | 6336 | 66.0 / 66 | Không có queue |
| B / 100 | 11387 / 10853 | 0 / 0 | 0 / 11 / 0 / 0 | 12.1 ms | 10853 / 10853 | 50 | 14.9 / 19 | enqueued=11387, processed=11387 |
| B / 300 | 33742 / 32263 | 0 / 0 | 35 / 322 / 0 / 0 | 204.2 ms | 32257 / 32263 | 2952 | 21.3 / 25 | enqueued=33742, processed=33742 |
| B / 500 | 44422 / 41970 | 0 / 0 | 9896 / 852 / 0 / 0 | 4459.7 ms | 41751 / 41970 | 7221 | 28.9 / 32 | enqueued=44422, processed=44422, rejected_full=312 |

Ở cả sáu lượt, `duplicates=0`, `dead=0`; artifact B không ghi nhận counter `retried` khác 0. Observer không nhận hết expected ở A-300, A-500, B-300 và B-500; frame trùng đều bằng 0. Đây là lý do phải tách tính toàn vẹn persistence khỏi độ tin cậy giao WebSocket. CSV timeline lưu mẫu queue/processing/dead/sequence/DB connections theo thời gian; CSV resources lưu CPU, RAM và network theo container/host. Các resource CSV có mẫu load và drain; B-300/B-500 không có thống kê drain trong JSON/Markdown đã xuất.

### 4.4. Tài nguyên trong giai đoạn load

CPU được báo theo % của container (có thể vượt 100% khi dùng nhiều core); RAM là mức cao nhất MB trong giai đoạn load. Mỗi ô CPU ghi `trung bình/cực đại`.

| Lượt | Users | Backend CPU / RAM | PostgreSQL CPU / RAM | Redis CPU / RAM | Host CPU / RAM |
|---|---:|---|---|---|---|
| A | 100 | 139.1/263.1%; 468.7 MB | 45.0/79.0%; 174.0 MB | 5.7/7.9%; 10.6 MB | 19.1/33.5%; 11178.1 MB |
| A | 300 | 354.7/459.8%; 594.5 MB | 103.0/143.2%; 273.0 MB | 7.7/11.6%; 16.8 MB | 44.5/59.3%; 12194.3 MB |
| A | 500 | 353.0/454.7%; 596.0 MB | 200.9/248.2%; 280.7 MB | 7.7/10.5%; 16.9 MB | 61.6/91.4%; 13036.5 MB |
| B | 100 | 156.9/343.4%; 468.4 MB | 135.1/175.2%; 154.6 MB | 9.0/16.2%; 11.0 MB | 28.2/48.6%; 11145.7 MB |
| B | 300 | 264.0/427.1%; 550.6 MB | 203.2/248.1%; 177.6 MB | 14.7/27.2%; 27.8 MB | 45.5/67.5%; 11366.3 MB |
| B | 500 | 364.0/432.4%; 705.0 MB | 243.3/266.1%; 215.5 MB | 18.2/25.7%; 32.7 MB | 60.4/80.7%; 12478.0 MB |

### 4.5. Phân tích định lượng

**100 users — tải còn trong khả năng của hai biến thể.** Ở pha burst, cả hai đều nhận khoảng 295 message/s và không có lỗi. Queue giảm POST p95 từ 31.8 xuống 17.7 ms và giảm connection DB peak trong báo cáo tổng hợp từ 28 xuống 19. Đổi lại, E2E p95 tổng lượt tăng từ 30.8 lên 38.1 ms (riêng pha burst 29.6 lên 39.8 ms), do có thêm enqueue/consumer hop; thông lượng ghi trung bình gần như ngang nhau, 159.9 so với 160.8/s.

**300 users — điểm load leveling phát huy rõ nhất.** Ở đỉnh dự kiến khoảng 882 message/s, A chỉ nhận 668.6/s, lỗi burst 24.26%, POST p95 27.5676 giây và có 66 DB connection đỉnh. B nhận 879.7/s với 0% lỗi trong cả ba pha; POST p95 burst 365.4 ms, nhanh hơn khoảng 75 lần so với 27.5676 giây. E2E p95 tổng lượt giảm từ 26,431.3 xuống 596.8 ms (khoảng 44 lần); riêng burst là 27,537.0 so với 607.1 ms. DB connections trong bảng tổng hợp giảm 66 xuống 25, backend CPU trung bình load giảm 354.7% xuống 264.0%; DB ghi toàn lượt tăng 365.1 lên 475.7/s và drain giảm 3.1 xuống 0.9 giây.

**500 users — queue bảo vệ DB nhưng hệ thống vẫn quá tải ở ingress.** B nhận 1,092.8 2xx/s so với 519.3/s ở A (xấp xỉ 2.1 lần), còn DB ghi trung bình tăng 345.6 lên 630.7/s (xấp xỉ 1.82 lần). Connection peak theo báo cáo là 32 ở B so với 66 ở A; 32 trùng với 4 worker × 8 concurrency consumer, nhưng không phải trần pool DB. Queue sampled peak đạt 9,896; con số này thấp hơn 10.000 vì sampler chạy theo giây, trong khi counter `rejected_full=312` chứng minh có enqueue bị từ chối khi `LLEN(queue:messages) >= 10000`. 312 phản hồi 503 gồm 143 ở burst và 169 ở recover. Tỷ lệ lỗi burst 25.75% không chỉ là backpressure: cùng pha còn ghi nhận 2,437 timeout và 8,790 disconnect, bên cạnh 143 phản hồi 503. Backpressure từ chối có chủ đích khi queue chính đầy, trong khi các timeout/disconnect phản ánh quá tải/khả năng trả phản hồi dưới tải rất cao.

Tại B-500, `processing` peak 852, queue delay trung bình 4,459.7 ms và E2E p95 toàn lượt 21,257.2 ms cho thấy load leveling không làm tăng năng lực xử lý vô hạn: khi tốc độ đầu vào vượt thông lượng consumer/DB, thời gian chờ tăng. Dù vậy benchmark báo drain xong sau 0.4 giây kể từ khi kết thúc tải, 0 dead và 0 duplicate. Giá trị `lost=0` cần hiểu theo công thức accepted-vs-DB nói ở đầu tài liệu; persistence row count 44,422 còn lớn hơn accepted 41,970, trong khi observer nhận 41,751/41,970 frame.

**Tiến hóa Sync → Queue đơn lẻ → Batch Queue:** không có `B_with_queue.md`, JSON hoặc CSV tương ứng trong results hiện tại. Vì vậy không thể đưa ra số liệu định lượng cho biến thể queue từng tin lẻ; tài liệu chỉ so sánh được A (sync) với B (batch=50 + Redis room cache).

## Phần 5. Tổng kết và hướng cải tiến

### 5.1. Kết quả đạt được

- Tách thời gian phản hồi API khỏi thời gian ghi DB: trong lượt 300 users, queue giữ 0% lỗi và giảm mạnh POST/E2E latency khi so với sync.
- Bulk insert giảm số lần commit/insert riêng lẻ; consumer semaphore giới hạn số batch chạy đồng thời, giúp số DB connection quan sát trong lượt queue thấp hơn đường sync.
- Queue có giới hạn độ dài, retry có backoff, DLQ, heartbeat/reclaim, idempotency phía DB và cô lập lỗi batch; benchmark bình thường ghi nhận 0 duplicate và 0 dead ở cả ba mức tải.
- Backpressure ngăn queue chính tích lũy vô hạn: ở mức 500 users, một phần request bị từ chối thay vì tiếp tục nhận vượt năng lực downstream. Cần phân biệt bảo vệ chủ động này với lỗi mạng/timeout đồng thời xảy ra.

### 5.2. Đánh đổi và giới hạn

- E2E tăng theo backlog; B-500 có độ trễ enqueue→persist trung bình khoảng 4.46 giây. Queue giảm latency của ingress khi backend còn headroom nhưng không xóa latency toàn hành trình khi downstream nghẽn.
- Nhiều consumer xử lý song song có thể commit và phát frame sai thứ tự trong cùng phòng. Benchmark ghi nhận 2,952–7,221 frame out-of-order ở B theo quy mô; A cũng có sai thứ tự, cho thấy ordering hiện không được đảm bảo tuyệt đối.
- Trả `202` đem lại eventual consistency: ngay sau POST, message có thể chưa xuất hiện trong lịch sử DB hoặc realtime. DB commit và WebSocket publish cũng không atomic; không có outbox trong luồng này.
- `client_job_id` được tạo bởi server; retry của client bằng request mới không được deduplicate theo một id ổn định do client cấp. Schema cũ cũng cần được migration riêng để có unique column.
- Redis benchmark không bật AOF; queue không được chứng minh chịu được Redis restart. Hai lượt hiện tại không chạy chaos test, và `QueueUnavailable` chưa được router ánh xạ thành fallback/503.
- Quan sát queue depth/connection/resource là sampling, nên có thể bỏ lỡ đỉnh ngắn; timeline CSV hiện có chênh lệch cực đại nhỏ so với summary JSON/Markdown như đã nêu.

### 5.3. Đề xuất cải tiến

1. **Bảo đảm thứ tự theo phòng:** phân vùng queue theo `room_id` và chỉ xử lý tuần tự trong từng partition; nếu cần phân tán mạnh hơn, dùng Kafka partition key theo room. Mục tiêu là ordering trong một phòng nhưng vẫn cho nhiều phòng xử lý song song.
2. **Tách consumer thành worker service:** triển khai consumer nodes riêng thay vì chạy consumer task cùng process/API ingress; scale API theo request rate và consumer theo backlog/DB throughput độc lập.
3. **Củng cố durable delivery:** bật Redis persistence/replication phù hợp, cân nhắc transactional outbox cho event sau commit, và bổ sung chaos test Redis restart/kill worker để kiểm chứng reclaim, duplicate và DLQ.
4. **Hoàn thiện idempotency và lỗi ingress:** cho client gửi idempotency key ổn định, ghi thành `client_job_id`; xử lý `QueueUnavailable` rõ ràng bằng phản hồi retryable hoặc fallback có kiểm soát. Tạo migration thực sự cho cột/unique constraint trước khi rollout schema.
5. **Theo dõi backlog và benchmark:** đưa queue depth, oldest job age, retry/dead/recovered vào health/metrics; thống nhất nguồn thống kê connection peak giữa JSON summary và timeline CSV, đồng thời bổ sung biến thể queue đơn lẻ nếu cần đánh giá riêng lợi ích của batch size 50.

## Danh mục artifact đã đối chiếu

- `results/A_no_queue_4w.md`, `A_no_queue_4w.json`, `A_no_queue_4w.resources.csv`, `A_no_queue_4w.timeline.csv`
- `results/B_batch_queue_4w.md`, `B_batch_queue_4w.json`, `B_batch_queue_4w.resources.csv`, `B_batch_queue_4w.timeline.csv`
- `results/compare_4w.md`
- Không có file `B_with_queue` trong thư mục results.