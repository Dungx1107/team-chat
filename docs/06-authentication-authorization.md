# 6. Xác thực và phân quyền

Xác thực xác định danh tính; phân quyền kiểm tra người đó được làm gì trên phòng/tin/file/cuộc gọi. HTTP JWT nằm ở middleware, còn luật tài nguyên nằm trong service/entity và một số router.

Nguồn: [AuthService](../backend/app/services/auth_service.py), [auth router](../backend/app/api/routers/auth.py), [auth middleware](../backend/app/api/middlewares/auth_middleware.py), [RoomMember](../backend/app/domain/models/room_member.py).

## Tài khoản và credential

| Luồng | Xử lý |
|---|---|
| Register | Kiểm tra email/username trùng, bcrypt password, tạo user; response không cấp token |
| Login | Email/password, kiểm tra tài khoản active, cấp access + refresh |
| Google | Verify ID token theo Client ID, yêu cầu email verified; tạo hoặc tìm user theo email |
| Refresh | Hash token, kiểm tra và rotation qua UoW |

Password helper dùng bcrypt trực tiếp, cắt đầu vào ở 72 byte UTF-8. User chỉ Google có thể có `password_hash=None`; không đăng nhập password bằng giá trị null. Google không tự thêm user vào mọi phòng công khai. Client ID cần khớp frontend/backend; hướng dẫn tại [RUN_GUIDE](../RUN_GUIDE.md#6-google-login-tùy-chọn).

## Access và refresh token

| Nội dung | Access | Refresh |
|---|---|---|
| Dạng | JWT, thuật toán theo Settings, mặc định HS256 | `secrets.token_hex(32)` |
| Server lưu | Không lưu từng access token | SHA-256 hash trong `refresh_tokens` |
| Hạn cấp mặc định hiện tại | 60 phút trong helper JWT | 7 ngày |
| Sử dụng | Bearer HTTP, query token WebSocket | Body `/api/auth/refresh` |

JWT có `sub`, `exp`, `type=access`. `ACCESS_TOKEN_EXPIRE_MINUTES` có trong Settings nhưng helper hiện không lấy nó làm TTL mặc định. Logout frontend xóa session local; auth router chưa có endpoint logout thu hồi token riêng. Access token không có blacklist/revocation store trong luồng hiện tại.

## Rotation bằng Unit of Work

```mermaid
flowchart TB
    A[Hash refresh token] --> B[UoW: lấy token có row lock]
    B --> C{Token hợp lệ?}
    C -->|Không tồn tại hoặc hết hạn| E[Rollback phần chưa commit, trả lỗi]
    C -->|Đã revoked| R[Thu hồi token user, commit rồi trả lỗi reuse]
    C -->|Chưa revoked| N[Revoke cũ, tạo refresh mới]
    N --> K[Commit một transaction]
    K --> T[Trả cặp token mới]
```

[SqlAlchemyUnitOfWork](../backend/app/infra/db/unit_of_work.py) sở hữu session riêng; RefreshTokenRepository trong UoW flush thay vì commit từng ghi. Row lock giữ đến hết transaction để tránh hai rotation cùng dùng token cũ thành công. Nhánh phát hiện reuse commit việc thu hồi trước khi báo lỗi. Điều này không tự xử lý mọi refresh song song phía browser.

## Middleware và các ngoại lệ

AuthenticationMiddleware bỏ qua preflight OPTIONS và các public path auth/docs/health, GET avatar user/phòng. Các public auth route vẫn kiểm tra credential của chúng. `/api/calls/livekit/webhook` POST miễn access JWT nhưng handler tự verify LiveKit token/hash body.

Đường cần danh tính phải có Bearer token hợp lệ; middleware gắn `request.state.user_id`, dependency đọc lại. WebSocket tự decode token khi bắt tay; không đi qua HTTP auth middleware. Token sai đóng mã 4001; không có cơ chế tự revalidate expiry trên mọi frame sau khi socket đã mở.

## Ma trận quyền phòng

| Thao tác | OWNER | ADMIN | MEMBER |
|---|---|---|---|
| Gửi/đọc tin khi có membership | Có | Có | Có |
| Sửa/xóa tin của mình | Có | Có | Có |
| Sửa tin người khác | Không | Không | Không |
| Xóa tin người khác, pin/unpin | Có | Có | Không |
| Sửa phòng/avatar | Có | Có | Không |
| Thêm/mời thành viên | Có | Có | Không |
| Xóa MEMBER | Có | Có | Không |
| Xóa ADMIN khác | Có | Không | Không |
| Đổi ADMIN/MEMBER | Có | Không | Không |
| Xóa phòng | Có | Không | Không |
| Rời qua API leave | Không | Có | Có |
| Đặt nickname thành viên trong phòng | Có | Có | Có |

Quyền gắn với membership từng phòng. Không có endpoint chuyển OWNER; role schema chỉ ADMIN/MEMBER. Luật còn kiểm tra thứ bậc/mục tiêu, không chỉ một boolean can-manage.

## Membership, ban và thu hồi

`GET /api/rooms` là phòng đã tham gia. Phòng công khai được tìm/join, trừ ban; private không tự join. Gửi tin không còn tự tạo membership. Đọc lịch sử, file, subscribe và GROUP admission cần quyền tương ứng.

Quản trị viên xóa người khác ghi `room_bans`; tự rời không tạo ban. Thêm trực tiếp hoặc chấp nhận lời mời có thể gỡ ban. `revoke_room_access()` hiện chỉ dispatch unsubscribe ở ConnectionManager cục bộ, chưa phát lệnh revoke tới tất cả worker. Vì vậy không khẳng định việc xóa bảo đảm thu hồi tức thời mọi socket phân tán chỉ nhờ Pub/Sub. Các thao tác backend có kiểm tra DB vẫn là ranh giới quyền quan trọng.

GROUP kiểm tra admission trước/sau Room API và token chỉ cấp vào room cụ thể. Webhook/sync/reconciler đối soát quyền và participant thực tế; không dùng presence chat thay quyền media.

## Phạm vi bảo mật liên quan

CORS không thay xác thực; rate limit không thay quyền. GET avatar miễn JWT, attachment không miễn. OpenAPI chưa có Bearer scheme tương ứng middleware, nên Swagger không tự thêm header auth cho các route này. Xem [Security](13-security.md) và [API](07-rest-api.md).
