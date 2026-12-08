# Team Chat — Tài liệu kỹ thuật

Bộ tài liệu mô tả cấu trúc và hành vi có trong mã nguồn hiện tại. [README chính](../README.md) là bản tổng quan; [RUN_GUIDE](../RUN_GUIDE.md) là nơi tập trung hướng dẫn cài đặt, cấu hình và lệnh chạy. Các tài liệu trong thư mục này giải thích từng phần của hệ thống và dẫn tới mã nguồn liên quan.

## Thành phần hiện tại

Team Chat là monolith phân tầng với FastAPI/Uvicorn, frontend HTML/CSS/JavaScript và Nginx HTTPS. Môi trường ứng dụng lưu dữ liệu/file trên Supabase; Redis phục vụ Pub/Sub, cache, rate limit và queue tùy chọn. Gọi 1–1 giữ WebRTC P2P; gọi nhóm dùng LiveKit SFU, chọn self-hosted hoặc Cloud bằng cấu hình.

```mermaid
flowchart LR
    B[Browser] <-->|HTTPS / WSS| W[Nginx]
    W <-->|REST / WebSocket| A[FastAPI]
    A <--> D[(Supabase PostgreSQL)]
    A <--> S[(Supabase Storage)]
    A <--> R[(Redis)]
    A <-->|Room API| L[LiveKit self-hosted hoặc Cloud]
    B <-->|GROUP media| L
    B <-->|DIRECT media hoặc TURN| P[Browser khác]
```

Compose ứng dụng có `redis`, `backend`, `web`; `livekit` và `autoheal` là profile tùy chọn. Không có DB local hoặc coturn trong Compose ứng dụng. Benchmark có Compose riêng với PostgreSQL/Storage local và JWT riêng.

## Mục lục

| Tài liệu | Nội dung |
|---|---|
| [01 — Tổng quan](01-system-overview.md) | Thành phần, giao tiếp và phạm vi tính năng |
| [02 — Kiến trúc](02-architecture.md) | Phân tầng, interface, query/cache, UoW và ranh giới thực tế |
| [03 — Backend](03-backend.md) | Startup/shutdown, middleware, DI, session và task nền |
| [04 — Frontend](04-frontend.md) | Thứ tự nạp, REST/WS, trạng thái, DIRECT/GROUP |
| [05 — Database](05-database.md) | Domain, các bảng ORM, ràng buộc, index và startup migration |
| [06 — Xác thực và phân quyền](06-authentication-authorization.md) | JWT, Google, rotation UoW và quyền phòng |
| [07 — REST API](07-rest-api.md) | Đủ các HTTP route, response và xác thực |
| [08 — WebSocket](08-websocket-realtime.md) | Protocol, Pub/Sub, heartbeat, presence và giới hạn |
| [09 — Chat](09-chat-features.md) | Phòng, lời mời, tin nhắn, queue, reaction và giao diện |
| [10 — Cuộc gọi](10-call-features.md) | DIRECT P2P, GROUP SFU, admission, webhook/reconciler |
| [11 — File Storage](11-file-storage.md) | Supabase/local, UoW metadata, download cleanup và Bulkhead |
| [12 — Deployment](12-deployment.md) | Container, cổng, volume, health và hai môi trường |
| [13 — Security](13-security.md) | Cơ chế bảo vệ đã cài đặt và giới hạn |
| [14 — Code flow](14-code-flow.md) | Các luồng xuyên tầng với tên hàm/file |
| [15 — Dịch vụ ngoài](15-third-party-services.md) | Vai trò Supabase, Google, LiveKit, STUN/TURN, CDN, tunnel |
| [16 — Truy cập khác mạng](16-goi-xuyen-mang-lam-may-chu.md) | Web/signaling/media, local/LAN/Internet và chẩn đoán |
| [17 — Kiến trúc pha 2](17-kien-truc-pha-2.md) | Các cơ chế đang có và liên kết kết quả trong project |

## Đọc theo nhu cầu

- Chạy ứng dụng: [RUN_GUIDE](../RUN_GUIDE.md).
- Hiểu hệ thống: 01 → 02 → 03 → 14.
- Phòng/tin nhắn: 06 → 09 → 08 → 07.
- SFU: 10 → 16; UoW: 02 → 05 → 14; Bulkhead: 11 → 03.
- Vận hành/đo tải: 12 → 17 và báo cáo từng thí nghiệm trong `benchmark/experiments/`.

## Nguồn đối chiếu

| Nội dung | Nguồn |
|---|---|
| Cấu hình và deployment | [.env.example](../.env.example), [Settings](../backend/app/config.py), [Compose](../docker-compose.yml) |
| Wiring/lifecycle | [dependencies.py](../backend/app/api/dependencies.py), [main.py](../backend/app/main.py) |
| API | [routers](../backend/app/api/routers/), [schemas](../backend/app/api/schemas/) |
| Persistence | [models.py](../backend/app/infra/db/models.py), [repositories](../backend/app/repositories/) |
| Frontend | [index.html](../frontend/index.html), [JavaScript](../frontend/js/) |

Mô tả mã nguồn không đồng nghĩa đã kiểm thử runtime trên mọi môi trường. Kết quả đo chỉ dẫn từ file trong repository, theo cấu hình/snapshot của từng lượt; không suy thành sức chịu tải chung cho bản đang chạy.
