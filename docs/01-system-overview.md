# 1. Tổng quan hệ thống

Team Chat cung cấp chat theo phòng, quản lý tài khoản/thành viên và cuộc gọi thoại/video. Hệ thống vẫn là monolith phân tầng; các dịch vụ nghiệp vụ chạy trong FastAPI, còn DB, object storage, Redis và SFU là các phụ thuộc hạ tầng.

## Thành phần

| Thành phần | Trách nhiệm |
|---|---|
| Browser | Render giao diện, REST, WebSocket, capture/playback media |
| Nginx `web` | Frontend tĩnh, TLS termination, reverse proxy API/WS và signaling LiveKit local |
| FastAPI `backend` | Xác thực, phân quyền, use case, persistence, event và điều phối cuộc gọi |
| Supabase PostgreSQL | User, room, membership, message, metadata file, token và cuộc gọi |
| Supabase Storage | Object attachment/avatar của môi trường ứng dụng |
| Redis | Event Pub/Sub, room cache, rate-limit counter và queue khi bật |
| LiveKit | SFU cho GROUP; self-hosted hoặc Cloud |
| STUN/TURN của DIRECT | Tìm đường/relay media giữa hai browser khi cần |

[Compose ứng dụng](../docker-compose.yml) chạy Redis/backend/web; profile `livekit` thêm server SFU local, `autoheal` thêm cơ chế restart unhealthy. DB local chỉ thuộc [Compose benchmark](../docker-compose.bench.yml). Compose hiện không có coturn.

## Ba kênh giao tiếp

| Kênh | Dữ liệu | Đường đi |
|---|---|---|
| REST | Login, phòng, tin nhắn, file, lifecycle/admission cuộc gọi | Browser → Nginx → backend |
| WebSocket | Event, subscribe, typing, heartbeat, DIRECT signaling | Browser ↔ Nginx ↔ ConnectionManager |
| WebRTC media | Audio/video | DIRECT: P2P/TURN; GROUP: browser ↔ LiveKit SFU |

Quy ước ghi nghiệp vụ qua REST và nhận thay đổi qua WebSocket không có nghĩa WebSocket hoàn toàn chỉ đọc: client vẫn gửi subscribe, typing, ping và `call.signal`. GROUP có signaling SDK riêng tới LiveKit; offer/answer/ICE của GROUP không relay qua `call.signal` ứng dụng.

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Nginx
    participant A as Backend
    participant D as PostgreSQL
    participant R as Redis
    participant S as LiveKit SFU
    B->>N: REST gửi text
    N->>A: POST messages
    A->>D: Ghi trực tiếp khi queue tắt
    A->>R: Publish sự kiện
    A-->>B: Response và WebSocket event
    B->>A: Xin SFU session cho GROUP
    A->>S: Room API
    A-->>B: URL + participant token
    B<<->>S: GROUP media qua SDK
```

Nếu bật queue, bước nhận text vào Redis trả 202 trước persist; consumer ghi DB và phát event sau. Response nhanh hơn không tự chứng minh tin đã được lưu/giao thành công.

## Phạm vi tính năng

- Tài khoản: đăng ký, email/password, Google ID token, rotation refresh token, hồ sơ/avatar.
- Phòng: công khai/riêng tư, tìm kiếm, join/leave, OWNER/ADMIN/MEMBER, lời mời, ban và nickname.
- Chat: TEXT/FILE/SYSTEM, lịch sử, edit, xóa mềm, pin và reaction.
- Realtime: subscription, typing, user/call/message/room event; Redis chuyển event giữa worker.
- DIRECT: thoại/video 1–1, đổ chuông và signaling P2P.
- GROUP: LiveKit SFU, admission, reconnect và đối soát participant.

Backend nhận `reply_to_id`, nhưng giao diện composer hiện chưa triển khai luồng trả lời đầy đủ. Cột forwarding không chứng minh có tính năng chuyển tiếp. UI lịch sử chưa có luồng cuộn tải trang cũ đầy đủ; xem [chat](09-chat-features.md) và [frontend](04-frontend.md).

## Những giới hạn cần phân biệt

Dockerfile mặc định 1 worker nhưng có thể override nhiều worker; Pub/Sub đã được cài đặt. Socket và presence vẫn có phần nằm trong RAM từng worker. Gọi nhóm không còn trần mesh 6 người; setting 0 chỉ bỏ trần ứng dụng, không bảo đảm SFU vô hạn.

UoW áp dụng một số use case; Bulkhead là admission attachment theo worker. Các cơ chế đó không biến backend thành hệ thống không trạng thái hoàn toàn và không loại bỏ mọi điểm nghẽn.

Nguồn: [main.py](../backend/app/main.py), [dependencies.py](../backend/app/api/dependencies.py), [frontend](../frontend/js/), [kiến trúc](02-architecture.md).
