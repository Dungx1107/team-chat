# 17. Kiến trúc hiện tại và các cơ chế pha 2

Project vẫn là monolith phân tầng. Tài liệu liệt kê các cơ chế hiện có trong mã, không dùng trạng thái “đang làm” của tài liệu cũ thay cho source và không khẳng định một snapshot lịch sử là bản đang chạy.

## Thành phần

```mermaid
flowchart LR
    F[Frontend HTML / CSS / JS] <-->|HTTPS / WSS| N[Nginx]
    N <--> A[FastAPI: API, service, domain, adapters]
    A <--> P[(Supabase PostgreSQL)]
    A <--> S[(Supabase Storage)]
    A <--> R[(Redis: Pub/Sub, cache, limits, queue)]
    A <-->|Room API| L[LiveKit self-hosted hoặc Cloud]
    F <-->|GROUP media| L
    F <-->|DIRECT P2P/TURN| B[Browser khác]
```

Backend mặc định 1 Uvicorn worker trong Dockerfile nhưng có thể override nhiều worker. Consumer, monitor, reconciler và registry socket được tạo trong worker tương ứng. Redis cho phép chuyển event/cache chung nhưng không tập trung hóa toàn bộ state trong RAM.

## Cơ chế đang có

| Cơ chế | Thay đổi ở tầng nào | Cách hoạt động / giới hạn |
|---|---|---|
| Supabase PostgreSQL/Storage | Infrastructure/deployment | Dữ liệu/file ngoài host; không có DB local ứng dụng |
| Batch Query phòng/lịch sử | Repository/data access | Ghép dữ liệu theo lô ở các đường đã tối ưu, không bảo đảm mọi route hết N+1 |
| Redis Pub/Sub | Realtime infrastructure | Event giữa worker, origin_id bỏ self-echo; registry vẫn local |
| Cache-Aside, CQRS mức nhẹ | Query + cache infrastructure | Danh sách phòng tách đường đọc; membership/summary cache và invalidation |
| Circuit Breaker cache | Redis adapter | Lỗi Redis tạm bỏ qua cache, fallback DB |
| Rate Limiting | Nginx + API middleware | Auth theo IP; text/upload theo user qua Redis Lua |
| Queue-Based Load Leveling, Competing Consumers | API/consumer/queue/repository | 202 admission, batch persist, recovery/retry và idempotency job |
| Health Endpoint Monitoring | Infrastructure/application/API/deployment | Probe nền, readiness/liveness, fail-fast và guard theo chức năng |
| SFU | Realtime/media + application + frontend | GROUP LiveKit, DIRECT giữ P2P; admission/snapshot/cleanup |
| Unit of Work | Domain port + service + data access | Transaction cho create room, refresh và FILE metadata |
| Admission Bulkhead | ASGI middleware | 16 slot chung attachment mỗi worker, reject sớm khi đầy |
| Startup migration helper | DB infrastructure/startup | Ledger hash, advisory lock, từng transaction; chưa có Alembic |

Nguồn tổng hợp: [kiến trúc](02-architecture.md), [backend](03-backend.md), [database](05-database.md), [realtime](08-websocket-realtime.md), [SFU](10-call-features.md), [file/UoW/Bulkhead](11-file-storage.md).

## SFU, UoW và Bulkhead giải quyết các ranh giới khác nhau

| Nội dung | SFU | UoW | Bulkhead |
|---|---|---|---|
| Điểm tác động | Media GROUP | Transaction DB theo use case | Admission công việc attachment |
| Bảo toàn | DIRECT P2P | Hành vi repository ngoài phạm vi UoW | Text/avatar không dùng ngân sách file |
| Cơ chế chính | Forward track qua SFU, token/room, reconcile | Flush + một commit/rollback | Counter task local, full → 503, cleanup trước trả slot |
| Giới hạn | Mạng/CPU/băng thông/quota, worker reconciler | Không atomic với Storage/event bus | Không executor riêng, không giới hạn tập trung nhiều worker |

Không có WebSocket backpressure từng socket hoặc Sidecar được bổ sung trong trạng thái mã đang mô tả. Không gắn các pattern chưa có vào danh sách chỉ vì từng được đề xuất.

## Hai môi trường

| Nội dung | Ứng dụng | Benchmark mặc định |
|---|---|---|
| DB | Supabase | PostgreSQL local |
| File | Supabase Storage | Local volume |
| Ingress | Nginx HTTPS | Backend trực tiếp port 8001 |
| JWT | Secret ứng dụng | Secret riêng |
| Cache/queue/PubSub | Theo Settings/Compose | BENCH_* và environment Compose |
| LiveKit | Self-hosted hoặc Cloud theo config | Service self-hosted kế thừa, profile tùy chọn |

Compose benchmark vẫn có nội suy biến host/.env đã ánh xạ, không phải hoàn toàn không đọc cấu hình local. Các biến Bulkhead cần override riêng. Tranh cổng LiveKit có thể xảy ra khi hai môi trường bật SFU local cùng host.

## Kết quả có trong project

| Chủ đề | Báo cáo nguồn |
|---|---|
| Redis Pub/Sub | [01_redis_pubsub](../benchmark/experiments/01_redis_pubsub/README.md) |
| N+1 danh sách phòng | [02_rooms_n_plus_1](../benchmark/experiments/02_rooms_n_plus_1/README.md) |
| Cache-Aside | [03_cache_aside](../benchmark/experiments/03_cache_aside/README.md) |
| N+1 lịch sử | [04_history_n_plus_1](../benchmark/experiments/04_history_n_plus_1/README.md) |
| SFU | [05_group_sfu](../benchmark/experiments/05_group_sfu/report_summary.md) |
| Rate Limiting | [06_rate_limit](../benchmark/experiments/06_rate_limit/README.md) |
| UoW | [07_unit_of_work](../benchmark/experiments/07_unit_of_work/results/report_summary.md) |
| Message Queue | [08_message_queue](../benchmark/experiments/08_message_queue/README.md) |
| Health | [09_health_monitoring](../benchmark/experiments/09_health_monitoring/README.md) |
| Bulkhead | [10_file_bulkhead](../benchmark/experiments/10_file_bulkhead/results/report_summary.md) |

Kết quả gắn với workload, worker, cấu hình và snapshot của phép đo đó. Không đưa số “chịu được X user” làm giới hạn chung của bản hiện tại, không trộn HTTP 202 với persist/delivery, không dùng HTTP throughput kết luận media SFU. Tài liệu này không sinh thêm kết quả hoặc so với baseline ngoài repository.

## Giới hạn kiến trúc còn lại

- Presence/subscription/thu hồi local chưa phải distributed state hoàn chỉnh.
- Broadcast socket chưa có bounded queue; một số DB call WS vẫn đồng bộ.
- Supabase adapter đọc toàn bộ file vào RAM; object cleanup chưa atomic với DB.
- UoW chưa bao trùm mọi lời mời/nickname và write khác.
- API worker đồng thời làm consumer/reconciler/monitor, có cạnh tranh tài nguyên khi scale.
- Internet media cần topology thực; URL web public không giải quyết mọi ICE.
- Startup SQL có ledger nhưng không tự sinh/rollback migration cho mọi thay đổi.

Các giới hạn là mô tả source, không phải thay đổi mới hoặc xác nhận đã gặp lỗi trong lượt đo mới. Lệnh chạy/benchmark ở [RUN_GUIDE](../RUN_GUIDE.md).
