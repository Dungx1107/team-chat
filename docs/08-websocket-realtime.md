# 8. WebSocket và realtime

Một tab giữ WebSocket cho sự kiện và DIRECT signaling. Event bền vững xuất phát từ use case ghi DB/consumer; socket không phải nơi lưu lịch sử tin nhắn. Redis Pub/Sub đã được tích hợp để chuyển event giữa API worker.

## Thành phần

| Phần | Nguồn |
|---|---|
| Endpoint, auth token và action | [ws.py](../backend/app/api/routers/ws.py) |
| Socket registry, dispatch và Pub/Sub | [connection_manager.py](../backend/app/infra/realtime/connection_manager.py) |
| Event port | [event_publisher.py](../backend/app/domain/interfaces/event_publisher.py) |
| Wrapper invalidate cache | [cache_invalidation.py](../backend/app/queries/cache_invalidation.py) |
| Client | [ws.js](../frontend/js/ws.js), [app.js](../frontend/js/app.js) |

## Kết nối và heartbeat

URL qua Nginx: `wss://<host>/ws?token=<access_token>`. Server decode access token trước accept. Client nhận envelope `connected`; subscribe cần membership.

| Nội dung | Hành vi |
|---|---|
| Heartbeat client | Ping mỗi 30 giây |
| Idle server | Mặc định 90 giây không nhận frame thì đóng |
| 4001 | Token không hợp lệ; có thể bị browser biểu diễn thành lỗi handshake |
| 4002 | Idle timeout, client thử reconnect |
| Reconnect | Backoff từ 1 giây, nhân 1,6 tới tối đa 15 giây; tự subscribe lại phòng |

Token được kiểm tra lúc mở socket, không tự refresh JWT trên mỗi frame. Query token có thể xuất hiện trong log URL; quản lý log phù hợp.

## Hành động client gửi lên

```json
{"action":"subscribe","room_id":1}
```

```json
{"action":"typing.start","room_id":1}
```

```json
{"action":"call.signal","call_id":12,"to_user_id":2,"signal":{"type":"offer","sdp":"<SDP>"}}
```

| Action | Xử lý |
|---|---|
| `subscribe` | Kiểm tra membership rồi thêm vào room subscription |
| `unsubscribe` | Bỏ subscription/typing |
| `typing.start`, `typing.stop` | Kiểm tra phòng và broadcast, loại người gửi |
| `ping` | Trả `pong` |
| `call.signal` | CallService kiểm tra quyền, relay DIRECT signal |

GROUP media/signaling SDK không đi qua action `call.signal`.

## Sự kiện

Server gửi envelope, ví dụ rút gọn:

```json
{"event":"message.created","data":{"message":{"id":123,"room_id":1}}}
```

| Nhóm | Event tiêu biểu |
|---|---|
| Connection | `connected`, `subscribed`, `pong`, `error` |
| Message | `message.created`, `message.updated`, `message.deleted`, `message.reaction`, `message.pinned`, `message.failed` |
| Room | `room.created`, `room.invite`, `room.summary_updated`, `room.updated`, `room.deleted`, `room.avatar_updated`, `room.nickname_updated`, `room.member_joined`, `room.member_left`, `room.role_changed` |
| User/typing | `user.updated`, `user.online`, `user.offline`, `typing.start`, `typing.stop` |
| Call | `call.incoming`, `call.accepted`, `call.ended`, `call.signal`, `call.error`, `call.room_started`, `call.room_updated`, `call.room_ended`, participant events |

Payload khác nhau theo event; danh sách trên không có nghĩa mọi frontend handler đã xử lý đầy đủ mọi event.

## Redis Pub/Sub

`broadcast_room_async()` gửi cục bộ rồi publish Redis. Worker khác nhận payload gồm `origin_id`, target, event và routing field, bỏ self-echo, gửi xuống socket cục bộ. `publish_to_user` và `publish_to_user_rooms` cũng có routing riêng.

```mermaid
flowchart LR
    S[Service/consumer] --> A[ConnectionManager worker A]
    A --> C1[Socket cục bộ A]
    A --> R[Redis Pub/Sub]
    R --> B[ConnectionManager worker B]
    B --> C2[Socket cục bộ B]
```

`ConnectionManager._dispatch()` bắc cầu từ code sync sang loop chính bằng `run_coroutine_threadsafe`; publisher không chờ ACK từ mọi browser. Pub/Sub không cung cấp replay/persist event và không bảo đảm exactly-once delivery. Message history vẫn ở PostgreSQL.

## Client chỉ theo dõi một phòng tại một thời điểm

Client lưu một `subscribedRoom` để đăng ký lại; khi chọn phòng mới, UI bỏ đăng ký phòng cũ. Vì vậy event phòng chưa subscribe và unread count không thể mặc định coi là đầy đủ. `RoomResponse.unread_count` mặc định 0; không có read receipt/unread persistence đầy đủ.

## Presence, thu hồi và giới hạn

Socket/online/subscription/typing vẫn lưu trong RAM worker. `users/online`, member `is_online` và `/health.online_users` phản ánh local registry, không phải distributed presence. Typing stale được dọn khi cập nhật; frontend cũng có timer riêng, không có scheduler typing toàn hệ thống.

`revoke_room_access()` hiện chỉ unsubscribe cục bộ. Khi xóa user đang nối worker khác, Pub/Sub event không tự biến thành lệnh thu hồi toàn bộ registry ở worker đó. Không hứa mọi event đang bay bị chặn tức thời.

Đường broadcast vẫn chờ `send_text()` trong vòng lặp. Chưa có bounded queue/sender riêng mỗi socket; WebSocket backpressure đã từng thử không phải cơ chế đang có trong mã hiện tại. WS router còn một số thao tác DB sync trong coroutine. Đây là giới hạn cần phân biệt với Pub/Sub đã triển khai.
