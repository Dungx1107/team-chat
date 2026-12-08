# 4. Frontend

Frontend là HTML/CSS/JavaScript thuần, Nginx phục vụ trực tiếp thư mục `frontend/`. Không có npm build hoặc framework component/state. Cài đặt/chạy xem [RUN_GUIDE](../RUN_GUIDE.md).

## Module và thứ tự nạp

Nguồn: [index.html](../frontend/index.html).

```text
api.js → ui.js → ws.js → profile.js → rooms.js → messages.js
       → LiveKit SDK CDN → group-sfu.js → call.js → app.js
```

Tailwind và Google Identity cũng được nạp từ CDN. Các script chia sẻ biến/hàm global nên thứ tự là một phần của contract. `GroupSfuTransport` cần SDK trước khi được dựng; `app.js` dùng các module đã nạp.

| File | Trách nhiệm |
|---|---|
| [api.js](../frontend/js/api.js) | REST, token/session, refresh và download có xác thực |
| [ui.js](../frontend/js/ui.js) | Escape HTML, avatar, thời gian, toast/modal/theme |
| [ws.js](../frontend/js/ws.js) | Kết nối, heartbeat, reconnect, subscribe, event dispatch |
| [profile.js](../frontend/js/profile.js) | Hồ sơ/avatar |
| [rooms.js](../frontend/js/rooms.js) | Danh sách/tìm/join phòng, thành viên, lời mời và cấu hình phòng |
| [messages.js](../frontend/js/messages.js) | Render/gửi/edit/delete/pin/reaction, attachment và typing |
| [group-sfu.js](../frontend/js/group-sfu.js) | Transport media GROUP bằng LiveKit |
| [call.js](../frontend/js/call.js) | UI/lifecycle, DIRECT PeerConnection và tích hợp GROUP transport |
| [app.js](../frontend/js/app.js) | Khởi động, login, handlers phòng/message/profile và service status |

Không ghi số dòng ước lượng như đặc điểm cố định vì file tiếp tục thay đổi.

## State

| State | Vai trò |
|---|---|
| `currentRoom`, `roomsCache`, `membersCache` | Phòng hiện tại và dữ liệu sidebar/thành viên |
| `messagesCache`, `pinnedMessagesCache`, `pendingFile` | Lịch sử đang hiển thị và file chuẩn bị gửi |
| `roomInvites` | Lời mời đang chờ ở frontend |
| `realtime.subscribedRoom` | Phòng được tự subscribe lại khi reconnect |
| `callUI.peers` | PeerConnection của DIRECT |
| `callUI.sfu`, các generation/state flag | Transport GROUP, tránh callback cũ tác động cuộc gọi mới |
| `localStorage` | Access/refresh token, current user và theme theo helper tương ứng |

## REST và phiên đăng nhập

Ngoài cổng 3000, frontend dùng same origin `/api` và `/ws`. Khi chạy cổng 3000, helper dùng HTTP backend port 8000. Nhánh legacy này không tự giải quyết secure context khi truy cập qua IP.

`api.request()` thêm Bearer token, tự đặt JSON Content-Type nếu không phải FormData. Gặp 401, helper thử refresh rồi gọi lại request một lần; không refresh được thì phát `session-expired`. Mỗi request có nhánh refresh riêng; chưa có cơ chế hợp nhất mọi refresh đồng thời thành một promise chung.

503 có code Bulkhead không bị coi là dependency outage để refresh service status như các 503 khác. UI lỗi thường hiển thị `detail`; không có hàng đợi retry upload vô hạn hoặc tự nhận rằng Retry-After nghĩa là request đã được nhận.

## Realtime và chat UI

`realtime.on(event, handler)` đăng ký handler; `ws.js` parse envelope và dispatch. Heartbeat 30 giây, server idle timeout mặc định 90 giây. Reconnect có backoff, tự subscribe phòng hiện tại; không replay event từ Redis.

Chọn phòng hủy theo dõi phòng cũ, theo dõi phòng mới và nạp các dữ liệu hiển thị. Gửi text chờ API thành công rồi thường dựa vào `message.created` để render; nếu socket không kết nối thì nạp lại lịch sử. Client bỏ tin trùng theo ID. HTTP 202 queue chưa có nội dung tin hoàn chỉnh.

Hiện trạng giao diện cần phân biệt với backend:

- Backend nhận reply ID; composer chưa có luồng reply hoàn chỉnh.
- API lịch sử có limit/offset; UI chưa có phân trang cuộn lên đầy đủ.
- `forwarded_from_id` chưa thành tính năng forwarding.
- Backend có thể phát `message.failed` từ consumer; `app.js` hiện chưa có handler tương ứng để hiển thị đầy đủ trạng thái job lỗi.
- Online backend là process-local; đừng dùng chấm online để xác nhận media SFU.

## Media

DIRECT dùng PeerConnection trong `call.js`, `ICE_SERVERS` và tùy chọn `?relay=1`. GROUP dùng SDK Room qua `GroupSfuTransport`; `adaptiveStream`, `dynacast`, simulcast video và attach/detach track. Tham số relay của DIRECT không tự ép GROUP dùng TURN.

Autoplay audio có thể bị browser chặn; transport có callback báo audio blocked. Chỉ kết nối signaling hoặc render tile không đủ chứng minh đang phát/nhận media.

## Hiển thị và bảo mật

`escapeHtml()` được dùng ở các đường render dữ liệu, nhưng không thay thế việc rà soát từng chỗ ghép HTML/URL. Attachment được fetch có token rồi dùng Blob URL; avatar GET công khai. Token trong localStorage đọc được bởi JavaScript, nên lỗi XSS có thể ảnh hưởng phiên. Không đưa service-role/API secret vào frontend.

Xem [WebSocket](08-websocket-realtime.md), [chat](09-chat-features.md), [cuộc gọi](10-call-features.md).
