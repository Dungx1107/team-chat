# 13. Security

Phần này phân biệt cơ chế đã có với giới hạn trong mã. Không phải báo cáo penetration test hoặc cam kết an toàn production.

## Cơ chế đã cài đặt

| Phạm vi | Cơ chế | Nguồn |
|---|---|---|
| Password | Bcrypt trực tiếp, salt, giới hạn đầu vào 72 byte trong helper | [password.py](../backend/app/infra/security/password.py) |
| HTTP JWT | Chữ ký/expiry/type, danh tính middleware | [jwt.py](../backend/app/infra/security/jwt.py), [auth middleware](../backend/app/api/middlewares/auth_middleware.py) |
| Refresh | Hash DB, rotation/reuse revocation trong UoW có row lock | [AuthService](../backend/app/services/auth_service.py) |
| Quyền | Membership/role theo use case, ban join, quyền file/call | [RoomService](../backend/app/services/room_service.py), [MessageService](../backend/app/services/message_service.py) |
| WebSocket | Token khi handshake, kiểm tra membership/action | [ws.py](../backend/app/api/routers/ws.py) |
| SFU | Admission trước/sau I/O, token theo room/identity, no-store session response | [GroupMediaService](../backend/app/services/group_media_service.py), [gateway](../backend/app/infra/media/livekit_gateway.py) |
| Webhook | Token/hash raw body LiveKit, giới hạn body riêng | [calls router](../backend/app/api/routers/calls.py) |
| Hạn chế tải | Nginx auth rate limit, Redis user limits, file admission Bulkhead | [Nginx](../deploy/nginx/nginx.conf), [middleware](../backend/app/api/middlewares/) |
| Frontend | Escape helper, attachment fetch có Bearer/Blob URL | [ui.js](../frontend/js/ui.js), [api.js](../frontend/js/api.js) |
| Transport/runtime | HTTPS Nginx, backend appuser non-root | [deployment](12-deployment.md) |

Pydantic validate hình dạng request; domain/service kiểm tra luật nghiệp vụ. Rate limit và Bulkhead bảo vệ các phạm vi khác nhau, không thay xác thực hoặc quyền.

## Public route và dữ liệu

Auth/health/docs được miễn access JWT theo middleware. GET avatar user/phòng công khai; attachment GET cần JWT và quyền phòng. Webhook miễn JWT ứng dụng nhưng không miễn xác minh LiveKit. CORS mặc định `*`, không thay phân quyền; policy cần phù hợp origin của deployment.

Service-role Storage key và LiveKit API secret chỉ ở backend/server. Participant token là credential client có phạm vi room; không dùng API secret thay participant token. TURN credential của DIRECT phải được đưa cho browser để ICE hoạt động, khác vai trò secret backend.

## Giới hạn được thấy từ mã

- Access token mặc định 60 phút trong helper, Settings TTL chưa điều khiển mặc định này; không có access-token blacklist/logout server riêng.
- WebSocket dùng query token và decode lúc mở, không kiểm lại expiry trên từng frame. Log URL cần được quản lý để không vô tình lộ token.
- Token localStorage đọc được bởi JS; escape helper không chứng minh mọi đường render/URL đều miễn XSS.
- Presence/subscription process-local; revoke subscription hiện chưa phát lệnh revoke toàn bộ worker. Redis Pub/Sub không làm quyền phân tán trở nên nhất quán tức thời.
- Cột/file metadata hoặc UUID không thay kiểm tra nội dung. Không có virus scanner/content sniffing độc lập trong luồng đọc được.
- Supabase adapter đọc cả file vào RAM; Nginx không bảo vệ request đi thẳng cổng backend. Avatar không nằm trong file Bulkhead.
- Cleanup object và transaction DB không atomic; có thể còn orphan khi cleanup thất bại hoặc xóa phòng/tin.
- Self-signed certificate dành thử nghiệm, không tương đương chứng chỉ tin cậy trên mọi thiết bị.
- Fail-open rate limiter khi Redis lỗi không có nghĩa mọi bảo vệ/queue/realtime vẫn hoạt động đầy đủ.

Những giới hạn này không được tự ghi thành lỗi đã khai thác/tái hiện. Tài liệu không sửa chính sách hoặc mã nguồn. Hướng dẫn giữ secret và cấu hình vận hành tại [RUN_GUIDE](../RUN_GUIDE.md), quyền chi tiết tại [06](06-authentication-authorization.md).
