# 2. Kiến trúc

Backend là monolith phân tầng, áp dụng Service Layer, Repository, Data Mapper và dependency injection qua interface. Có các ranh giới ports/adapters nhưng chưa phải Clean Architecture tuyệt đối.

## Phân tầng và hướng phụ thuộc

```mermaid
flowchart LR
    A[Router / factory] --> S[Service]
    S --> D[Domain model]
    S --> P[Domain interface]
    I[Repository / UoW / adapter] -. implements .-> P
    I --> T[SQLAlchemy / Redis / Storage / WebSocket / LiveKit]
```

| Phần | Vai trò | Nguồn |
|---|---|---|
| API | Request/response, middleware, status code, DI | [api](../backend/app/api/) |
| Service | Use case, quyền, orchestration | [services](../backend/app/services/) |
| Domain | Luật entity và contract | [domain](../backend/app/domain/) |
| Repository | Query/write, ánh xạ domain ↔ ORM | [repositories](../backend/app/repositories/) |
| Query | Đường đọc phòng và Cache-Aside | [queries](../backend/app/queries/) |
| Infrastructure | DB/session, cache, queue, media, storage, security, realtime | [infra](../backend/app/infra/) |

Factory [dependencies.py](../backend/app/api/dependencies.py) chọn storage/cache và dựng service. Trong runtime, service gọi implementation đã inject qua interface. Không có một process độc lập cho mỗi class Service.

## Một dữ liệu, ba hình dạng

- Domain model chứa hành vi, ví dụ `RoomMember.can_manage_members()` và state machine Call.
- ORM chứa cột, khóa và relationship; `MessageModel` không phải DTO HTTP.
- Pydantic schema định nghĩa request/response; router/repository/service thực hiện các bước ánh xạ tương ứng.

Một Message domain có thể chứa dữ liệu sender, attachment và reactions đã ghép để hiển thị. Room query trả DTO/dict cho danh sách phòng, không buộc dựng toàn bộ entity nghiệp vụ để đọc.

## Đường đọc và đường ghi

Đường ghi thường là router → service → repository/domain. Đọc danh sách phòng dùng `IRoomQueries` → `RoomQueries` hoặc `CachedRoomQueries`, theo CQRS mức nhẹ; chưa tách database đọc/ghi riêng.

Cache-Aside tách membership `user:{id}:rooms`, summary `room:{id}:summary` và key tồn tại phòng. Invalidator xóa key liên quan rồi chuyển tiếp event. Compose ứng dụng chọn Redis cache; memory cache chỉ phù hợp phạm vi một process. Redis cache có Circuit Breaker cục bộ để bỏ qua cache sau lỗi và fallback DB.

## Unit of Work

[IUnitOfWork](../backend/app/domain/interfaces/unit_of_work.py) và [SqlAlchemyUnitOfWork](../backend/app/infra/db/unit_of_work.py) quản lý transaction riêng cho:

| Use case | Cùng commit |
|---|---|
| Tạo phòng | Room + membership OWNER |
| Refresh token | Thu hồi token cũ + tạo token mới; nhánh reuse commit thu hồi trước khi trả lỗi |
| Gửi file | Attachment metadata + FILE message |

Repository trong UoW nhận `commit_on_write=False`, dùng `flush`; service gọi `uow.commit()`. Khi thoát, UoW rollback phần còn lại và đóng session. Repository ngoài UoW vẫn có thể commit riêng theo mặc định; không mô tả toàn bộ project đã chuyển sang UoW.

Upload Storage nằm ngoài transaction ghi DB, có kiểm tra lại quyền và cleanup object khi metadata thất bại. Đây là cleanup bù best-effort, không phải distributed transaction.

## Tách media và điều phối

DIRECT vẫn P2P/TURN; GROUP chuyển media sang LiveKit. CallService giữ quyền và state machine; GroupMediaService điều phối LiveKitGateway; frontend dùng GroupSfuTransport. Reconciler xác nhận snapshot media và cleanup, không lấy chat online làm nguồn xác nhận media.

## Cô lập tải và quan sát

Admission Bulkhead đặt trước rate-limit/body parsing cho attachment. Upload/download dùng chung 16 slot mỗi worker, đầy trả 503; không có executor riêng. Health monitor probe nền; DB DOWN gây fail-fast, Storage/LiveKit DOWN chặn các chức năng liên quan. Redis Pub/Sub chuyển event giữa worker, queue điều tiết text khi bật.

## Cầu nối đồng bộ và bất đồng bộ

SQLAlchemy và các service ghi DB chủ yếu đồng bộ. Router text chuyển việc sang `asyncio.to_thread`; FastAPI chạy endpoint `def` qua threadpool. GroupMediaService đưa thao tác DB đồng bộ sang thread, Room API dùng async SDK. `ConnectionManager._dispatch()` dùng `run_coroutine_threadsafe` tới loop đã bind khi startup; phát event không đồng nghĩa chờ giao thành công tới mọi client.

Một số thao tác DB trong WebSocket vẫn được gọi đồng bộ ngay trong coroutine. Không mô tả toàn bộ I/O backend là non-blocking hoặc đã dùng async database.

## Ranh giới thực tế và nợ kiến trúc

| Vị trí | Hiện trạng |
|---|---|
| Lời mời, nickname/media phòng | Router còn điều phối repository, có chỗ gọi ConnectionManager trực tiếp |
| AuthService | Import security/config/Google implementation |
| InviteRepository | Trả ORM model, chưa có entity/interface riêng tương đương các repository khác |
| WebSocket | Session/quyền phòng và signaling vẫn có logic trong router |
| Schema | Startup migration nội bộ có ledger/advisory lock; chưa phải Alembic |
| Realtime | Socket/subscription/presence trong process; không có backpressure từng socket |
| Tác vụ nền | Consumer, health và reconciler nằm trong mỗi API worker |

Các mục này mô tả hiện trạng, không phải thay đổi đã triển khai. Chi tiết: [backend](03-backend.md), [file](11-file-storage.md), [cuộc gọi](10-call-features.md), [pha 2](17-kien-truc-pha-2.md).
