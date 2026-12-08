# 16. Truy cập khác mạng và máy cá nhân làm host

Máy cá nhân có thể host Nginx/backend/Redis và SFU self-hosted theo Compose, trong khi DB/Storage ứng dụng ở Supabase. Khả năng chat/gọi từ thiết bị khác phụ thuộc từng đường kết nối, không chỉ việc container đã chạy.

Các bước cài đặt và lệnh override ở [RUN_GUIDE — LAN/Internet](../RUN_GUIDE.md#7-truy-cập-qua-lan-hoặc-internet). Tài liệu này tập trung giải thích topology và điều kiện thực tế, không lặp lại bộ lệnh cài đặt.

## Ba đường phải kiểm tra

| Đường | Endpoint / yêu cầu |
|---|---|
| Web và nghiệp vụ | Browser tới HTTPS Nginx, API và WebSocket cùng origin |
| DIRECT | Hai browser thiết lập WebRTC qua ICE_SERVERS, P2P hoặc TURN |
| GROUP | Browser tới URL signaling/media LiveKit; backend tới Room API |

```mermaid
flowchart LR
    C[Browser từ mạng khác] <-->|HTTPS / WSS| I[Ingress public hoặc HTTP tunnel]
    I <--> N[Nginx trên máy host]
    N <--> A[Backend]
    A <--> D[(Supabase)]
    A <-->|Room API| L[LiveKit self-hosted hoặc Cloud]
    C <-->|GROUP media| L
    C <-->|DIRECT media, P2P/TURN| P[Browser đối tác]
```

Web truy cập được không chứng minh media truy cập được. Room API backend thành công cũng chưa xác nhận ICE từ browser đã tới node.

## Cùng máy, LAN và Internet

| Môi trường | Điều kiện |
|---|---|
| Browser cùng host | URL localhost có thể dùng; self-hosted loopback dành trường hợp này |
| LAN | URL web/IP node phải là IP máy host tới được; firewall/cert/secure context đúng |
| Internet | Ingress HTTPS public; GROUP SFU có đường media public phù hợp; DIRECT có ICE/P2P/TURN theo mạng |

`localhost` trên điện thoại là điện thoại, không phải host. Cùng Wi-Fi vẫn có thể bị client isolation hoặc firewall. Config self-hosted YAML hiện không tự giải quyết NAT public; LIVEKIT_NODE_IP phải được chọn theo mạng thật.

## Tunnel HTTP

Nginx listener 8080 tồn tại nhưng Compose chưa publish port. TUNNEL_PORT trong file mẫu chưa có wiring. RUN_GUIDE cung cấp override bind 127.0.0.1:8080:8080; chỉ sau đó tunnel mới có origin HTTP trên host.

HTTP tunnel phục vụ frontend/REST/WS và có thể signaling HTTP/WSS phù hợp, không tự chuyển tiếp UDP 7882. Không gửi localhost/127.0.0.1 làm URL cho người ở mạng khác. Domain public của web và URL LiveKit có thể khác nhau.

Nếu dùng Google login, origin public phải khớp OAuth client; token/credentials backend vẫn giữ riêng, không phát API secret cùng URL chia sẻ.

## DIRECT và TURN

ICE_SERVERS được parser backend trả về cho DIRECT. Nếu không nối P2P được thì cần TURN có địa chỉ/credential truy cập được. Có STUN không bảo đảm mọi NAT cho nối trực tiếp; có response từ script TURN cũng chưa chứng minh cuộc gọi hoạt động.

`?relay=1` ép policy trên PeerConnection DIRECT. Không dùng thành công ở DIRECT để kết luận GROUP LiveKit đã có TURN/ICE đúng. Compose không có coturn; tự host TURN là hạ tầng riêng cần cấu hình riêng, không bật được chỉ bằng profile `turn` trong repo này.

## GROUP self-hosted hoặc Cloud

Self-hosted hiện có RTC TCP 7881 và UDP 7882; các cổng cần tới được theo topology, ngoài URL signaling. Backend API URL nội bộ `http://livekit:7880` không phải URL browser.

Cloud giảm phần vận hành node/media tự host, nhưng frontend/backend vẫn phải có ingress public và kết nối dịch vụ. Chuyển deployment bằng `.env`, không có auto failover và không bảo đảm giữ cuộc gọi đang chạy qua lần đổi server.

Receiver webhook cần LiveKit gọi được endpoint backend nếu bật sender. YAML hiện chưa khai báo sender; reconciler chạy định kỳ trong API worker để đối soát. Không mở thêm kênh chỉ vì thấy webhook handler trong source.

## Chẩn đoán theo lớp

| Triệu chứng | Lớp cần xem trước |
|---|---|
| Không mở được web | Ingress/tunnel, mapping host, HTTPS, firewall |
| Web mở nhưng API lỗi | Backend/DB/auth, health snapshot |
| WS không mở hoặc không nhận event | Upgrade proxy, token, subscribe, Redis listener |
| DIRECT có chuông nhưng không media | Quyền mic/camera và ICE/TURN |
| GROUP có room/session nhưng không media | URL public, node IP, ICE/RTC ports, browser SDK |
| Chỉ thiết bị khác lỗi | Loopback/IP sai, cert, isolation/firewall |
| Hết cuộc gọi nhưng participant còn | Admission deadline/reconciler/cleanup pending và LiveKit API |

Kiểm tra thực bằng ít nhất hai thiết bị/mạng mục tiêu, âm thanh/hình ảnh hai chiều và rời/reconnect. Health HTTP hoặc trạng thái JOINING trên UI chưa đủ. Không có phép thử xuyên mạng mới được thực hiện chỉ bằng việc cập nhật tài liệu này.

Xem [RUN_GUIDE](../RUN_GUIDE.md), [deployment](12-deployment.md), [cuộc gọi](10-call-features.md).
