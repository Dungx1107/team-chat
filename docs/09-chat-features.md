# 9. Tính năng chat

Tài liệu mô tả hành vi hiện tại của phòng/tin nhắn và phân biệt phần API với UI. Nguồn chính: [RoomService](../backend/app/services/room_service.py), [MessageService](../backend/app/services/message_service.py), [rooms router](../backend/app/api/routers/rooms.py), [messages router](../backend/app/api/routers/messages.py), [frontend](../frontend/js/).

## Phòng và danh sách

| Nội dung | Hành vi |
|---|---|
| Sidebar | Các phòng đã tham gia qua GET rooms; có query/cache riêng |
| Phòng công khai | Có thể tìm theo tên và join, trừ user bị ban |
| Phòng riêng tư | Không tự join; thêm trực tiếp hoặc chấp nhận invite |
| Tạo phòng | User đăng nhập, tên 1–150, description tối đa 300; OWNER tạo cùng room qua UoW |
| Đổi thông tin/avatar | OWNER/ADMIN; màu schema dạng `#rrggbb` |
| Xóa phòng | OWNER, dữ liệu DB theo cascade; không tự dọn mọi object Storage |

Frontend tìm phòng/người qua API sau debounce; danh sách đã tham gia còn được lọc tại chỗ. Tìm phòng dùng ILIKE và escape wildcard theo repository. Quyền xem thông tin công khai khác quyền đọc message/attachment; không coi tìm thấy phòng là đã có membership.

## Thành viên, ban và invite

| Cách vào | Người khởi xướng | Điều kiện |
|---|---|---|
| Join | Chính user | Công khai, chưa bị ban |
| Thêm trực tiếp | OWNER/ADMIN | Không cần bước user chấp nhận; có thể gỡ ban |
| Invite | OWNER/ADMIN, sau đó người nhận phản hồi | PENDING rồi ACCEPTED/REJECTED; accept có thể gỡ ban |

OWNER không leave và không bị xóa/đổi role bởi endpoint quản lý hiện tại. ADMIN không xóa ADMIN khác; đổi role chỉ OWNER và chỉ ADMIN/MEMBER. Tự rời không tạo ban; quản trị viên xóa người khác ghi room_bans. Luồng rời/xóa còn yêu cầu loại participant GROUP qua GroupMediaService khi liên quan.

Nickname là theo membership từng phòng, tối đa 100 ký tự. Thành viên có thể đổi nickname của thành viên khác trong phòng, không chỉ OWNER/ADMIN; router tạo tin SYSTEM thông báo. Chưa có UoW bao trùm mọi thao tác nickname/invite.

Lời mời được lưu DB và nạp lại khi mở app, event `room.invite` giúp cập nhật tức thời. Ràng buộc lịch sử trạng thái invite có giới hạn nêu ở [database](05-database.md); không khẳng định mọi lần mời lại đã được kiểm thử thành công.

## Tin nhắn và queue

| Loại | Ý nghĩa |
|---|---|
| TEXT | Nội dung không trắng; API schema tối đa 4.000 ký tự |
| FILE | Có attachment, caption tùy chọn |
| SYSTEM | Nội dung do luồng nghiệp vụ tạo, ví dụ vào phòng/nickname |

Gửi tin luôn cần membership, không tự join khi gửi vào phòng công khai. Reply backend kiểm tra tin gốc cùng phòng. Backend có reply ID nhưng UI composer chưa có luồng reply đầy đủ; forwarding chưa được triển khai chỉ vì có cột.

Khi queue tắt, router đưa direct write sang thread, tạo session riêng, trả 201 sau tạo tin. Khi bật, API validate rồi enqueue, trả 202; consumer batch persist, phát event, retry/backoff và recovery khi lỗi theo queue implementation. `client_job_id` hỗ trợ chống ghi trùng DB. Không có cam kết exactly-once cho toàn bộ persist + event delivery.

Nguồn queue: [message_queue.py](../backend/app/infra/queue/message_queue.py), [message_consumer.py](../backend/app/services/message_consumer.py). `message.failed` có thể được phát cho người gửi, nhưng UI hiện chưa có handler đầy đủ cho job thất bại.

## Lịch sử và thao tác trên tin

| Thao tác | Quy tắc |
|---|---|
| Lịch sử | Default limit 50, offset; lấy mới nhất trước rồi trả cũ → mới |
| Sửa | Chỉ người gửi, đặt edited_at; cần quyền phòng |
| Xóa | Người gửi hoặc OWNER/ADMIN; soft-delete, không xóa vật lý row/object |
| Pin/unpin | OWNER/ADMIN; cùng event `message.pinned`, có flag pinned |
| Reaction | 👍 ❤️ 😂 😮 😢 🎉; bấm cùng emoji lần nữa là gỡ |

UI hiện chưa có luồng cuộn tải lịch sử cũ đầy đủ. Reply/forward/read receipt không được coi đã hoàn thiện chỉ vì API/ORM có trường hỗ trợ. MessageRepository eager-load dữ liệu hiển thị ở các đường đọc; không nói mọi truy vấn project đều không còn N+1.

## Attachment và media phòng

Upload FILE đi qua Bulkhead, Storage và UoW metadata. Download cần quyền phòng chứa tin; frontend fetch có Bearer rồi tạo Blob URL. Avatar GET công khai, khác attachment. Danh sách media phòng đi qua quyền xem phòng tại route, không mặc định đồng nhất mọi quyền với download attachment.

Attachment tối đa 25 MiB, avatar 5 MiB; Nginx request 30m. Giới hạn entity có thể được kiểm tra sau khi object đã lưu; xem [file storage](11-file-storage.md) để hiểu RAM, cleanup và admission.

## Typing, online và unread

- Typing action kiểm tra membership, gửi cho người khác trong phòng. Registry backend dọn stale khi cập nhật và frontend có timer hiển thị riêng.
- Online nghĩa là có socket trong registry worker. API online/is_online hiện không phải distributed presence hoàn chỉnh.
- Frontend chỉ chủ động subscribe phòng hiện tại, nên event/unread của mọi phòng chưa chắc đầy đủ. `RoomResponse.unread_count` mặc định 0; không có read receipt persistence hoàn chỉnh.
- Rời/xóa gọi revoke subscription cục bộ; không hứa đã thu hồi đồng thời mọi socket ở worker khác.

## Hồ sơ

User sửa tên, bio tối đa 500, status tối đa 100 và avatar; email/username không có endpoint sửa trong luồng profile hiện tại. Google có thể cấp picture URL ban đầu; đó không đồng nghĩa file đã được import vào Storage bucket. Helpers/frontend và avatar route cần được hiểu theo từng nguồn ảnh.

Xem [quyền](06-authentication-authorization.md), [API](07-rest-api.md), [WebSocket](08-websocket-realtime.md).
