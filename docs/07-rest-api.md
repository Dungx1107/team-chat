# 7. REST API

API nghiệp vụ dùng tiền tố `/api`; health ở `/health`, WebSocket ở `/ws`. JSON là định dạng mặc định; upload dùng multipart và download trả dữ liệu file/stream.

Request có bảo vệ cần header:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

Với multipart, để HTTP client tự đặt Content-Type và boundary. Ký hiệu JWT nghĩa là cần access token; service vẫn kiểm tra quyền tài nguyên. Public chỉ nghĩa là miễn access JWT, không bỏ kiểm tra credential của endpoint.

## Auth

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| POST | `/api/auth/register` | Public | Đăng ký tài khoản |
| POST | `/api/auth/login` | Public | Đăng nhập email/mật khẩu |
| POST | `/api/auth/google` | Public | Xác minh Google ID token và đăng nhập |
| POST | `/api/auth/refresh` | Public | Rotation refresh token |

## Rooms và members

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

## Messages, attachment và reaction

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

## Users

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| GET | `/api/users/me` | JWT | Hồ sơ hiện tại |
| PATCH | `/api/users/me` | JWT | Sửa hồ sơ |
| POST | `/api/users/me/avatar` | JWT | Upload avatar cá nhân |
| GET | `/api/users/search` | JWT | Tìm user qua q |
| GET | `/api/users/online` | JWT | Online trong worker xử lý request |
| GET | `/api/users/{user_id}` | JWT | Hồ sơ của user |
| GET | `/api/users/{user_id}/avatar` | Public | Trả avatar cá nhân |

## Calls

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

## Health

| Method | Endpoint | Xác thực | Chức năng |
|---|---|---|---|
| GET | `/health` | Public | Phiên bản, online worker, cache stats |
| GET | `/health/live` | Public | Liveness của process/monitor |
| GET | `/health/ready` | Public | Trạng thái phụ thuộc và readiness |

## Response và lỗi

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

## Nguồn contract và lưu ý

Có 55 HTTP route nghiệp vụ (gồm webhook ẩn khỏi OpenAPI), cộng 3 health route; ngoài ra có WebSocket và tài liệu tự sinh của FastAPI. Số đếm này lấy từ khai báo router hiện tại, không tính các URL tài liệu tự sinh.

- Request/response chi tiết: [schemas](../backend/app/api/schemas/), [routers](../backend/app/api/routers/), OpenAPI runtime tại `/api/openapi.json`.
- Auth dùng middleware, không đồng nghĩa có sẵn Bearer security scheme trong Swagger.
- HTTP 202 của queue chưa xác nhận lưu DB.
- Attachment dùng multipart `file`/`caption`; avatar dùng multipart `file`.
- Lịch sử message có `limit`/`offset`; danh sách phòng chính chỉ gồm membership hiện tại.
- Thời gian trong mã chủ yếu dùng UTC; có trường naive datetime và trường timezone-aware như expiry SFU. Không khẳng định mọi timestamp đều có cùng hậu tố timezone.
- Lỗi middleware có thể kèm `code`, `unavailable`, `Retry-After`; response lỗi không chỉ luôn có duy nhất trường `detail`.

Cấu hình chạy xem [RUN_GUIDE](../RUN_GUIDE.md); protocol realtime xem [08](08-websocket-realtime.md).
