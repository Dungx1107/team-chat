# Team Chat

Ứng dụng chat theo phòng, hỗ trợ tài khoản, phòng công khai/riêng tư, phân quyền thành viên, tin nhắn và tệp đính kèm, cập nhật realtime qua WebSocket và gọi thoại/video qua WebRTC.

Backend là monolith phân tầng, sử dụng FastAPI, SQLAlchemy và PostgreSQL. Frontend HTML/CSS/JavaScript được Nginx phục vụ qua HTTPS. Môi trường ứng dụng lưu dữ liệu trên Supabase PostgreSQL và Supabase Storage; Redis phục vụ Pub/Sub, cache và Message Queue tùy cấu hình. Gọi 1–1 giữ WebRTC mesh/P2P; gọi nhóm dùng LiveKit SFU, chọn self-hosted hoặc Cloud bằng cấu hình.

## Mục lục

1. [Chức năng và công nghệ](#1-chức-năng-và-công-nghệ)
2. [Kiến trúc và tổ chức mã nguồn](#2-kiến-trúc-và-tổ-chức-mã-nguồn)
3. [Luồng xử lý chính](#3-luồng-xử-lý-chính)
4. [Mô hình dữ liệu](#4-mô-hình-dữ-liệu)
5. [Xác thực và phân quyền](#5-xác-thực-và-phân-quyền)
6. [Danh mục REST API](#6-danh-mục-rest-api)
7. [WebSocket và WebRTC](#7-websocket-và-webrtc)
8. [Health Monitoring](#8-health-monitoring)
9. [Benchmark và kết quả đo](#9-benchmark-và-kết-quả-đo)
10. [Giới hạn hiện tại](#10-giới-hạn-hiện-tại)

## Cài đặt và chạy ứng dụng

Toàn bộ hướng dẫn chuẩn bị môi trường, cấu hình Supabase/LiveKit, khởi động Docker, dữ liệu demo, LAN/Internet và benchmark được trình bày tại [RUN_GUIDE.md](RUN_GUIDE.md). README tập trung vào chức năng, kiến trúc, dữ liệu và contract của hệ thống.

## 1. Chức năng và công nghệ

### 1.1. Chức năng

| Nhóm | Đã triển khai |
|---|---|
| Tài khoản | Đăng ký, đăng nhập email/mật khẩu, Google ID token login, access JWT, rotation refresh token |
| Hồ sơ | Xem/sửa hồ sơ, avatar, bio, trạng thái cá nhân, tìm kiếm người dùng |
| Phòng | Tạo, xem, tìm phòng công khai, tham gia/rời phòng, sửa/xóa, avatar và màu phòng |
| Thành viên | OWNER/ADMIN/MEMBER theo phòng, thêm/xóa thành viên, đổi vai trò và nickname |
| Lời mời | Tạo lời mời, danh sách lời mời, chấp nhận/từ chối; lưu dấu người bị xóa để chặn tự tham gia lại |
| Tin nhắn | Gửi, lịch sử, trả lời, chỉnh sửa, xóa mềm, ghim/bỏ ghim, tin SYSTEM |
| Tệp và reaction | Gửi attachment, tải/hiển thị media, danh sách media theo phòng, bật/tắt reaction |
| Realtime | Sự kiện message/room/user/call, online/offline, typing, reconnect và subscribe phòng |
| Cuộc gọi | Thoại/video 1–1, gọi nhóm trong phòng, tham gia/rời, lịch sử và trạng thái cuộc gọi |

Giới hạn nghiệp vụ và transport hiện tại:

| Nội dung | Giới hạn / hành vi |
|---|---|
| Tin nhắn văn bản | API schema tối đa 4.000 ký tự |
| Attachment | Entity giới hạn 25 MiB |
| Avatar user/phòng | 5 MiB; JPEG, PNG, GIF, WEBP |
| Request qua Nginx | Body tối đa `30m`, gồm cả phần multipart |
| Reaction | 👍 ❤️ 😂 😮 😢 🎉 |
| Gọi 1–1 | Đổ chuông 30 giây theo config API/frontend |
| Gọi nhóm | `GROUP_CALL_MAX_PARTICIPANTS=0` bỏ trần của ứng dụng; năng lực thực tế phụ thuộc SFU và môi trường |

### 1.2. Công nghệ

| Thành phần | Công nghệ |
|---|---|
| Backend | Python 3.11 trong Docker, FastAPI, Uvicorn |
| Validation/config | Pydantic, pydantic-settings |
| Persistence | PostgreSQL, SQLAlchemy, Psycopg; môi trường ứng dụng dùng Supabase |
| Security | bcrypt, PyJWT, google-auth |
| Storage | Supabase Storage; adapter filesystem cho môi trường benchmark |
| Redis | Redis 7, Pub/Sub, cache, bộ đếm rate limit, queue |
| Frontend | HTML/CSS/JavaScript thuần, Tailwind CDN; không có bước npm build |
| Realtime/media | WebSocket, WebRTC P2P, STUN/TURN, LiveKit SFU |
| LiveKit | Server self-hosted v1.13.11 hoặc Cloud; browser SDK 2.24.1; backend `livekit-api==2.0.1` |
| Triển khai | Docker Compose, Nginx, OpenSSL; autoheal tùy chọn |

Phiên bản và dependency backend đầy đủ nằm trong [requirements.txt](backend/requirements.txt). Các thư viện frontend nạp tại [index.html](frontend/index.html).

## 2. Kiến trúc và tổ chức mã nguồn

### 2.1. Sơ đồ triển khai

```mermaid
flowchart LR
    A[Browser A] <-->|HTTPS / WSS| W[Nginx: frontend và proxy]
    B[Browser B] <-->|HTTPS / WSS| W
    W <-->|REST / WebSocket| API[FastAPI / Uvicorn]
    API <--> DB[(Supabase PostgreSQL)]
    API <--> F[(Supabase Storage)]
    API <--> R[(Redis: Pub/Sub, cache, queue)]
    API <-->|Room API| SFU[LiveKit self-hosted hoặc Cloud]
    A <-->|Media GROUP| SFU
    B <-->|Media GROUP| SFU
    A <-->|Media DIRECT: trực tiếp hoặc TURN| B
```

Ứng dụng giữ cùng một backend nghiệp vụ. Nginx xử lý HTTPS, static frontend, proxy REST/WebSocket. Backend kiểm tra quyền, lưu dữ liệu, phát event và điều phối cuộc gọi. LiveKit xử lý media nhóm; backend không forward video/audio.

### 2.2. Phân tầng và hướng phụ thuộc

| Phần | Trách nhiệm | Thành phần |
|---|---|---|
| API | HTTP/WS, schema, middleware, status code và dependency wiring | Router, Pydantic schema, middleware, factory |
| Service | Use case, quyền nghiệp vụ, phối hợp repository/storage/event/UoW | Auth, Room, Message, User, Call, GroupMedia |
| Domain | Entity, luật nghiệp vụ và contract | Model, repository/storage/event/cache/UoW/health interface |
| Repository | Query, ghi dữ liệu, ánh xạ domain ↔ ORM | SQLAlchemy repository |
| Query | Đường đọc danh sách phòng và Cache-Aside | RoomQueries, CachedRoomQueries, invalidator |
| Infrastructure | DB/session, Redis, JWT, Storage, WebSocket, LiveKit | Adapter hạ tầng |

```mermaid
flowchart LR
    API[Router / dependency factory] --> S[Service]
    S --> D[Domain entity]
    S --> P[Domain interface]
    A[Repository / storage / event / UoW adapter] -. implements .-> P
    A --> I[SQLAlchemy / Redis / Storage / WebSocket / LiveKit]
```

Đây là sơ đồ phụ thuộc mã nguồn. Lúc chạy, factory tại [dependencies.py](backend/app/api/dependencies.py) inject implementation cho service. `get_db` quản lý session của dependency; UoW sở hữu session riêng cho nghiệp vụ đã chuyển đổi.

| Service | Dependency chính |
|---|---|
| `AuthService` | User/RefreshToken repository, UoW factory |
| `RoomService` | Room/User repository, file storage, event publisher, UoW factory |
| `MessageService` | Message/Room/Attachment/Reaction repository, storage, publisher, UoW factory |
| `UserService` | User repository, storage, publisher |
| `CallService` | Call/Room/User repository, publisher, cấu hình vòng đời nhóm |
| `GroupMediaService` | CallService và LiveKitGateway |

Monolith sử dụng Service Layer, Repository, Data Mapper, DI và DIP qua interface. Chưa phải Clean Architecture tuyệt đối: một số router còn điều phối repository, WebSocket có truy cập DB, AuthService phụ thuộc trực tiếp security/config/Google. Redis và LiveKit là thành phần hạ tầng riêng, không biến các class Service thành microservice.

### 2.3. Cấu trúc thư mục

```text
team-chat/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── routers/       # auth, rooms, messages, users, calls, ws, health
│   │   │   ├── schemas/       # Contract request/response
│   │   │   ├── middlewares/  # Auth, rate limit, Bulkhead, fail-fast
│   │   │   └── dependencies.py
│   │   ├── domain/
│   │   │   ├── models/        # Entity nghiệp vụ
│   │   │   └── interfaces/    # Repository và các port hạ tầng
│   │   ├── services/          # Use case, group media, consumer, health monitor
│   │   ├── repositories/     # SQLAlchemy adapters
│   │   ├── queries/           # Đường đọc phòng và cache invalidation
│   │   ├── infra/
│   │   │   ├── db/            # ORM, session, UoW, startup migrations, DB probe
│   │   │   ├── cache/         # Memory/Redis cache, health
│   │   │   ├── queue/         # Message Queue
│   │   │   ├── realtime/      # ConnectionManager và Redis Pub/Sub
│   │   │   ├── storage/       # Supabase/local adapter, health
│   │   │   ├── media/         # LiveKit gateway, reconciler, health
│   │   │   ├── security/      # JWT, bcrypt
│   │   │   └── blocking_probe.py
│   │   ├── config.py
│   │   └── main.py
│   ├── seed_users.py
│   ├── check_turn.py
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── index.html
│   ├── css/style.css
│   └── js/                   # api, app, rooms, messages, profile, ui, ws, call, group-sfu
├── deploy/
│   ├── nginx/                # Config proxy, Dockerfile, sinh chứng chỉ
│   └── livekit/              # Server config và proxy signaling
├── benchmark/
│   ├── shared/               # Seed, dữ liệu sinh, công cụ mô phỏng độ trễ DB
│   ├── experiments/          # Kịch bản/báo cáo/kết quả theo cải tiến
│   ├── run_load.py
│   └── locustfile.py
├── docs/                     # Tài liệu chuyên đề
├── .env.example
├── docker-compose.yml
├── docker-compose.bench.yml
├── README.md
└── RUN_GUIDE.md
```

### 2.4. Các cơ chế kiến trúc

| Cơ chế | Vai trò | Mã nguồn chính |
|---|---|---|
| Publisher–Subscriber | Phát event giữa các worker bằng Redis; loại self-echo bằng `origin_id` | [connection_manager.py](backend/app/infra/realtime/connection_manager.py) |
| Batch Query | Gom dữ liệu phòng và lịch sử để giảm N+1 | [room_repo.py](backend/app/repositories/room_repo.py), [message_repo.py](backend/app/repositories/message_repo.py) |
| Cache-Aside, CQRS mức nhẹ | Đọc danh sách phòng riêng; cache membership/summary và invalidation theo sự kiện | [room_queries.py](backend/app/queries/room_queries.py), [cache_invalidation.py](backend/app/queries/cache_invalidation.py) |
| Circuit Breaker | Khi Redis cache lỗi, tạm bỏ qua Redis và fallback DB | [redis_cache.py](backend/app/infra/cache/redis_cache.py) |
| Rate Limiting | Nginx theo IP; backend theo user, bộ đếm Lua trên Redis | [nginx.conf](deploy/nginx/nginx.conf), [rate_limit_middleware.py](backend/app/api/middlewares/rate_limit_middleware.py) |
| Queue-Based Load Leveling, Competing Consumers | Tách nhận text khỏi ghi DB; nhiều consumer, ghi theo lô, có recovery/retry | [message_queue.py](backend/app/infra/queue/message_queue.py), [message_consumer.py](backend/app/services/message_consumer.py) |
| SFU, Separation of Concerns | Tách media GROUP khỏi signaling/nghiệp vụ; DIRECT giữ P2P | [group_media_service.py](backend/app/services/group_media_service.py), [livekit_gateway.py](backend/app/infra/media/livekit_gateway.py), [group-sfu.js](frontend/js/group-sfu.js) |
| Unit of Work | Gộp các ghi DB thuộc cùng use case thành một transaction | [unit_of_work.py](backend/app/infra/db/unit_of_work.py), [write_repository.py](backend/app/repositories/write_repository.py) |
| Admission Bulkhead | Chặn nhận thêm attachment transfer khi ngân sách file đầy | [file_bulkhead_middleware.py](backend/app/api/middlewares/file_bulkhead_middleware.py) |
| Health Endpoint Monitoring | Probe nền, fail-fast DB và graceful degradation theo chức năng | [health_monitor.py](backend/app/services/health_monitor.py), [fail_fast_middleware.py](backend/app/api/middlewares/fail_fast_middleware.py) |

Những cơ chế này có phạm vi khác nhau: Pub/Sub chuyển sự kiện, queue điều tiết ghi tin văn bản, UoW quản lý transaction, Bulkhead giới hạn concurrency file, SFU tách media. Không có một cơ chế riêng lẻ bảo đảm mọi đường xử lý đều tăng throughput.

## 3. Luồng xử lý chính

### 3.1. Đăng nhập và gọi API có xác thực

1. Client gửi credential tới `/api/auth/login` hoặc `/api/auth/google`.
2. AuthService kiểm tra tài khoản hoặc Google ID token.
3. Backend cấp access JWT và refresh token; DB chỉ lưu hash refresh token.
4. API có bảo vệ nhận header `Authorization: Bearer <access_token>`.
5. AuthenticationMiddleware xác minh JWT và gắn user ID vào request; service kiểm tra quyền tài nguyên.

Access token hiện mặc định 60 phút; refresh token được cấp hạn 7 ngày. Khi refresh, UoW khóa bản ghi refresh token, thu hồi token cũ và tạo token mới trong một transaction. Nếu phát hiện token đã thu hồi bị dùng lại, service commit việc thu hồi các token của user trước khi trả lỗi. Logout frontend xóa phiên cục bộ; router auth hiện chưa có endpoint logout thu hồi phiên riêng.

### 3.2. Gửi tin nhắn

Khi `ENABLE_MESSAGE_QUEUE=false`:

1. Client gửi `POST /api/rooms/{room_id}/messages`.
2. Router đưa thao tác đồng bộ sang thread qua `asyncio.to_thread`, tạo session riêng.
3. MessageService kiểm tra phòng, quyền và tin gốc nếu là reply; tạo tin nhắn qua repository.
4. Sau khi ghi DB, service phát `message.created` và `room.summary_updated`.
5. API trả HTTP 201; ConnectionManager gửi event tới socket cục bộ và qua Redis Pub/Sub tới worker khác.

Khi bật queue:

1. API kiểm tra nội dung và phòng/membership qua cache/DB; reply phải thuộc cùng phòng.
2. Job được nhận vào Redis, API trả HTTP 202 với `status=queued`.
3. Consumer nhận job, kiểm tra và ghi tin theo lô; job ID được lưu ở `messages.client_job_id` để hỗ trợ chống ghi trùng.
4. Sau persist, hệ thống phát sự kiện realtime. Lỗi nghiệp vụ trong consumer có thể được báo bằng `message.failed`.
5. Queue có heartbeat/lease, thu hồi processing của consumer chết, retry có backoff và dead-letter cho job vượt số lần thử.

HTTP 202 chỉ xác nhận nhận vào queue, chưa xác nhận lưu DB hoặc giao tới mọi người nhận. Hàng chính đầy trả 503. Queue không áp dụng cho upload attachment. Pub/Sub không phải event log bền vững để replay tin bị lỡ khi socket mất kết nối; dữ liệu tin nhắn nằm ở PostgreSQL.

### 3.3. Tạo phòng và quản lý thành viên

Tạo phòng dùng UoW: tạo `Room` → thêm membership OWNER → commit một lần → phát `room.created`. Nếu một thao tác ghi thất bại, phần chưa commit rollback cùng nhau.

`GET /api/rooms` trả các phòng user đã tham gia qua đường query/cache. Phòng công khai chưa tham gia được tìm qua `/api/rooms/search`; phòng riêng tư cần quyền phù hợp. Khi tham gia/rời hoặc bị xóa khỏi phòng, membership và các key cache liên quan được cập nhật/invalidate theo sự kiện.

Có hai luồng đưa người khác vào phòng: thêm trực tiếp qua API members, hoặc gửi lời mời để người nhận chấp nhận. Khi quản trị viên xóa thành viên, hệ thống ghi ban để ngăn tự tham gia lại; thêm/mời lại theo luồng quản trị có thể gỡ ban.

### 3.4. Upload và download attachment

Thứ tự middleware HTTP trong ứng dụng, bỏ qua các lớp framework:

```text
CORS → FailFast → Authentication → FileBulkhead → RateLimit → Router/Service
```

Bulkhead chỉ nhận diện hai đường attachment:

- `POST /api/rooms/{room_id}/messages/upload`
- `GET /api/attachments/{attachment_id}`

Upload/download dùng chung ngân sách mỗi worker. Khi đầy, trả 503 trước khi lớp bên trong đọc/buffer body upload; response có `code=upload_bulkhead_full` hoặc `download_bulkhead_full` và `Retry-After`. Tin nhắn chữ, avatar và health không chiếm slot này.

Luồng upload:

1. Sau admission, multipart được parse, router nhận file và caption.
2. Service dùng transaction đọc ngắn để kiểm tra quyền rồi kết thúc trước I/O Storage.
3. Adapter lưu object lên Storage.
4. Mở UoW mới, kiểm tra lại quyền, tạo attachment và FILE message, commit một lần.
5. Nếu ghi metadata thất bại, rollback DB và thử xóa object; nếu cleanup thất bại thì ghi log, giữ lỗi gốc.
6. Phát event sau commit, trả HTTP 201.

PostgreSQL transaction không bao gồm Storage: đây là atomicity cho metadata DB cộng cleanup bù, không phải distributed transaction. Các nghiệp vụ khác chưa chuyển UoW vẫn giữ cơ chế commit hiện có.

Luồng download kiểm tra metadata/quyền, mở stream từ adapter và trả `AttachmentStreamingResponse`. Stream được đóng trong `finally`, kể cả khi disconnect; Bulkhead giữ slot đến khi tác vụ bên trong kết thúc cleanup. Cancellation phần chờ không được coi là công việc đã dừng nếu thread/stream còn chạy.

Adapter Supabase hiện đọc toàn bộ file thành bytes khi upload và download rồi dùng `BytesIO`; vì vậy vẫn tốn RAM theo số transfer. Bulkhead không tạo executor riêng, không tách CPU/RAM hay băng thông khỏi chat. Với nhiều worker, tổng giới hạn lý thuyết là số worker nhân số slot, không phải một ngân sách tập trung.

### 3.5. Gọi thoại/video 1–1

REST tạo/nhận/từ chối/kết thúc call. CallService kiểm tra thành viên, người tham gia và trạng thái; domain quản lý chuyển trạng thái. Offer/answer/ICE được relay bằng action WebSocket `call.signal`. Browser truyền media P2P hoặc qua TURN khi không nối trực tiếp được.

DIRECT có vòng đời `RINGING → ACTIVE → ENDED`, với các nhánh `REJECTED`, `MISSED`, `CANCELED`. Giá trị đổ chuông 30 giây được trả qua API và frontend dùng; không có scheduler timeout DIRECT độc lập.

### 3.6. Gọi nhóm qua LiveKit SFU

1. Client gọi API tạo/tham gia GROUP. Backend lưu trạng thái nghiệp vụ và admission của participant.
2. Client xin `/api/calls/{call_id}/sfu-session`.
3. GroupMediaService kiểm tra admission, tạo/đảm bảo room qua LiveKit Room API và kiểm tra lại quyền sau I/O.
4. Gateway cấp token ngắn hạn gắn với room và identity `user-{id}`; frontend nhận URL public và participant token.
5. [group-sfu.js](frontend/js/group-sfu.js) kết nối SDK, publish/subscribe media với `adaptiveStream`, `dynacast`, simulcast video.
6. Client và reconciler đồng bộ snapshot LiveKit về trạng thái backend; khi rời, backend yêu cầu loại participant và dọn room khi cần.

GROUP mở ở trạng thái call `ACTIVE`, còn participant có thể đang `CONNECTING` trước khi media được xác nhận. Chỉ presence WebSocket online không đủ chứng minh đã tham gia media. Reconciler kiểm tra người còn quyền, participant thực tế và deadline; xử lý reconnect hoặc chuyển LEFT khi hết hạn. Cleanup chưa xong được đánh dấu `media_cleanup_pending` để thử lại.

[reconciler.py](backend/app/infra/media/reconciler.py) chạy trong mỗi API worker khi LiveKit đủ cấu hình; nghỉ theo `GROUP_CALL_SYNC_SECONDS` sau mỗi vòng, không phải lịch chính xác mỗi 10 giây. Có endpoint webhook tự xác minh JWT/hash raw body; cấu hình self-hosted hiện chưa khai báo gửi webhook, nên không được coi webhook là đường đã bật sẵn. Reconciler vẫn thực hiện đối soát khi không có webhook.

## 4. Mô hình dữ liệu

Nguồn ORM: [models.py](backend/app/infra/db/models.py). Domain là luật nghiệp vụ; ORM là cấu trúc persistence; Pydantic schema là contract API. Một bảng không nhất thiết tương ứng một entity hoặc repository riêng.

| Bảng | ORM model | Nội dung chính |
|---|---|---|
| `users` | `UserModel` | Email/username, password hash tùy chọn cho tài khoản OAuth, hồ sơ |
| `refresh_tokens` | `RefreshTokenModel` | Token hash, hạn, trạng thái thu hồi |
| `rooms` | `RoomModel` | Tên, owner, riêng tư, mô tả, avatar, màu |
| `room_members` | `RoomMemberModel` | Membership, OWNER/ADMIN/MEMBER, nickname |
| `room_invites` | `RoomInviteModel` | Người mời/nhận, phòng, PENDING/ACCEPTED/REJECTED |
| `room_bans` | `RoomBanModel` | User bị xóa, phòng, người thực hiện |
| `messages` | `MessageModel` | TEXT/FILE/SYSTEM, reply, pin, edit, xóa mềm, `client_job_id` |
| `attachments` | `AttachmentModel` | Tên gốc/tên object, MIME, size, người upload |
| `reactions` | `ReactionModel` | Message/user/emoji |
| `calls` | `CallModel` | DIRECT/GROUP, AUDIO/VIDEO, trạng thái, các mốc thời gian, cleanup pending |
| `call_participants` | `CallParticipantModel` | User, trạng thái, joined/left, deadline kết nối và session ID |
| `startup_migrations` | Tạo bằng SQL trong migration helper | Lệnh startup migration đã áp dụng, mã băm nội dung và thời điểm |

```mermaid
erDiagram
    USERS ||--o{ REFRESH_TOKENS : owns
    USERS ||--o{ ROOMS : owns
    USERS ||--o{ ROOM_MEMBERS : joins
    ROOMS ||--o{ ROOM_MEMBERS : contains
    ROOMS ||--o{ ROOM_INVITES : has
    USERS ||--o{ ROOM_INVITES : receives
    ROOMS ||--o{ ROOM_BANS : records
    USERS ||--o{ ROOM_BANS : affected
    USERS ||--o{ MESSAGES : sends
    ROOMS ||--o{ MESSAGES : contains
    USERS ||--o{ ATTACHMENTS : uploads
    ATTACHMENTS o|--o{ MESSAGES : attaches
    MESSAGES ||--o{ REACTIONS : receives
    USERS ||--o{ REACTIONS : creates
    ROOMS o|--o{ CALLS : hosts
    USERS ||--o{ CALLS : initiates
    CALLS ||--o{ CALL_PARTICIPANTS : contains
    USERS ||--o{ CALL_PARTICIPANTS : participates
```

ER diagram tóm tắt quan hệ nghiệp vụ, không liệt kê mọi khóa ngoại phụ như người ghim, người mời hoặc self-reference của message.

### 4.1. Ràng buộc và index

- Email/username, refresh token hash và tên object attachment có tính duy nhất.
- Membership duy nhất theo `(room_id, user_id)`; reaction theo `(message_id, user_id, emoji)`; participant theo `(call_id, user_id)`.
- Ban duy nhất theo phòng/user; lời mời có ràng buộc theo phòng/người nhận/trạng thái.
- `messages.client_job_id` có unique constraint/index để hỗ trợ idempotency khi xử lý lại job.
- Message có index ghép theo phòng/thời gian và phòng/trạng thái ghim; call có các index phục vụ phòng, mode, status và thời gian.
- `reply_to_id`, `forwarded_from_id` tham chiếu message. Có cột trong model không đồng nghĩa đã có đầy đủ API/UI cho tính năng đó.

### 4.2. Khởi tạo và cập nhật schema

`main.py` gọi `Base.metadata.create_all()` để tạo bảng còn thiếu, rồi [startup_migrations.py](backend/app/infra/db/startup_migrations.py) chạy danh sách SQL đã khai báo. Với PostgreSQL, helper dùng advisory lock giữa các worker, lưu mã băm lệnh đã áp dụng, chạy từng lệnh trong transaction riêng và có retry khi gặp lỗi khóa theo logic helper.

Đây là cơ chế startup migration trong project, chưa phải Alembic. `create_all()` không tự thêm mọi cột/constraint vào bảng cũ; thay đổi schema mới cần lệnh migration tương ứng. Không xóa volume để xử lý thiếu cột trên Supabase.

## 5. Xác thực và phân quyền

### 5.1. Xác thực

HTTP dùng [AuthenticationMiddleware](backend/app/api/middlewares/auth_middleware.py) xác minh access JWT tập trung; `get_current_user_id` lấy danh tính đã gắn vào request. WebSocket xác thực token riêng khi mở kết nối.

Các endpoint auth, health, tài liệu và GET avatar được miễn access JWT. Login/Google/refresh vẫn kiểm tra credential theo luồng tương ứng. Webhook LiveKit miễn JWT ứng dụng nhưng tự xác minh chữ ký/token LiveKit và raw body. OPTIONS được cho qua để xử lý preflight. CORS không thay thế xác thực hoặc phân quyền.

Mật khẩu được hash bằng bcrypt; helper hiện cắt đầu vào ở 72 byte UTF-8 trước hash/verify. Refresh token lưu hash; access JWT có `sub`, `exp`, `type`.

### 5.2. Vai trò trong phòng

| Thao tác | OWNER | ADMIN | MEMBER |
|---|---|---|---|
| Gửi tin với membership hợp lệ | Có | Có | Có |
| Sửa/xóa tin của mình | Có | Có | Có |
| Xóa tin người khác, ghim/bỏ ghim | Có | Có | Không |
| Sửa thông tin/avatar phòng | Có | Có | Không |
| Thêm/mời thành viên | Có | Có | Không |
| Xóa thành viên | Có, không xóa OWNER | Xét thứ bậc, không xóa OWNER/ADMIN khác | Không |
| Đổi ADMIN/MEMBER | Có | Không | Không |
| Xóa phòng | Có | Không | Không |
| Rời phòng qua API leave | Không | Có | Có |

Vai trò thuộc từng membership, không phải role toàn hệ thống. Code đổi role chỉ nhận ADMIN/MEMBER, không có luồng chuyển OWNER trong endpoint này. Chủ phòng không được rời bằng API leave.

### 5.3. Quyền dữ liệu và realtime

- Danh sách chính là các phòng đã tham gia; tìm kiếm cho phép khám phá phòng công khai.
- Luồng đọc lịch sử, attachment, gửi file và subscribe WebSocket kiểm tra quyền/membership tương ứng.
- Phòng riêng tư cần thành viên hoặc được đưa vào theo luồng có quyền; user bị ban không tự join lại phòng công khai.
- Xóa/rời phòng có thao tác thu hồi subscription qua event publisher; không suy rằng mọi trạng thái presence đã được tập trung hóa chỉ vì có Redis Pub/Sub.
- Các đường avatar GET được công khai theo auth middleware; attachment GET cần Bearer token. Frontend xử lý attachment qua lớp API có xác thực.

## 6. Danh mục REST API

API nghiệp vụ dùng tiền tố `/api`; health ở `/health`, WebSocket ở `/ws`. JSON là định dạng mặc định; upload dùng multipart và download trả dữ liệu file/stream.

Request có bảo vệ cần header:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

Với multipart, để HTTP client tự đặt Content-Type và boundary. Ký hiệu JWT nghĩa là cần access token; service vẫn kiểm tra quyền tài nguyên. Public chỉ nghĩa là miễn access JWT, không bỏ kiểm tra credential của endpoint.

### 6.1. Auth

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| POST | `/api/auth/register` | Public | Đăng ký tài khoản |
| POST | `/api/auth/login` | Public | Đăng nhập email/mật khẩu |
| POST | `/api/auth/google` | Public | Xác minh Google ID token và đăng nhập |
| POST | `/api/auth/refresh` | Public | Rotation refresh token |

### 6.2. Rooms và members

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| POST | `/api/rooms` | JWT | Tạo phòng và OWNER qua UoW |
| GET | `/api/rooms` | JWT | Danh sách phòng đã tham gia, có query/cache |
| GET | `/api/rooms/search` | JWT | Tìm phòng công khai |
| GET | `/api/rooms/{room_id}` | JWT | Chi tiết phòng |
| PATCH | `/api/rooms/{room_id}` | JWT | Sửa thông tin/màu phòng |
| DELETE | `/api/rooms/{room_id}` | JWT | Xóa phòng |
| POST | `/api/rooms/{room_id}/avatar` | JWT | Upload avatar phòng |
| GET | `/api/rooms/{room_id}/avatar` | Public | Trả avatar phòng |
| GET | `/api/rooms/{room_id}/active-call` | JWT | Cuộc gọi nhóm đang mở |
| GET | `/api/rooms/{room_id}/media` | JWT | Danh sách media trong phòng |
| POST | `/api/rooms/{room_id}/join` | JWT | Tham gia phòng công khai |
| DELETE | `/api/rooms/{room_id}/leave` | JWT | Rời phòng |
| GET | `/api/rooms/{room_id}/members` | JWT | Danh sách thành viên |
| POST | `/api/rooms/{room_id}/members` | JWT | Thêm trực tiếp thành viên |
| POST | `/api/rooms/{room_id}/invites` | JWT | Tạo lời mời chờ chấp nhận |
| GET | `/api/rooms/notifications/invites` | JWT | Lời mời của user hiện tại |
| POST | `/api/rooms/notifications/invites/{invite_id}/accept` | JWT | Chấp nhận lời mời |
| POST | `/api/rooms/notifications/invites/{invite_id}/reject` | JWT | Từ chối lời mời |
| DELETE | `/api/rooms/{room_id}/members/{user_id}` | JWT | Xóa thành viên và xử lý quyền liên quan |
| PATCH | `/api/rooms/{room_id}/members/{user_id}/role` | JWT | Đổi ADMIN/MEMBER |
| PATCH | `/api/rooms/{room_id}/members/{user_id}/nickname` | JWT | Đổi nickname trong phòng |

### 6.3. Messages, attachment và reaction

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| POST | `/api/rooms/{room_id}/messages` | JWT | Gửi text/reply: 201 trực tiếp hoặc 202 queued |
| POST | `/api/rooms/{room_id}/messages/upload` | JWT | Upload file + caption qua multipart |
| GET | `/api/rooms/{room_id}/messages` | JWT | Lịch sử, limit/offset |
| GET | `/api/rooms/{room_id}/pinned-messages` | JWT | Danh sách tin ghim |
| DELETE | `/api/messages/{message_id}` | JWT | Xóa mềm tin |
| PATCH | `/api/messages/{message_id}` | JWT | Sửa nội dung |
| POST | `/api/messages/{message_id}/pin` | JWT | Ghim tin |
| DELETE | `/api/messages/{message_id}/pin` | JWT | Bỏ ghim |
| POST | `/api/messages/{message_id}/reactions` | JWT | Bật/tắt reaction cùng emoji |
| GET | `/api/attachments/{attachment_id}` | JWT | Tải/hiển thị attachment có kiểm tra quyền |

### 6.4. Users

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| GET | `/api/users/me` | JWT | Hồ sơ hiện tại |
| PATCH | `/api/users/me` | JWT | Sửa hồ sơ |
| POST | `/api/users/me/avatar` | JWT | Upload avatar cá nhân |
| GET | `/api/users/search` | JWT | Tìm user qua q |
| GET | `/api/users/online` | JWT | Online trong worker xử lý request |
| GET | `/api/users/{user_id}` | JWT | Hồ sơ của user |
| GET | `/api/users/{user_id}/avatar` | Public | Trả avatar cá nhân |

### 6.5. Calls

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| GET | `/api/calls/config` | JWT | ICE, thời gian đổ chuông, GROUP transport/availability |
| POST | `/api/calls` | JWT | Tạo DIRECT |
| POST | `/api/calls/group` | JWT | Tạo GROUP |
| POST | `/api/calls/{call_id}/join` | JWT | Tham gia GROUP |
| POST | `/api/calls/{call_id}/leave` | JWT | Rời GROUP và yêu cầu cleanup media |
| POST | `/api/calls/{call_id}/sfu-session` | JWT | Cấp URL/token tham gia SFU theo quyền |
| POST | `/api/calls/{call_id}/sfu-sync` | JWT | Yêu cầu đối soát trạng thái GROUP |
| POST | `/api/calls/livekit/webhook` | LiveKit signature | Nhận webhook LiveKit, ẩn khỏi OpenAPI |
| GET | `/api/calls` | JWT | Lịch sử cuộc gọi |
| GET | `/api/calls/{call_id}` | JWT | Chi tiết cuộc gọi |
| POST | `/api/calls/{call_id}/accept` | JWT | Nhận DIRECT |
| POST | `/api/calls/{call_id}/decline` | JWT | Từ chối DIRECT |
| POST | `/api/calls/{call_id}/end` | JWT | Kết thúc cuộc gọi theo luật nghiệp vụ |

### 6.6. Health

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| GET | `/health` | Public | Phiên bản, online worker, cache stats |
| GET | `/health/live` | Public | Liveness của process/monitor |
| GET | `/health/ready` | Public | Trạng thái phụ thuộc và readiness |

### 6.7. Response và lỗi

| Mã | Ý nghĩa thường gặp |
|---|---|
| 200 / 201 / 204 | Thành công theo endpoint; 201 của gửi trực tiếp xác nhận đã tạo tin |
| 202 | Text được nhận vào queue, chưa xác nhận persist/delivery |
| 400 | Dữ liệu hoặc luật nghiệp vụ không hợp lệ |
| 401 | Thiếu/sai/hết hạn access token |
| 403 | Thiếu quyền tài nguyên |
| 404 | Không tìm thấy tài nguyên theo endpoint |
| 409 | Xung đột trạng thái cuộc gọi ở các handler tương ứng |
| 413 | Request body vượt trần của lớp proxy/middleware; giới hạn entity có thể trả lỗi nghiệp vụ khác |
| 422 | Validation Pydantic |
| 429 | Rate limit Nginx hoặc backend |
| 503 | Health guard, không truy cập được media, queue đầy hoặc Bulkhead đầy; xem body để phân biệt |

Bulkhead đầy có `code` riêng và `Retry-After`; health/queue có response khác. Không coi mọi 503 là cùng nguyên nhân. Cơ chế auth middleware chưa được khai báo thành Bearer security scheme trong OpenAPI; dùng REST client gửi header khi cần thử endpoint có bảo vệ. Schema request/response cụ thể nằm trong `backend/app/api/schemas/` và `/api/openapi.json`.

## 7. WebSocket và WebRTC

### 7.1. Địa chỉ và định dạng thông điệp

Qua Nginx, socket dùng `wss://<host>/ws?token=<access_token>`. Frontend dùng cùng origin với trang khi không ở cổng 3000. Chế độ phát triển frontend cổng 3000 chuyển tới `http://<hostname>:8000/api` và `ws://<hostname>:8000/ws`, xem [api.js](frontend/js/api.js).

Client gửi từng JSON message độc lập:

```json
{"action":"subscribe","room_id":1}
```

```json
{"action":"typing.start","room_id":1}
```

```json
{"action":"ping"}
```

Server dùng envelope `event` và `data`, ví dụ rút gọn:

```json
{"event":"message.created","data":{"message":{"id":123,"room_id":1}}}
```

| Action từ client | Vai trò |
|---|---|
| `subscribe` | Theo dõi phòng sau kiểm tra membership |
| `unsubscribe` | Bỏ theo dõi phòng |
| `typing.start`, `typing.stop` | Trạng thái soạn tin, cần quyền phòng |
| `ping` | Heartbeat, server trả `pong` |
| `call.signal` | Relay offer/answer/ICE cho DIRECT theo quyền cuộc gọi |

Ví dụ hình dạng signaling DIRECT, SDP chỉ là placeholder:

```json
{"action":"call.signal","call_id":12,"to_user_id":2,"signal":{"type":"offer","sdp":"<SDP>"}}
```

Payload thực tế theo frontend [call.js](frontend/js/call.js) và validation/relay của CallService. Media audio/video không được gửi trong các JSON message này.

### 7.2. Nhóm sự kiện

| Nhóm | Sự kiện tiêu biểu |
|---|---|
| Kết nối | `connected`, `subscribed`, `pong`, `error` |
| Tin nhắn | `message.created`, `message.updated`, `message.deleted`, `message.reaction`, `message.pinned`, `message.failed` |
| Phòng | `room.created`, `room.invite`, `room.summary_updated`, `room.updated`, `room.deleted`, `room.avatar_updated`, `room.nickname_updated`, `room.member_joined`, `room.member_left`, `room.role_changed` |
| User/typing | `user.updated`, `user.online`, `user.offline`, `typing.start`, `typing.stop` |
| Cuộc gọi | `call.incoming`, `call.accepted`, `call.ended`, `call.signal`, `call.error`, `call.room_started`, `call.room_updated`, `call.room_ended`, `call.participant_joined`, `call.participant_left` |

Payload đầy đủ khác nhau theo event; xem publisher trong service, ConnectionManager và handler frontend. Đây là danh sách sự kiện, không phải mọi event đều gửi cho tất cả socket.

### 7.3. Heartbeat, reconnect và nhiều worker

Frontend gửi ping mỗi 30 giây; backend mặc định đóng nếu không nhận frame trong 90 giây. Mã đóng 4001 dành cho token không hợp lệ, 4002 cho idle timeout. Frontend có reconnect và đăng ký lại phòng đang xem.

ConnectionManager giữ socket, subscription và một số trạng thái realtime trong RAM từng process. Redis Pub/Sub giúp worker khác nhận event; `origin_id` tránh nhận lại chính event mình đã phát. Điều này cho phép chuyển tin giữa các worker nhưng không đồng nghĩa toàn bộ presence/quyền trong RAM đã được lưu tập trung.

`GET /api/users/online` và số online trong `/health` phản ánh worker xử lý request. Đường broadcast cục bộ hiện chờ gửi theo vòng lặp; không có bounded queue/sender riêng cho từng socket. Không mô tả WebSocket backpressure là cải tiến đang được bật trong mã hiện tại.

### 7.4. Phân biệt DIRECT và GROUP

| Nội dung | DIRECT 1–1 | GROUP |
|---|---|---|
| Media | WebRTC P2P, TURN relay khi cần | LiveKit SFU |
| Signaling | REST vòng đời và WebSocket `call.signal` | REST admission/session; signaling/media SDK với LiveKit |
| Cấu hình media | `ICE_SERVERS` | `LIVEKIT_*` và cấu hình server/Cloud |
| Call status | RINGING, ACTIVE, các trạng thái kết thúc | ACTIVE khi mở; kết thúc theo vòng đời nhóm |
| Participant | INVITED/JOINED/DECLINED/LEFT tùy luồng | Có thêm CONNECTING/RECONNECTING, deadline và session ID |
| Xác nhận tham gia media | PeerConnection của browser | Snapshot LiveKit và đối soát backend |

Các participant ở CONNECTING/RECONNECTING còn được giữ trong admission theo luật hiện tại nhưng không đồng nghĩa đang nhận/phát media thành công. `active_participant_ids` của response lấy participant JOINED.

Self-hosted và Cloud dùng cùng adapter/SDK; việc đổi deployment không chuyển media 1–1 sang SFU. STUN giúp tìm đường, TURN relay khi cần; tunnel web không tự giải quyết mọi đường media. `GROUP_CALL_MAX_PARTICIPANTS=0` không giới hạn ở ứng dụng nhưng vẫn có giới hạn tài nguyên/quota của môi trường.

## 8. Health Monitoring

### 8.1. Health endpoint

| Endpoint | Hành vi |
|---|---|
| `/health` | Endpoint tương thích: status, phiên bản, online trong process và cache stats |
| `/health/live` | Không truy vấn DB trực tiếp; kiểm tra vòng monitor còn chạy và event loop phản hồi |
| `/health/ready` | Snapshot từng component, latency, detail, thời điểm; trả 503 khi component critical DOWN |

Database là critical. Redis, Storage, LiveKit và task nền theo cấu hình được theo dõi với phạm vi tương ứng; trạng thái `degraded` có thể vẫn trả 200. LiveKit probe chỉ được đăng ký khi đủ cấu hình; task consumer chỉ khi bật queue; reconciler chỉ khi LiveKit được cấu hình.

DB health dùng kết nối probe riêng thay vì lấy từ pool request. Probe vẫn phản hồi nhưng pool chính đã đầy có thể báo degraded với detail mức sử dụng pool; không mặc định coi pool đầy là DB chết.

### 8.2. Fail-fast và graceful degradation

FailFastMiddleware đọc trạng thái monitor đã đo, không mở kết nối kiểm tra DB trên mỗi request. DB được xác nhận DOWN thì các đường `/api/` bị từ chối sớm bằng 503. Storage/LiveKit có guard tại các route phụ thuộc để không kéo theo việc chờ timeout dài của chức năng khác.

Health monitoring kiểm tra chủ động; không đồng nhất với Circuit Breaker theo số lỗi request thật. Circuit Breaker Redis cache là cơ chế riêng: tạm bỏ qua Redis sau lỗi để fallback DB. Rate limit middleware cũng có timeout/ngắt mạch và hành vi fail-open khi Redis lỗi theo mã của nó. Các cơ chế fallback này không có nghĩa queue hoặc Pub/Sub vẫn hoạt động đầy đủ khi Redis ngừng chạy.

Hướng dẫn bật autoheal, xem log và restart/recreate nằm trong [RUN_GUIDE.md](RUN_GUIDE.md#11-vận-hành-cập-nhật-và-dừng-hệ-thống).

## 9. Benchmark và kết quả đo

### 9.1. Môi trường benchmark

[docker-compose.bench.yml](docker-compose.bench.yml) dùng project name `team-chat-bench`, tách khỏi Compose ứng dụng:

| Thành phần | Benchmark mặc định |
|---|---|
| Database | PostgreSQL 16 local, host port 5433, DB `teamchat_bench` |
| Storage | Local volume `bench_uploads` |
| Redis | Service riêng, host port 6380; backend dùng DB 1 |
| Backend | Host port 8001; `BENCH_WORKERS=1` nếu không override |
| JWT | Secret benchmark riêng, khác token ứng dụng |
| Frontend/proxy | Không có Nginx; generator gọi backend trực tiếp |
| LiveKit | Profile tùy chọn; các cổng có thể xung đột với self-hosted ứng dụng trên cùng host |

Compose benchmark không khai báo `env_file` để nạp toàn bộ `.env` host vào container. Tuy nhiên Compose vẫn nội suy các biến được khai báo từ shell/`.env`, gồm credentials LiveKit. Một số environment bị cố định/ánh xạ riêng; không suy rằng mọi biến `.env` ứng dụng tự đi vào benchmark. Nếu tự tạo `backend/.env`, backend bind mount và Settings cũng có thể đọc file đó.

Cách dựng môi trường, seed và chạy công cụ đo nằm trong [RUN_GUIDE.md](RUN_GUIDE.md#benchmark).

### 9.2. Báo cáo và dữ liệu có sẵn

| Thí nghiệm | Báo cáo / thư mục kết quả |
|---|---|
| Redis Pub/Sub | [01_redis_pubsub](benchmark/experiments/01_redis_pubsub/README.md) |
| N+1 danh sách phòng | [02_rooms_n_plus_1](benchmark/experiments/02_rooms_n_plus_1/README.md) |
| Cache-Aside | [03_cache_aside](benchmark/experiments/03_cache_aside/README.md) |
| N+1 lịch sử | [04_history_n_plus_1](benchmark/experiments/04_history_n_plus_1/README.md) |
| SFU | [05_group_sfu](benchmark/experiments/05_group_sfu/report_summary.md) |
| Rate Limiting | [06_rate_limit](benchmark/experiments/06_rate_limit/README.md) |
| Unit of Work | [07_unit_of_work](benchmark/experiments/07_unit_of_work/results/report_summary.md) |
| Message Queue | [08_message_queue](benchmark/experiments/08_message_queue/README.md) |
| Health Monitoring | [09_health_monitoring](benchmark/experiments/09_health_monitoring/README.md) |
| Bulkhead | [10_file_bulkhead](benchmark/experiments/10_file_bulkhead/results/report_summary.md) |

Giữ cấu hình/snapshot của từng kết quả khi diễn giải; không coi kết quả cũ là số đo lại trên mã nguồn hiện tại. README dẫn nguồn kết quả trong repository, không thêm baseline hoặc số liệu ngoài project.

## 10. Giới hạn hiện tại

### 10.1. Phạm vi triển khai

- Mặc định Dockerfile chạy 1 worker; Compose ứng dụng không có biến `WORKERS` để tự đổi command. Nhiều worker cần override Uvicorn và tính lại pool DB/ngân sách file.
- Redis Pub/Sub hỗ trợ chuyển event giữa worker, nhưng socket/subscription/presence vẫn có phần nằm trong process. Pub/Sub không cung cấp replay event đã lỡ.
- Broadcast WebSocket cục bộ vẫn gửi theo vòng lặp; không có bounded queue từng socket. Không có cải tiến WebSocket backpressure trong trạng thái mã nguồn hiện tại.
- Bulkhead là admission theo process cho attachment, không bảo vệ mọi loại file/avatar và không có executor hoặc băng thông riêng. Adapter Supabase vẫn giữ toàn bộ file trong RAM.
- UoW áp dụng các use case đã nêu, không phải mọi repository đều hết commit riêng. Cleanup Storage là best-effort, không có atomic commit giữa DB và bucket.
- Reconciler và consumer nằm trong mỗi worker; tăng worker làm tăng số task nền. Đối soát GROUP không dựa riêng vào online chat.
- LiveKit self-hosted YAML hiện phục vụ local/LAN; Internet cần đường media/NAT/TURN phù hợp. Receiver webhook có trong mã nhưng sender chưa khai báo trong YAML hiện tại.
- Startup migration chạy SQL đã khai báo, không tự sinh migration từ mọi thay đổi model. Project chưa dùng Alembic.
- Frontend phụ thuộc một số CDN; môi trường không có Internet có thể thiếu thư viện/giao diện.

Cài đặt, cấu hình, xử lý sự cố và checklist trình bày nằm trong [RUN_GUIDE.md](RUN_GUIDE.md). Tài liệu chuyên đề khác nằm trong [docs/](docs/).
