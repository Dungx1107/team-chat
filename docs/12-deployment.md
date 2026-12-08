# 12. Deployment

Tài liệu mô tả topology trong mã nguồn. Cài đặt và các lệnh chạy tập trung ở [RUN_GUIDE](../RUN_GUIDE.md).

## Compose ứng dụng

Nguồn: [docker-compose.yml](../docker-compose.yml), [backend Dockerfile](../backend/Dockerfile), [Nginx Dockerfile](../deploy/nginx/Dockerfile).

| Thành phần | Cổng host mặc định | Persistence / cấu hình |
|---|---|---|
| Redis 7 | 6379/TCP | Volume redis_data |
| Backend Python 3.11 | 8000/TCP qua PORT | `.env` + environment; bind mount backend |
| Nginx | 80/443 | Frontend read-only, certs volume, LiveKit location config |
| LiveKit v1.13.11 | 7880/TCP, 7881/TCP, 7882/UDP | Profile livekit, YAML mount, node IP/key qua Compose |
| Autoheal | Không publish | Profile autoheal, Docker socket |
| Supabase | Ngoài Compose | PostgreSQL + Storage qua URL/credentials |

Không có PostgreSQL local hoặc coturn trong Compose ứng dụng. Backend `depends_on` Redis; web chờ backend started, không phải readiness toàn bộ phụ thuộc. Dockerfile mặc định 1 Uvicorn worker; override có thể chọn số khác.

```mermaid
flowchart LR
    B[Browser] --> N[Nginx web]
    N --> A[Backend]
    A --> R[(Redis)]
    A --> D[(Supabase PostgreSQL)]
    A --> S[(Supabase Storage)]
    A <-->|Room API| L[LiveKit local hoặc Cloud]
    B <-->|GROUP media| L
```

## Image và volume

Backend cài requirements, tạo appuser non-root và thư mục uploads; Compose bind mount mã nguồn nên đây vẫn là cấu hình có đặc điểm phát triển/demo, không phải image bất biến hoàn toàn. Tạo uploads không đồng nghĩa dùng LocalFileStorage trong môi trường Supabase.

Nginx image copy nginx.conf và script sinh cert; frontend lại được mount. Thay Nginx config trong image cần rebuild, sửa frontend chỉ cần tải lại browser. Chứng chỉ tự ký giữ ở certs; CERT_IPS chỉ tác dụng khi script sinh mới.

Dừng/recreate container không xóa Supabase. `down -v` xóa volume local được Compose quản lý; không reset DB/cloud bucket.

## Proxy và mạng

[nginx.conf](../deploy/nginx/nginx.conf) phục vụ frontend, `/api/`, `/ws`, docs/redoc/health. Signaling self-hosted đi qua [nginx-location.conf](../deploy/livekit/nginx-location.conf) tại `/livekit/`; upstream dùng Docker resolver khi có request để không buộc Nginx có server local lúc dùng Cloud.

Listener 8080 có trong Nginx nhưng chưa publish trong Compose. TUNNEL_PORT ở file mẫu chưa có wiring. Muốn tunnel HTTP cần override port riêng. Redirect HTTP sang HTTPS hiện không tự thêm port HTTPS tùy chỉnh.

LiveKit media không đi qua FastAPI hoặc HTTP proxy thông thường. YAML self-hosted đặt UDP mux 7882, TCP 7881, use_external_ip false và node IP từ Compose; local/LAN khác Internet. ICE_SERVERS cho DIRECT không tự thay cấu hình RTC của SFU.

## Health và task nền

Backend healthcheck gọi `/health/live`, không dùng DB probe trực tiếp làm liveness. `/health/ready` phản ánh phụ thuộc, có 503 khi critical DOWN và degraded khi chức năng phụ lỗi. Health failure không tự làm Compose restart; autoheal là service tùy chọn dùng Docker socket.

Consumer, reconciler, Redis listener và monitor chạy trong API process. Mỗi worker có pool DB, slot file và các task liên quan riêng. Tăng worker cần tính tài nguyên tổng, không chỉ CPU.

## Compose benchmark

[docker-compose.bench.yml](../docker-compose.bench.yml) có project name riêng: local PostgreSQL 16 port 5433, Redis port 6380, backend port 8001, volume bench_pgdata/bench_uploads. Storage local và JWT riêng. Không có Nginx/turn. LiveKit/autoheal có thể bật bằng profile.

Compose không dùng env_file ứng dụng nhưng vẫn nội suy biến host/.env đã khai báo, gồm credentials LiveKit. Các biến file Bulkhead cần override environment riêng. Hai môi trường thường tách DB/JWT/file nhưng LiveKit có thể tranh cổng, nên không hứa chạy đồng thời mọi profile mà không xung đột.

Nguồn deployment là YAML hiện tại, không dựa vào số cổng/service trong tài liệu cũ. Xem [mạng](16-goi-xuyen-mang-lam-may-chu.md), [pha 2](17-kien-truc-pha-2.md).
