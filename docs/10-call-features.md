# 10. Cuộc gọi DIRECT và GROUP

DIRECT 1–1 giữ WebRTC P2P; GROUP dùng LiveKit SFU. Backend giữ quyền, admission và vòng đời; không forward audio/video. LiveKit self-hosted hoặc Cloud được chọn bằng cấu hình, không đổi luồng frontend/backend nghiệp vụ.

## Thành phần và kênh

| Phần | Nguồn / trách nhiệm |
|---|---|
| Call API | [calls.py](../backend/app/api/routers/calls.py) |
| Nghiệp vụ | [call_service.py](../backend/app/services/call_service.py), [Call entity](../backend/app/domain/models/call.py) |
| Persistence | [call_repo.py](../backend/app/repositories/call_repo.py) |
| GROUP orchestration | [group_media_service.py](../backend/app/services/group_media_service.py) |
| LiveKit adapter | [livekit_gateway.py](../backend/app/infra/media/livekit_gateway.py) |
| Đối soát | [reconciler.py](../backend/app/infra/media/reconciler.py) |
| Frontend | [call.js](../frontend/js/call.js), [group-sfu.js](../frontend/js/group-sfu.js) |

```mermaid
flowchart LR
    A[Browser A] <-->|REST lifecycle và WS event| B[Backend]
    C[Browser B] <-->|REST lifecycle và WS event| B
    A <-->|DIRECT: P2P hoặc TURN| C
    B <-->|GROUP Room API| L[LiveKit SFU]
    A <-->|GROUP SDK / media| L
    C <-->|GROUP SDK / media| L
```

SFU không trộn video thành một composite như MCU; nó chuyển tiếp track. Simulcast có thể publish nhiều lớp chất lượng, nên không mô tả tuyệt đối một publisher chỉ gửi một layer/packet stream. Điểm thay đổi là client không phải nhân bản media tới N−1 peer như mesh nhóm.

## Hai chế độ

| Thuộc tính | DIRECT | GROUP |
|---|---|---|
| Bắt đầu | Gọi một người trong phòng | Tạo/tham gia cuộc nhóm trong phòng |
| Call ban đầu | RINGING | ACTIVE |
| Đổ chuông | 30 giây theo config/frontend | Không có bước nhận chuông như DIRECT |
| Media | PeerConnection + ICE_SERVERS | LiveKit SDK |
| Giới hạn nhóm | Không áp dụng | 0 bỏ trần ứng dụng; số dương đặt trần |
| Media confirmation | Kết nối peer browser | Snapshot participant LiveKit ACTIVE |

CallService kiểm tra quyền và người đang bận. Không dùng online chat làm bằng chứng JOINED media. `GET /api/calls/config` cung cấp ICE, ring timeout, max participant, group transport/availability theo cấu hình/guard.

## Máy trạng thái call

```mermaid
stateDiagram-v2
    [*] --> RINGING: DIRECT
    [*] --> ACTIVE: GROUP
    RINGING --> ACTIVE: accept
    RINGING --> REJECTED: decline
    RINGING --> CANCELED: cancel
    RINGING --> MISSED: missed
    ACTIVE --> ENDED: kết thúc theo luật call
```

DIRECT timeout 30 giây do frontend dùng config và gọi end/missed; chưa có scheduler DIRECT độc lập. GROUP có deadline participant và reconciler riêng.

## Participant GROUP và admission

| Trạng thái | Ý nghĩa |
|---|---|
| CONNECTING | Đã được giữ admission, đang chờ media |
| JOINED | Backend đã xác nhận media session theo snapshot |
| RECONNECTING | Mất media, còn trong thời gian reconnect |
| LEFT | Đã rời hoặc hết điều kiện/deadline |
| INVITED / DECLINED | Trạng thái domain phục vụ các luồng cuộc gọi, đặc biệt DIRECT |

`is_active()` bao gồm các trạng thái giữ chỗ theo domain; `active_participant_ids()` chỉ trả JOINED. `connection_deadline` quản lý admission/reconnect; `session_id` lưu SID media. Có thể tái sử dụng participant record khi user vào lại theo luật call. GROUP answered_at có thể được xác lập khi xác nhận media, không luôn bằng created_at.

## Luồng DIRECT

1. POST calls → kiểm tra phòng/hai bên → lưu RINGING → event incoming.
2. Người nhận accept → ACTIVE → event accepted.
3. Offer/answer/ICE qua WebSocket action `call.signal`, service xác minh sender/receiver/call.
4. Browser trao đổi media trực tiếp hoặc qua TURN.
5. End/decline/missed cập nhật DB và phát event.

`?relay=1` đặt relay policy trên PeerConnection DIRECT. Nó không tự cấu hình/ép TURN của LiveKit GROUP.

## Luồng GROUP và token

1. Tạo/join GROUP, ghi admission.
2. POST sfu-session → kiểm tra quyền trước I/O.
3. Gateway đảm bảo room, kiểm tra lại admission sau I/O.
4. Cấp token gắn identity `user-{id}` và room `LIVEKIT_ROOM_PREFIX + call_id`.
5. Browser kết nối server URL public, publish/subscribe track.
6. Sync/reconciler cập nhật participant và cleanup.

Token mặc định 120 giây, cho room cụ thể, publish/subscribe media và không cấp publish data theo grant hiện tại. SFU session response có `Cache-Control: no-store`. Token TTL là hạn admission/token, không phải mọi cuộc gọi tự kết thúc sau 120 giây.

Frontend bật adaptiveStream/dynacast và simulcast video; track attach/detach theo phần tử DOM. SDK có handling reconnect/audio autoplay. Cấu hình tối ưu này không tự chứng minh một mức tải nếu chưa có kết quả đo tương ứng.

## Webhook và reconciler

Webhook POST `/api/calls/livekit/webhook` miễn JWT ứng dụng nhưng verify LiveKit token/hash raw body, chặn body quá 256 KiB, ẩn khỏi OpenAPI. Sau xác minh nó đọc snapshot để sync, không áp thẳng delta cũ lên phiên mới.

Receiver có trong mã; sender webhook chưa được khai báo trong LiveKit YAML self-hosted hiện tại. Không vẽ webhook như kênh bắt buộc đã bật sẵn. Nếu cấu hình sender ngoài hệ thống, endpoint còn cần truy cập được từ LiveKit.

Reconciler chạy trong mỗi API worker khi đủ config. Mỗi vòng đọc GROUP ACTIVE/cleanup pending, sync có giới hạn đồng thời 4, rồi nghỉ mặc định 10 giây. Đây không phải lịch chính xác mỗi 10 giây. Nó xác nhận membership, deadline và snapshot ACTIVE; loại participant không còn được phép và xóa room khi call kết thúc. Cleanup pending lưu trong DB để thử lại sau lỗi.

## Deployment và mạng

Self-hosted YAML một node: signaling/API 7880, RTC TCP 7881, UDP 7882; IP công bố cần tới được từ browser. Cloud dùng URL/key/secret Cloud; backend API URL có thể khác URL public. Không có failover tự động giữa hai deployment.

HTTP tunnel chỉ giúp web/signaling, không mở UDP media. DIRECT dùng ICE_SERVERS; GROUP cần ICE/TURN/media riêng của deployment LiveKit. Chi tiết mạng tại [16](16-goi-xuyen-mang-lam-may-chu.md), thao tác tại [RUN_GUIDE](../RUN_GUIDE.md).

Kết quả SFU trong project: [report_summary.md](../benchmark/experiments/05_group_sfu/report_summary.md). Không coi đây là phép đo lại cho mọi môi trường hoặc kết quả mới của lần cập nhật tài liệu.
