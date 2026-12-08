# 15. Dịch vụ ngoài và adapter

Tài liệu giải thích các phụ thuộc bên ngoài mà mã nguồn đang dùng. Hướng dẫn cấu hình từng bước nằm trong [RUN_GUIDE](../RUN_GUIDE.md); không cố định bảng giá, quota hoặc các bước giao diện nhà cung cấp vào đặc điểm của project.

## Vai trò theo chức năng

| Phụ thuộc | Project dùng cho | Cấu hình / nguồn |
|---|---|---|
| Supabase PostgreSQL | Dữ liệu nghiệp vụ, token và metadata | DATABASE_URL, [session.py](../backend/app/infra/db/session.py) |
| Supabase Storage | Attachment/avatar môi trường ứng dụng | SUPABASE_*, [supabase_storage.py](../backend/app/infra/storage/supabase_storage.py) |
| Google Identity | ID token login, không phải auth/session toàn bộ ứng dụng | GOOGLE_CLIENT_ID, [AuthService](../backend/app/services/auth_service.py) |
| LiveKit self-hosted/Cloud | Media GROUP và Room API | LIVEKIT_*, [gateway](../backend/app/infra/media/livekit_gateway.py) |
| STUN/TURN | Tìm đường/relay DIRECT WebRTC | ICE_SERVERS, [Settings parser](../backend/app/config.py) |
| CDN frontend | Tailwind, Google Identity, LiveKit browser SDK theo HTML | [index.html](../frontend/index.html) |
| HTTP tunnel tùy chọn | Public web/API/WS khi host không có ingress public phù hợp | Proxy Nginx và override, không là service có sẵn trong Compose |

Redis trong Compose là container hạ tầng của project, không mặc định là managed service của nhà cung cấp khác.

## Supabase

Backend kết nối PostgreSQL bằng SQLAlchemy/Psycopg; Storage là adapter riêng. Dùng Supabase không có nghĩa project chuyển sang Supabase Auth/Realtime: JWT, refresh, role phòng và WebSocket vẫn do mã ứng dụng xử lý.

Bucket cần tồn tại và tên khớp cấu hình. Service-role key chỉ dùng ở backend. Storage save/download hiện giữ cả file dạng bytes trong RAM; không có signed-URL direct upload/download trong luồng hiện tại. DB và object upload không chung transaction.

## Google login

Frontend lấy credential qua Google Identity, backend verify ID token theo Client ID và email_verified, rồi cấp JWT/refresh của Team Chat. Nếu email đã có user, service dùng tài khoản tương ứng; Google login không tự join phòng.

Origin và Client ID thực tế phải khớp deployment. Không khẳng định mặc định mọi localhost/domain/tunnel đều được nhà cung cấp cho phép. Cấu hình origin thay đổi theo OAuth client của nhóm; tham khảo [RUN_GUIDE](../RUN_GUIDE.md#6-google-login-tùy-chọn).

## LiveKit self-hosted và Cloud

Hai deployment dùng cùng frontend SDK và gateway. Khác ở nơi vận hành SFU, URL và credentials; self-hosted cần quản lý node IP/cổng mạng, Cloud dùng project URL được cấp. Backend vẫn kiểm tra room membership/admission trước token.

Cloud không thay thế hosting frontend/backend và không đưa DIRECT qua SFU. Không có failover tự động hoặc bộ cân bằng tải Cloud/self-hosted do ứng dụng tự viết. Quota/chi phí của tài khoản không nằm trong mã và không được coi là sức chịu tải đã đo của project.

## STUN/TURN

STUN hỗ trợ ICE biết địa chỉ/đường kết nối; TURN relay khi peer không nối trực tiếp được. DIRECT lấy danh sách ICE từ backend config; credential cần browser biết để xác thực TURN. API secret LiveKit/service-role Storage có vai trò khác, không đưa chúng vào ICE_SERVERS.

`check_turn.py` kiểm tra một số phản hồi STUN/TURN, không chứng minh toàn bộ credential, TLS, NAT và media end-to-end đều đúng. `?relay=1` là policy kiểm tra DIRECT; không thay cấu hình GROUP LiveKit. Không có profile coturn trong Compose hiện tại.

## Tunnel và ingress

Tunnel là một lựa chọn để đưa HTTPS web/API/WS ra ngoài, không phải thành phần bắt buộc cho mọi topology. Nginx có listener 8080, nhưng host mapping chưa có trong Compose; cần override theo RUN_GUIDE trước khi trỏ tunnel tới localhost:8080.

Tunnel HTTP không mở UDP/TCP media LiveKit hoặc tự dựng TURN. Vì vậy không có quy tắc đơn giản rằng chỉ cần tunnel + một TURN credential là mọi cuộc GROUP self-hosted đã hoạt động.

## Phạm vi sử dụng và đo tải

Benchmark mặc định dùng DB/Storage local và JWT riêng để tách dữ liệu ứng dụng. Nếu chủ động dùng dịch vụ managed để tạo tải, tài khoản/quota/lưu lượng thuộc dịch vụ đó; đây là một môi trường đo khác, không tự tương đương kết quả local đã lưu.

Tài liệu chỉ dẫn tới kết quả trong [thí nghiệm](../benchmark/experiments/), không ghi hạn mức miễn phí hoặc giá dịch vụ thay cho kết quả project. Không cần đăng ký thêm dịch vụ để chạy HTTP benchmark local; đo SFU cần SFU và công cụ publish/subscribe media tương ứng.

Xem [deployment](12-deployment.md), [mạng](16-goi-xuyen-mang-lam-may-chu.md), [cuộc gọi](10-call-features.md).
