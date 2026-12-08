# 14. Luồng xử lý xuyên tầng

Tài liệu dùng tên file/hàm trong mã để lần theo request. Các bước là mô tả đường chạy, không phải log của một phép kiểm thử mới.

## Login

```text
app.js / api.login
 → routers/auth.py: login
 → AuthService.login
 → UserRepository.get_by_email + verify_password
 → create_access_token + generate_refresh_token
 → RefreshTokenRepository.create
 → TokenResponse → api.setSession
```

Register tạo user nhưng chưa cấp phiên; Google login đi qua verify ID token và email_verified rồi tạo/tìm user. Xem [auth](06-authentication-authorization.md).

## Refresh token với UoW

```mermaid
sequenceDiagram
    participant F as api.js
    participant A as auth router
    participant S as AuthService
    participant U as SqlAlchemyUnitOfWork
    participant D as PostgreSQL
    F->>A: POST auth/refresh
    A->>S: rotate_refresh_token
    S->>U: mở session riêng
    U->>D: đọc token có row lock
    S->>U: revoke cũ + tạo mới
    U->>D: commit một transaction
    S-->>F: access + refresh mới
```

Nhánh reuse khác: thu hồi token user, commit, sau đó trả lỗi. Không throw trước commit rồi mong thu hồi vẫn tồn tại.

## Tạo phòng

`rooms.js → api.createRoom → rooms.py → RoomService.create_room → UoW.rooms.create → UoW.rooms.add_member(OWNER) → uow.commit → room.created`.

Hai write dùng session UoW, không phải hai commit repository độc lập. Event được phát sau commit.

## Danh sách phòng và cache

`rooms.py:list_rooms → IRoomQueries → CachedRoomQueries → Redis cache membership/summary → cache miss gọi RoomQueries/RoomRepository → ghép response`.

Đường ghi phát event qua RoomCacheInvalidator ở các service được wiring publisher này, xóa key rồi chuyển tiếp realtime. Một số router phát trực tiếp ConnectionManager, nên không mô tả tất cả event đều tự đi qua invalidator.

## Gửi text trực tiếp

```text
messages.js → api.sendMessage → POST messages
 → asyncio.to_thread(_send_message_sync)
 → SessionLocal + MessageService
 → validate_send_message
 → MessageRepository.create / commit mặc định
 → event publisher → ConnectionManager / Redis Pub/Sub
 → HTTP 201 và message.created đến client theo đường độc lập
```

UI bỏ tin trùng theo ID; không có một ACK chung bảo đảm response và mọi event cùng hoàn tất. Event dispatch có thể chưa giao xong khi API trả.

## Gửi text qua queue

```text
POST text
 → validate schema/domain và membership cache/DB
 → message_queue.enqueue
 → HTTP 202
 → consumer nhận/batch validate
 → persist DB, client_job_id chống ghi trùng
 → event + complete/ACK queue
```

Recovery có heartbeat/lease, retry/backoff và dead-letter theo implementation. 202 không đồng nghĩa persist; DB commit và publish/Redis completion là các ranh giới khác nhau, không phải transaction phân tán duy nhất.

## Upload/download và Bulkhead

```mermaid
flowchart TB
    A[Request attachment] --> B{Slot chung worker còn?}
    B -->|Không| X[503 + Retry-After]
    B -->|Có| C[Nhận slot, chạy app phía trong]
    C --> U[Upload: quyền đọc ngắn, Storage.save]
    U --> M[UoW: kiểm tra lại quyền, attachment + FILE]
    M --> K[Commit, event, response]
    C --> D[Download: quyền, Storage.open_stream]
    D --> S[AttachmentStreamingResponse]
    K --> F[App/cleanup hoàn tất, trả slot]
    S --> F
```

Upload lỗi sau lưu object có cleanup bù. Download đóng stream trong finally có shield. Không nhả ngân sách chỉ vì HTTP waiter bị cancel nếu tác vụ bên trong chưa xong.

## DIRECT call

`call.js → calls.py/CallService.start_call → CallRepository → incoming → accept → call.signal qua ws.py → relay_signal → PeerConnection media`.

REST lưu lifecycle; WS relay signal sau kiểm tra; P2P/TURN truyền media. DIRECT không dùng Room API SFU.

## GROUP call

`call.js → group/join → CallService admission → sfu-session → GroupMediaService.session → LiveKitGateway.ensure_room → kiểm tra lại admission → token → GroupSfuTransport.connect`.

Media browser ↔ LiveKit. `sfu-sync`/reconciler đọc snapshot, cập nhật state/session/deadline và dọn participant/room. Webhook receiver có thể kích hoạt sync sau verify; sender self-hosted chưa cấu hình trong YAML hiện tại.

## Rời/xóa thành viên

RoomService kiểm tra vai trò, sửa membership/ban, phát member event và revoke subscription cục bộ. Router liên quan còn gọi GroupMediaService để loại participant khỏi GROUP. Không có guarantee mọi socket ở mọi worker bị thu hồi tức thời; xem [realtime](08-websocket-realtime.md).

## Health

Adapters probe → HealthMonitor cập nhật snapshot → readiness/guard đọc trạng thái → fail-fast DB hoặc hạn chế chức năng phụ thuộc. Liveness kiểm tra monitor/loop, không ping DB trực tiếp. Consumer/reconciler chỉ có task health khi được bật.

Nguồn: [routers](../backend/app/api/routers/), [services](../backend/app/services/), [dependencies.py](../backend/app/api/dependencies.py), [infra](../backend/app/infra/).
