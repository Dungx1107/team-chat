# 3. Backend

FastAPI khởi chạy bằng `app.main:app`. Backend xử lý REST, WebSocket, nghiệp vụ và điều phối hạ tầng. SQLAlchemy vẫn là synchronous ORM; consumer/reconciler/monitor là task trong API worker, không phải container worker riêng.

## Module

| Thư mục/file | Vai trò |
|---|---|
| [main.py](../backend/app/main.py) | Schema startup, middleware/router, startup/shutdown |
| [config.py](../backend/app/config.py) | Pydantic Settings |
| [api/dependencies.py](../backend/app/api/dependencies.py) | Chọn adapter, service factory, health guard |
| [api/routers](../backend/app/api/routers/) | Auth, rooms, messages, users, calls, ws, health |
| [api/middlewares](../backend/app/api/middlewares/) | Auth, fail-fast, file Bulkhead, rate limit |
| [api/schemas](../backend/app/api/schemas/) | Pydantic contract |
| [services](../backend/app/services/) | Auth/Room/Message/User/Call/GroupMedia, consumer, monitor |
| [infra/db](../backend/app/infra/db/) | ORM/session, UoW, startup migration, health |
| [infra](../backend/app/infra/) | Cache, queue, media, realtime, storage, security |

## Lifecycle

### Khi import ứng dụng

Settings và engine/adapters được dựng qua các import. `main.py` tạo bảng thiếu, gọi startup migration đã khai báo, tạo `UPLOAD_DIR`, tạo FastAPI rồi đăng ký middleware/router. Kết nối DB/schema có thể lỗi trước khi process bắt đầu phục vụ HTTP.

Migration helper lưu lệnh đã áp dụng theo hash, dùng advisory lock PostgreSQL giữa worker và chạy mỗi lệnh trong transaction riêng. Không còn mô tả các ALTER được chạy lại toàn bộ không theo dõi ở mọi lần startup. Xem [database](05-database.md).

### Startup

1. Bind event loop chính vào ConnectionManager.
2. Startup Redis Pub/Sub khi bật.
3. Startup queue và tạo consumer task khi `ENABLE_MESSAGE_QUEUE=true`; đăng ký health task tương ứng.
4. Tạo GROUP reconciler khi đủ LiveKit config; đăng ký health task.
5. Start health monitor.

Đủ cấu hình LiveKit là có URL/key/secret, không phải bằng chứng kết nối media thành công. Startup Redis cũng có thể thất bại; không coi cache fallback là bảo đảm mọi phụ thuộc Redis khởi động được.

### Shutdown

Dừng monitor, cancel/chờ consumer và đóng queue khi bật; cancel/chờ reconciler; đóng Redis listener/PubSub. Stream attachment có cleanup riêng ở response. Việc dừng container không tự xóa dữ liệu Supabase.

## Vòng đời một request REST

```text
CORS → FailFast → Authentication → FileBulkhead → RateLimit
     → FastAPI schema/dependencies → Router → Service/Query → Adapter → Response
```

Thứ tự trên là các lớp middleware do ứng dụng thêm, không liệt kê toàn bộ lớp framework. Starlette bọc theo thứ tự ngược lúc đăng ký. Bulkhead nằm trước rate-limit buffering và multipart parsing, nhưng sau xác thực/fail-fast.

| Lớp | Vai trò |
|---|---|
| CORS | Preflight/origin và header |
| FailFast | Đọc snapshot monitor, từ chối sớm `/api/` khi DB critical DOWN |
| Authentication | JWT ứng dụng, danh tính request; có ngoại lệ auth/health/docs/avatar/webhook |
| FileBulkhead | Admission cho hai route attachment, không đọc upload body khi đầy |
| RateLimit | User counter text/upload qua Redis, timeout và fail-open theo code |
| Router | Parse schema, gọi use case, map lỗi HTTP |

API có thể trả 429 hoặc 503 từ middleware trước khi endpoint chạy. Không đồng nhất các loại lỗi này với exception trong service.

## Session và transaction

`get_db()` cấp/đóng session cho dependency thông thường. Không phải mọi request chỉ có đúng một session: UoW sở hữu session riêng; text direct helper và consumer tự tạo/đóng session; WebSocket và reconciler cũng có lifecycle session riêng.

| Trường hợp | Session/commit |
|---|---|
| Repository mặc định | Có thể commit sau write |
| Repository trong UoW | Flush, service commit transaction |
| Upload | Transaction đọc ngắn → Storage I/O → UoW ghi metadata |
| DIRECT WS action | Helper tự tạo/đóng session |
| Consumer | Helper persist batch với session riêng |

Trần pool chính và connection probe được tính mỗi worker. Tăng worker không tự tăng năng lực DB bên ngoài. Mặc định Dockerfile là 1 worker; benchmark và override có thể chọn số khác.

## Dependency wiring

`get_auth_service`, `get_room_service`, `get_message_service` inject UoW factory bắt buộc. User/Call service dùng adapter/repository theo constructor. GroupMediaService nhận CallService và LiveKitGateway. Event publisher thông thường được bọc bằng RoomCacheInvalidator khi cache bật; không phải mọi chỗ đều đi qua wrapper vì một số router phát trực tiếp ConnectionManager.

`NullEventPublisher` là mặc định cho publisher tùy chọn. Không suy rằng chỉ truyền repository là đủ dựng mọi service: Auth/Room/Message constructor hiện yêu cầu `unit_of_work_factory`.

## Thư viện

FastAPI/Starlette/Uvicorn phục vụ ASGI; Pydantic validate; SQLAlchemy/Psycopg persistence; Redis client cho async queue/PubSub và cache; LiveKit API + aiohttp cho media management; Supabase client cho Storage. Password helper dùng bcrypt trực tiếp, dù requirements còn có passlib. Các phiên bản khai báo nằm trong [requirements.txt](../backend/requirements.txt).

Cấu hình/lệnh chạy tập trung tại [RUN_GUIDE](../RUN_GUIDE.md). Danh mục endpoint: [REST API](07-rest-api.md).
