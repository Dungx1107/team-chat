# Hướng dẫn cài đặt và vận hành Team Chat

Tài liệu này hướng dẫn cài đặt, cấu hình, chạy ứng dụng, thử chức năng và khởi động môi trường benchmark. Giới thiệu kiến trúc, dữ liệu và API nằm trong [README.md](README.md).

Các lệnh chính dùng PowerShell tại thư mục gốc repository, nơi có `docker-compose.yml`. Placeholder trong dấu `<...>` phải được thay bằng thông tin của môi trường; không sao chép nguyên placeholder để chạy.

## Mục lục

1. [Chuẩn bị môi trường](#1-chuẩn-bị-môi-trường)
2. [Tạo cấu hình Supabase và bảo mật](#2-tạo-cấu-hình-supabase-và-bảo-mật)
3. [Chọn LiveKit self-hosted hoặc LiveKit Cloud](#3-chọn-livekit-self-hosted-hoặc-livekit-cloud)
4. [Khởi động và kiểm tra lần đầu](#4-khởi-động-và-kiểm-tra-lần-đầu)
5. [Dữ liệu demo và kiểm tra chức năng](#5-dữ-liệu-demo-và-kiểm-tra-chức-năng)
6. [Google login tùy chọn](#6-google-login-tùy-chọn)
7. [Truy cập qua LAN hoặc Internet](#7-truy-cập-qua-lan-hoặc-internet)
8. [Chuyển deployment LiveKit](#8-chuyển-deployment-livekit)
9. [Tham chiếu biến môi trường](#9-tham-chiếu-biến-môi-trường)
10. [Worker, Bulkhead, queue và autoheal](#10-worker-bulkhead-queue-và-autoheal)
11. [Vận hành, cập nhật và dừng hệ thống](#11-vận-hành-cập-nhật-và-dừng-hệ-thống)
12. [Benchmark](#benchmark)
13. [Xử lý sự cố](#13-xử-lý-sự-cố)
14. [Checklist trước khi trình bày](#14-checklist-trước-khi-trình-bày)

## 1. Chuẩn bị môi trường

### 1.1. Phân biệt hai môi trường

| Nội dung | Ứng dụng | Benchmark |
|---|---|---|
| Compose | `docker-compose.yml` | `docker-compose.bench.yml` |
| PostgreSQL | Supabase qua `DATABASE_URL` | Local, DB `teamchat_bench` theo mặc định |
| Tệp | Supabase Storage | Volume `bench_uploads` |
| Backend host | 8000 | 8001 |
| Redis host | 6379 | 6380 |
| Frontend | Nginx HTTPS | Không có Nginx/frontend trong Compose benchmark |
| JWT | Secret ứng dụng | Secret benchmark riêng |
| Mục đích | Sử dụng/thử chức năng | Sinh dữ liệu ảo, tạo tải và quan sát |

Nếu chỉ muốn chạy giao diện và gọi thử, thực hiện mục 1–5. Không cần seed benchmark hoặc cài Locust.

### 1.2. Công cụ cần có

- Git nếu cần lấy/cập nhật repository.
- Docker Desktop trên Windows hoặc Docker Engine kèm Docker Compose trên môi trường tương ứng.
- Trình duyệt hỗ trợ WebRTC và quyền camera/micro.
- Supabase project có database và bucket Storage; cần credentials backend hợp lệ.
- Internet tới Supabase, registry Docker và các CDN frontend nạp thư viện.

Không cần Python trên host nếu chỉ chạy ứng dụng bằng Docker. Python và Locust chỉ cần trên máy tạo tải khi chạy bộ đo HTTP có sẵn.

Kiểm tra Docker trước khi chạy:

```powershell
docker version
docker compose version
```

`docker version` cần thấy Docker server phản hồi. Nếu Docker Desktop còn khởi động, chờ hoàn tất trước khi tiếp tục.

### 1.3. Mở đúng thư mục và kiểm tra cổng

Mở terminal tại thư mục `team-chat`, kiểm tra:

```powershell
Get-Item docker-compose.yml, .env.example, backend, frontend
```

| Cổng host mặc định | Dùng cho |
|---|---|
| 80/TCP | Nginx chuyển HTTP sang HTTPS |
| 443/TCP | Frontend, REST và WebSocket qua HTTPS |
| 8000/TCP | Backend trực tiếp |
| 6379/TCP | Redis ứng dụng |
| 7880/TCP | LiveKit signaling/API self-hosted |
| 7881/TCP | LiveKit RTC TCP |
| 7882/UDP | LiveKit RTC UDP |

Không cần mở cổng LiveKit local khi chỉ dùng Cloud. Nếu cổng ứng dụng bị chiếm, đổi biến port được Compose hỗ trợ; Redis ứng dụng hiện publish cố định 6379. Cách xử lý cổng xem mục 13.

## 2. Tạo cấu hình Supabase và bảo mật

### 2.1. Tạo `.env`

Chỉ sao chép khi chưa có file để tránh ghi đè cấu hình đang sử dụng:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Nếu dùng Bash:

```bash
[ -f .env ] || cp .env.example .env
```

Mở `.env` bằng editor. File này được Git ignore; không đưa secret vào README, JavaScript, ảnh chụp log hoặc commit.

### 2.2. Kết nối PostgreSQL

Điền `DATABASE_URL` bằng chuỗi kết nối của database/project được phép sử dụng. URL cần đủ user/password, host, port, database và SSL theo môi trường. Mật khẩu trong URL có ký tự đặc biệt cần được URL-encode.

Backend dùng SQLAlchemy; dependencies khai báo Psycopg 3. Dạng URL chỉ định driver tương ứng:

```dotenv
DATABASE_URL=postgresql+psycopg://<user>:<url-encoded-password>@<host>:<port>/<database>?sslmode=require
```

File mẫu hiện dùng dạng `postgresql://...`; nếu gặp lỗi thiếu `psycopg2`, dùng tiền tố `postgresql+psycopg://` với driver đang khai báo thay vì chỉ cài thêm package để bỏ qua lỗi.

Database phải truy cập được từ container. Tài khoản cần quyền tạo bảng và thực hiện các startup migration. Backend hiện tạo bảng còn thiếu và áp dụng SQL đã khai báo khi khởi động, không tự tạo database Supabase hoặc sửa mọi khác biệt schema.

### 2.3. Kết nối Storage

Chuẩn bị bucket Storage và điền:

```dotenv
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<backend-service-role-key>
SUPABASE_STORAGE_BUCKET=attachments
```

Tên bucket phải đúng bucket đã tạo. `.env.example` chọn `attachments`, trong khi fallback Settings là `teamchat-files`; không dựa vào hai tên này nếu project thực tế dùng tên khác. Storage adapter không tự tạo bucket.

`SUPABASE_SERVICE_ROLE_KEY` chỉ dùng ở backend. Browser tải attachment qua API có xác thực của ứng dụng; không chép key này vào frontend.

### 2.4. JWT và cấu hình cơ bản

```dotenv
PROJECT_NAME="Team Chat API"
JWT_SECRET_KEY=<secret-ngau-nhien-rieng-cua-ung-dung>
JWT_ALGORITHM=HS256
PORT=8000
HTTPS_PORT=443
HTTP_PORT=80
```

Có thể tạo secret bằng công cụ quản lý secret đang dùng; không giữ nguyên chuỗi mẫu. Compose cấp sẵn Redis nội bộ và cache Redis. Không cần cài Redis riêng trên host cho luồng Docker này.

## 3. Chọn LiveKit self-hosted hoặc LiveKit Cloud

### 3.1. Self-hosted để thử trên cùng máy

```dotenv
COMPOSE_PROFILES=livekit
LIVEKIT_DEPLOYMENT=self-hosted
LIVEKIT_URL=wss://localhost/livekit
LIVEKIT_API_URL=http://livekit:7880
LIVEKIT_NODE_IP=127.0.0.1
LIVEKIT_API_KEY=teamchat-local
LIVEKIT_API_SECRET=<secret-ngau-nhien-it-nhat-32-ky-tu>
LIVEKIT_ROOM_PREFIX=teamchat-call-
GROUP_CALL_MAX_PARTICIPANTS=0
```

| Giá trị | Ai sử dụng |
|---|---|
| `LIVEKIT_URL` | Browser kết nối SFU, phải truy cập được từ browser |
| `LIVEKIT_API_URL` | Backend gọi Room API trong mạng Docker |
| `LIVEKIT_NODE_IP` | Địa chỉ media node công bố khi self-hosted |
| API key/secret | Backend ký token và xác thực API; Compose truyền cùng cặp key cho server local |

`localhost`/127.0.0.1 ở đây dành cho browser trên chính máy chạy Docker. Đưa cho điện thoại URL localhost sẽ trỏ về điện thoại, không phải máy chủ. Thử nhiều thiết bị xem mục 7.

`GROUP_CALL_MAX_PARTICIPANTS=0` bỏ trần của ứng dụng, không bảo đảm số người vô hạn hoặc một mức chịu tải cụ thể.

### 3.2. LiveKit Cloud

Dùng URL project và API key/secret Cloud:

```dotenv
COMPOSE_PROFILES=
LIVEKIT_DEPLOYMENT=cloud
LIVEKIT_URL=wss://<project>.livekit.cloud
LIVEKIT_API_URL=
LIVEKIT_API_KEY=<cloud-api-key>
LIVEKIT_API_SECRET=<cloud-api-secret>
LIVEKIT_ROOM_PREFIX=teamchat-call-
GROUP_CALL_MAX_PARTICIPANTS=0
```

Khi API URL trống, gateway dùng `LIVEKIT_URL`. Backend và browser phải truy cập được project Cloud. Không cần bật container LiveKit local ở chế độ này.

Cấu hình này chỉ đổi media của GROUP. DIRECT 1–1 vẫn dùng `ICE_SERVERS`. URL ứng dụng/Nginx là cấu hình riêng, không được thay bằng URL LiveKit Cloud.

## 4. Khởi động và kiểm tra lần đầu

### 4.1. Kiểm tra Compose và build

```powershell
docker compose --env-file .env config --quiet
docker compose up -d --build
docker compose ps
```

`config --quiet` kiểm tra cấu hình mà không in bản render chứa secret. Nếu kiểm tra lỗi, sửa cú pháp `.env`/Compose trước khi khởi động.

Ứng dụng chạy các service:

| Service | Kỳ vọng |
|---|---|
| `redis` | Đang chạy |
| `backend` | Đang chạy; sau giai đoạn khởi động healthcheck có kết quả |
| `web` | Đang chạy và phục vụ HTTPS |
| `livekit` | Có khi bật profile `livekit` |
| `autoheal` | Chỉ có khi bật profile tương ứng |

Compose ứng dụng hiện không có DB local hoặc service/profile `turn`. PostgreSQL và Storage được kết nối qua URL Supabase.

### 4.2. Xem log

```powershell
docker compose logs --tail=100 backend web redis
```

Nếu self-hosted:

```powershell
docker compose logs --tail=100 livekit
```

Kiểm tra backend không lỗi import, kết nối DB hoặc migration; Nginx không lỗi chứng chỉ/config. Không gửi nguyên log hoặc file cấu hình có secret cho người khác.

### 4.3. Mở giao diện và cấp quyền

| URL mặc định | Chức năng |
|---|---|
| `https://localhost` | Giao diện |
| `https://localhost/docs` | Swagger |
| `https://localhost/redoc` | ReDoc |
| `https://localhost/api/openapi.json` | Schema API |

Nginx tự sinh chứng chỉ tự ký khi volume `certs` chưa có. Thiết lập tin cậy chứng chỉ trên thiết bị dùng thử. Cho phép camera/micro khi browser hỏi; nếu thiết bị vẫn coi trang không an toàn, kiểm tra secure context và chứng chỉ trước khi thử lại.

Truy cập bằng HTTPS trực tiếp nếu đổi `HTTPS_PORT`, ví dụ `https://localhost:8443`. Nginx redirect HTTP hiện không tự thêm port HTTPS tùy chỉnh.

### 4.4. Kiểm tra readiness

Mở `https://localhost/health/ready` hoặc gọi HTTP nội bộ, không phụ thuộc chứng chỉ:

```powershell
docker compose exec backend python -c "import http.client; c=http.client.HTTPConnection('127.0.0.1',8000,timeout=5); c.request('GET','/health/ready'); r=c.getresponse(); print(r.status); print(r.read().decode()); c.close()"
```

Lệnh in cả status và body khi readiness trả 503, giúp xác định component lỗi.

| Endpoint | Cách đọc |
|---|---|
| `/health` | Thông tin tương thích, online trong worker, cache stats; không đủ để xác nhận mọi phụ thuộc |
| `/health/live` | Event loop/vòng monitor còn chạy; Docker dùng endpoint này |
| `/health/ready` | Snapshot từng component, trạng thái, latency và detail |

DB là critical; khi được xác nhận DOWN, readiness trả 503 và guard chặn API sớm. Component không critical lỗi có thể tạo `degraded` nhưng vẫn trả 200. LiveKit chỉ được probe khi đủ cấu hình, nên không thấy component LiveKit không chứng minh media đã sẵn sàng.

## 5. Dữ liệu demo và kiểm tra chức năng

### 5.1. Tạo tài khoản demo

Có thể tự đăng ký trên giao diện. Nếu cần bộ tài khoản mẫu:

```powershell
docker compose exec backend python seed_users.py
```

Script ghi vào DB ứng dụng đang cấu hình. Nó không phải lệnh reset DB và không đảm bảo sửa mọi trạng thái đã bị thay đổi trước đó.

| Email | Vai trò ban đầu trong Phòng Kiến Trúc |
|---|---|
| `user1@example.com` | OWNER |
| `user2@example.com` | ADMIN |
| `user3@example.com` | MEMBER |
| `user4@example.com` | Chưa vào phòng |

Mật khẩu demo chung `password123`. Có phòng riêng tư Nhóm Trưởng cho user1/user2 và tin nhắn mẫu. Chỉ seed bộ này trong môi trường được phép dùng dữ liệu demo. Không chạy script benchmark seed để thay cho script demo này.

### 5.2. Chat và phân quyền

Mở cửa sổ thường và ẩn danh hoặc hai thiết bị, đăng nhập tài khoản khác nhau:

1. Cho hai tài khoản vào cùng phòng, gửi tin và xác nhận phía kia nhận không cần F5.
2. Thử reply, reaction, sửa/xóa tin của mình, ghim bằng OWNER/ADMIN.
3. Gửi attachment nhỏ, xem và tải lại; kiểm tra caption, tên file và quyền truy cập.
4. Tạo lời mời cho user4, chấp nhận từ tài khoản được mời, kiểm tra phòng xuất hiện.
5. Thử thao tác không đủ quyền, ví dụ MEMBER sửa phòng, và xác nhận API từ chối.

### 5.3. Gọi 1–1 và nhóm

1–1: gọi từ danh sách thành viên, bên nhận chấp nhận; kiểm tra cả tiếng/hình hai chiều, mute/camera và kết thúc.

Nhóm: bắt đầu GROUP trong phòng, cho tài khoản khác tham gia; kiểm tra nhận media, một người rời và người còn lại tiếp tục gọi được. Nếu chỉ hiện trạng thái kết nối nhưng không có tiếng/hình, kiểm tra đường media thay vì chỉ dựa vào signaling hoặc health HTTP.

Tắt ứng dụng khác đang chiếm camera. Khi thử nhiều browser/tab trên một máy, khả năng dùng chung webcam phụ thuộc browser/thiết bị; có thể thử audio trước để tách lỗi camera khỏi lỗi mạng.

## 6. Google login tùy chọn

Đăng nhập email/mật khẩu không cần Google login. Nếu nhóm dùng OAuth client riêng:

1. Chuẩn bị Web OAuth Client ID và cho phép đúng origin frontend thực tế.
2. Đặt `GOOGLE_CLIENT_ID` trong `.env` backend.
3. Sửa cùng Client ID tại `client_id` trong `initGoogleSignIn()` ở [app.js](frontend/js/app.js).
4. Recreate backend rồi tải lại frontend bằng Ctrl+F5.

```powershell
docker compose up -d --force-recreate backend
```

Origin gồm protocol, hostname và port, không phải `/api` hoặc trang con. Ví dụ `https://localhost` khác `https://localhost:8443`. Cấu hình audience phía backend và client phía browser phải khớp; chỉ đổi `.env` chưa đổi được giá trị hard-code frontend. Không đặt OAuth Client Secret trong JavaScript.

## 7. Truy cập qua LAN hoặc Internet

### 7.1. Chuẩn bị LAN

Dùng `ipconfig` lấy IPv4 của card mạng kết nối thiết bị thử. Ví dụ máy chủ có IP `192.168.1.18`. Điện thoại/máy khác phải truy cập được IP này; Wi-Fi client isolation hoặc firewall có thể chặn dù cùng Wi-Fi.

Self-hosted, sửa `.env`:

```dotenv
CERT_IPS=192.168.1.18
LIVEKIT_URL=wss://192.168.1.18/livekit
LIVEKIT_NODE_IP=192.168.1.18
LIVEKIT_API_URL=http://livekit:7880
```

```powershell
docker compose up -d --force-recreate backend web livekit
```

Với Cloud, chỉ đặt `CERT_IPS` cho web, giữ URL Cloud và recreate `backend web`. Không đưa IP LAN vào URL LiveKit Cloud.

Thiết bị mở `https://192.168.1.18`. Nếu dùng HTTPS port khác, mở kèm port và đưa port đó vào `LIVEKIT_URL` self-hosted. Firewall cần cho phép cổng HTTPS; self-hosted thêm 7881/TCP và 7882/UDP. Config API nội bộ `http://livekit:7880` chỉ dành backend, không đưa cho browser.

### 7.2. Sinh lại chứng chỉ khi đổi IP

`CERT_IPS` chỉ tác dụng khi sinh mới; script giữ chứng chỉ đã có trong volume. Khi cần sinh lại, xóa đúng hai file chứng chỉ rồi recreate `web`:

```powershell
docker compose exec web sh -c 'rm -f /etc/nginx/certs/server.crt /etc/nginx/certs/server.key'
docker compose up -d --force-recreate web
```

Nếu đang dùng override Compose, dùng cùng danh sách file khi recreate. Thiết bị có thể cần thiết lập lại tin cậy. Bước này chỉ thay chứng chỉ, không cần xóa volume DB/Storage hoặc `down -v`.

### 7.3. Hai đường kết nối khi khác mạng

| Đường | Cần gì |
|---|---|
| Web/API/WebSocket | Địa chỉ HTTPS/WSS public tới Nginx |
| DIRECT media | WebRTC trực tiếp hoặc TURN truy cập được |
| GROUP media | Browser truy cập được LiveKit SFU và đường ICE/media tương ứng |

Đưa web qua tunnel không tự mở đường media. LiveKit self-hosted YAML hiện hướng tới local/LAN; Internet cần IP/domain, NAT/firewall và ICE/TURN/TLS phù hợp. Dùng Cloud cho nhóm vẫn cần địa chỉ public riêng cho web/API.

### 7.4. Mở cổng tunnel HTTP

Nginx có listener 8080 nhưng Compose hiện chưa publish cổng này. `TUNNEL_PORT` trong file mẫu chưa được sử dụng. Nếu công cụ tunnel sẽ trỏ `http://localhost:8080`, tạo file override local `compose.tunnel.local.yml`:

```yaml
services:
  web:
    ports:
      - "127.0.0.1:8080:8080"
```

```powershell
docker compose -f docker-compose.yml -f compose.tunnel.local.yml config --quiet
docker compose -f docker-compose.yml -f compose.tunnel.local.yml up -d web
```

Cho tunnel chuyển tới `http://localhost:8080`, dùng URL HTTPS public mà công cụ cấp để mở web. Cổng này chỉ bind loopback, không mở HTTP thuần ra LAN. Dùng cùng cặp file Compose khi cập nhật service; lệnh Compose mặc định có thể bỏ mapping override khi recreate.

Nếu dùng self-hosted qua tunnel, `LIVEKIT_URL` signaling phải là URL public browser tới được, nhưng còn phải cấu hình đường media phù hợp. Tunnel HTTP không chuyển tiếp UDP 7882 của LiveKit.

### 7.5. TURN cho DIRECT

Đặt TURN thực tế mà browser truy cập được trong `ICE_SERVERS`:

```dotenv
ICE_SERVERS=stun:stun.l.google.com:19302,turn:turn.example.com:3478|USERNAME|PASSWORD
```

Hoặc JSON trên một dòng:

```dotenv
ICE_SERVERS=[{"urls":["turn:turn.example.com:3478","turn:turn.example.com:3478?transport=tcp"],"username":"USERNAME","credential":"PASSWORD"}]
```

```powershell
docker compose up -d --force-recreate backend
docker compose exec backend python check_turn.py
```

Compose hiện không có service/profile `turn`; các biến `TURN_*` không khởi động server. `ICE_SERVERS` không tự cấu hình TURN cho LiveKit SFU. Chẩn đoán TURN cần được xác nhận thêm bằng cuộc gọi thực giữa hai mạng.

## 8. Chuyển deployment LiveKit

### 8.1. Self-hosted sang Cloud

1. Kết thúc các cuộc gọi nhóm đang dùng deployment cũ.
2. Dừng LiveKit local:

```powershell
docker compose --profile livekit stop livekit
```

3. Đổi `.env` theo mục 3.2; bỏ profile `livekit`, thay URL/key/secret Cloud, để API URL trống nếu dùng cùng endpoint.
4. Áp dụng:

```powershell
docker compose up -d --force-recreate backend web
```

5. Tải lại trang, xem readiness rồi tạo một cuộc gọi nhóm mới.

### 8.2. Cloud sang self-hosted

Khôi phục cấu hình mục 3.1, hoặc IP LAN ở mục 7.1; đặt `COMPOSE_PROFILES=livekit`, key/secret của server local:

```powershell
docker compose up -d --force-recreate backend web livekit
```

Tải lại trang và thử cuộc gọi mới. Đây là chuyển cấu hình deployment, không phải failover tự động, không đảm bảo giữ nguyên cuộc gọi đang diễn ra khi đổi server.


## 9. Tham chiếu biến môi trường

Nguồn đối chiếu: [.env.example](.env.example), [config.py](backend/app/config.py), [docker-compose.yml](docker-compose.yml). Biến được Settings hỗ trợ nhưng chưa có trong file mẫu có thể thêm vào `.env` ứng dụng.

### 9.1. Ứng dụng, database và Storage

| Biến | Mặc định trong code / ý nghĩa |
|---|---|
| `PROJECT_NAME` | `Team Chat API`, tên API |
| `PORT` | Compose map host 8000; Uvicorn container nghe 8000 |
| `DATABASE_URL` | Chuỗi kết nối SQLAlchemy tới PostgreSQL, bắt buộc điền cho môi trường chạy |
| `DB_POOL_SIZE` | 20 kết nối thường trực tối đa mỗi worker theo cấu hình pool |
| `DB_MAX_OVERFLOW` | Cho phép thêm 30 kết nối mỗi worker khi cần |
| `DB_POOL_TIMEOUT_SECONDS` | 10 giây chờ lấy connection |
| `DB_CONNECT_TIMEOUT_SECONDS` | 5 giây chờ mở kết nối PostgreSQL |
| `DB_TCP_USER_TIMEOUT_MS` | 10000 ms cho TCP user timeout; 0 để không đặt tùy chọn này |
| `STORAGE_BACKEND` | `supabase`; `local` dùng adapter filesystem, như Compose benchmark |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | Kết nối Storage ở backend |
| `SUPABASE_STORAGE_BUCKET` | Code mặc định `teamchat-files`; `.env.example` đặt `attachments`; phải khớp bucket thực tế |
| `UPLOAD_DIR` | `/app/uploads`, thư mục adapter local và thư mục backend tạo lúc startup |
| `MAX_UPLOAD_BYTES` | Có trong Settings; giới hạn attachment nghiệp vụ hiện nằm tại entity, 25 MiB |
| `CORS_ORIGINS` | `*` hoặc danh sách origin cách nhau bằng dấu phẩy |
| `HTTPS_PORT`, `HTTP_PORT` | Cổng host Nginx, 443 và 80 |
| `CERT_IPS` | IP LAN cách nhau bằng dấu phẩy khi sinh chứng chỉ lần đầu |

Pool DB tính riêng từng worker. Đây là trần cấu hình, không phải số connection luôn mở. Bucket trong file mẫu và fallback code có tên khác nhau; luôn đặt tên thật. `MAX_UPLOAD_BYTES` chưa thay thế giới hạn 25 MiB tại entity.

### 9.2. JWT và Google login

| Biến | Ý nghĩa |
|---|---|
| `JWT_SECRET_KEY` | Secret ký/kiểm tra JWT, thay giá trị mẫu |
| `JWT_ALGORITHM` | Mặc định `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Settings mặc định 1440 nhưng hàm cấp token hiện dùng 60 phút nếu không truyền thời hạn riêng |
| `GOOGLE_CLIENT_ID` | Audience xác minh Google ID token |

Access token mặc định thực tế là 60 phút theo helper JWT, refresh token được cấp hạn 7 ngày. Không coi việc chỉ đổi `ACCESS_TOKEN_EXPIRE_MINUTES` là đã đổi TTL helper.

### 9.3. Redis, cache, queue và rate limit

| Biến | Mặc định / cách sử dụng |
|---|---|
| `REDIS_URL` | Code mặc định localhost; Compose ứng dụng ghi đè `redis://redis:6379/0` |
| `ENABLE_REDIS_PUBSUB` | `true`, đồng bộ sự kiện giữa các worker |
| `CACHE_ENABLED` | `true` |
| `CACHE_BACKEND` | Code `memory`; Compose ứng dụng ghi đè `redis` để dùng chung nhiều worker |
| `CACHE_TTL_SECONDS` | 60 giây |
| `RATE_LIMIT_MSG_PER_MINUTE` | 60 tin/phút/user ở đường gửi tin văn bản |
| `RATE_LIMIT_UPLOAD_MB_PER_5M` | 50 MB/5 phút/user theo bộ đếm upload middleware |
| `ENABLE_MESSAGE_QUEUE` | `false`; bật để gửi text qua queue |
| `MESSAGE_QUEUE_NAME` | `queue:messages` |
| `MESSAGE_PROCESSING_QUEUE_NAME` | `queue:messages:processing`, làm tiền tố danh sách processing |
| `MAX_QUEUE_SIZE` | 10000 job chờ ở hàng chính |
| `MESSAGE_CONSUMER_CONCURRENCY` | 8 tác vụ xử lý theo cấu hình consumer mỗi worker |
| `MESSAGE_CONSUMER_BATCH_SIZE` | 50 job/lô, Settings cho phép 1–500 |

Queue còn đọc trực tiếp environment: `MESSAGE_QUEUE_LEASE_SECONDS=30`, `MESSAGE_QUEUE_MAX_ATTEMPTS=5`, `MESSAGE_QUEUE_RETRY_BASE_SECONDS=1.0`, `MESSAGE_QUEUE_DEAD_NAME` cho tên dead-letter. Code cache mặc định memory nhưng Compose ứng dụng ép Redis; memory cache không phù hợp invalidation chung nhiều worker.

### 9.4. File Bulkhead và Health Monitoring

| Biến | Mặc định / ý nghĩa |
|---|---|
| `FILE_BULKHEAD_ENABLED` | `true` |
| `FILE_BULKHEAD_MAX_CONCURRENT` | 16 slot chung upload/download attachment mỗi worker |
| `FILE_BULKHEAD_RETRY_AFTER_SECONDS` | 1 giây trong header phản hồi khi đầy |
| `HEALTH_GUARDS_ENABLED` | `true`, bật guard theo trạng thái monitor |
| `HEALTH_CHECK_INTERVAL_SECONDS` | 5 giây nghỉ giữa các vòng kiểm tra |
| `HEALTH_CHECK_TIMEOUT_SECONDS` | 2 giây cho timeout probe ở monitor |
| `HEALTH_FAILURE_THRESHOLD` | 2 kết quả liên tiếp để xác nhận thay đổi trạng thái theo logic monitor |

Slot upload/download dùng chung, không phải 16 cho từng loại. Giá trị 16 là mặc định, chưa phải ngưỡng tối ưu cho mọi máy. Health monitor có nhánh xác nhận UP ban đầu ngay; threshold áp dụng theo logic chuyển trạng thái trong code.

### 9.5. LiveKit self-hosted và LiveKit Cloud

| Biến | Vai trò |
|---|---|
| `COMPOSE_PROFILES` | `livekit` để chạy server self-hosted; để trống nếu chỉ dùng Cloud; thêm `autoheal` khi cần |
| `LIVEKIT_DEPLOYMENT` | `self-hosted` hoặc `cloud` |
| `LIVEKIT_URL` | URL public browser dùng để kết nối SFU |
| `LIVEKIT_API_URL` | URL backend gọi Room API; trống thì dùng `LIVEKIT_URL` |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | Credentials tương ứng deployment |
| `LIVEKIT_NODE_IP` | IP media browser truy cập được khi self-hosted; Compose mặc định 127.0.0.1 cho cùng máy |
| `LIVEKIT_SIGNAL_PORT` | Cổng host signaling self-hosted, mặc định 7880 |
| `LIVEKIT_ROOM_PREFIX` | `teamchat-call-`, tiền tố room theo call ID |
| `LIVEKIT_TOKEN_TTL_SECONDS` | 120 giây; Settings cho phép 30–600 |
| `GROUP_CALL_MAX_PARTICIPANTS` | 0: không đặt trần ứng dụng; số dương để giới hạn |
| `GROUP_CALL_ADMISSION_SECONDS` | 60 giây chờ kết nối media |
| `GROUP_CALL_RECONNECT_SECONDS` | 30 giây cho reconnect |
| `GROUP_CALL_SYNC_SECONDS` | 10 giây nghỉ sau mỗi vòng đối soát |

API URL là endpoint backend truy cập, public URL là endpoint browser truy cập. File mẫu dùng loopback cho thử cùng máy; mạng LAN/Internet cần đổi cấu hình theo mục 7.

### 9.6. Thứ tự ưu tiên và biến chưa được sử dụng

- Compose đọc shell/`.env` để nội suy `${...}` trong YAML. Giá trị shell có thể ghi đè giá trị `.env` khi nội suy.
- `backend.env_file` nạp `.env` gốc cho container ứng dụng; `backend.environment` ưu tiên hơn `env_file`, ví dụ URL Redis và backend cache.
- Settings đọc environment container và `.env` ở working directory backend. Trong Docker đó là `/app`; một file `backend/.env` tự tạo cũng được mount vào đây, cần tránh cấu hình cũ còn sót.
- Không có biến `WORKERS` trong Compose ứng dụng để tự đổi số process. Dockerfile đang chạy 1 worker.
- `ENVIRONMENT` trong mẫu chưa có logic Settings dùng để bật/tắt môi trường.
- `TUNNEL_PORT`, `TURN_EXTERNAL_IP`, `TURN_USER`, `TURN_PASSWORD` còn trong file mẫu nhưng Compose chưa dùng để publish tunnel hoặc dựng TURN.
- Đổi `.env` cần recreate service dùng biến đó. Nếu có shell variable cùng tên, xác nhận nó không ghi đè giá trị vừa sửa trong file.

## 10. Worker, Bulkhead, queue và autoheal

### 10.1. Điều chỉnh số worker ứng dụng

Dockerfile mặc định 1 worker. Nếu cần cấu hình nhiều worker, tạo override local `compose.workers.local.yml`, ví dụ 4 worker:

```yaml
services:
  backend:
    command: ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
```

```powershell
docker compose -f docker-compose.yml -f compose.workers.local.yml config --quiet
docker compose -f docker-compose.yml -f compose.workers.local.yml up -d --force-recreate backend
```

Dùng cùng bộ file override trong những lệnh cập nhật/recreate sau này. Nếu đồng thời cần tunnel, thêm cả override tunnel vào danh sách `-f`.

Trước khi tăng worker, xét tổng ngân sách:

| Tài nguyên | Phạm vi |
|---|---|
| DB pool chính | Mỗi worker có `DB_POOL_SIZE + DB_MAX_OVERFLOW` connection tối đa theo cấu hình |
| DB health probe | Có engine/kết nối riêng mỗi worker |
| Bulkhead | 16 transfer attachment chung mỗi worker theo mặc định |
| Consumer | Mỗi worker tạo task consumer khi bật queue |
| Reconciler | Mỗi worker chạy vòng đối soát khi LiveKit đủ cấu hình |

Với N worker, trần transfer lý thuyết là `N × FILE_BULKHEAD_MAX_CONCURRENT`; không phải giới hạn tập trung và không đảm bảo tải phân phối đều. `ENABLE_REDIS_PUBSUB=true` và cache Redis giúp chuyển event/cache giữa các worker, không làm toàn bộ presence trong RAM trở thành trạng thái tập trung.

### 10.2. Điều chỉnh Bulkhead

Ví dụ cấu hình trong `.env` ứng dụng:

```dotenv
FILE_BULKHEAD_ENABLED=true
FILE_BULKHEAD_MAX_CONCURRENT=16
FILE_BULKHEAD_RETRY_AFTER_SECONDS=1
```

```powershell
docker compose up -d --force-recreate backend
```

Nếu đang dùng override worker, dùng cùng các file `-f` khi áp dụng. Khi ngân sách đầy, request file bị từ chối ngay bằng 503, code `upload_bulkhead_full` hoặc `download_bulkhead_full`, kèm `Retry-After`. Đây không phải request đã xếp hàng.

Tin nhắn chữ và avatar không dùng ngân sách file. Slot giữ đến khi tác vụ/stream cleanup kết thúc, nên disconnect không luôn làm slot rảnh ngay nếu công việc đồng bộ bên trong còn chạy.

### 10.3. Bật Message Queue

Đổi `.env`:

```dotenv
ENABLE_MESSAGE_QUEUE=true
MAX_QUEUE_SIZE=10000
MESSAGE_CONSUMER_CONCURRENCY=8
MESSAGE_CONSUMER_BATCH_SIZE=50
```

Recreate backend, kiểm tra log và component `message_consumer` ở readiness. Không cần dựng một container consumer riêng; task chạy trong worker API hiện tại.

Khi queue tắt, gửi text trực tiếp trả 201 sau khi tạo tin. Khi queue bật, 202 chỉ xác nhận nhận job, phải quan sát persist/realtime để xác nhận kết quả. Queue đầy và lỗi hạ tầng không có cùng ý nghĩa với Bulkhead đầy. Tắt queue sau khi đã xử lý hết job đang chờ để tránh để lại công việc chưa tiêu thụ.

### 10.4. Bật autoheal

```powershell
docker compose --profile autoheal up -d
```

Hoặc lưu profile trong `.env` để các lần sau dùng cùng cấu hình:

```dotenv
COMPOSE_PROFILES=livekit,autoheal
```

Với Cloud, chỉ cần `COMPOSE_PROFILES=autoheal` nếu muốn bật cơ chế này. Autoheal cần Docker socket để restart container có nhãn tương ứng khi unhealthy. Không bật thì healthcheck vẫn đánh dấu trạng thái, nhưng `restart: unless-stopped` không restart chỉ vì unhealthy; policy này áp dụng khi tiến trình/container dừng theo điều kiện của Docker.

## 11. Vận hành, cập nhật và dừng hệ thống

### 11.1. Các lần chạy sau

Mở Docker và dùng đúng Compose/override của môi trường:

```powershell
docker compose up -d
docker compose ps
```

Không cần seed lại tài khoản demo sau mỗi lần khởi động. Dữ liệu ứng dụng vẫn ở Supabase.

### 11.2. Áp dụng thay đổi

| Loại thay đổi | Thao tác |
|---|---|
| Mã Python trong `backend/` bind mount | `docker compose restart backend` |
| Biến `.env` | `docker compose up -d --force-recreate backend` và service dùng biến đã đổi |
| `requirements.txt`/Dockerfile backend | `docker compose up -d --build backend` |
| HTML/CSS/JavaScript frontend | Ctrl+F5 trên browser |
| Nginx config nằm trong image | `docker compose up -d --build web` |
| LiveKit YAML mount | `docker compose restart livekit` nếu self-hosted |
| LiveKit node IP/key trong Compose | Recreate `livekit` và backend khi credentials/URL liên quan thay đổi |

Frontend không có bước npm build. Nếu tài nguyên từ CDN lỗi, xem Network/Console và Internet của browser.

### 11.3. Xem log và dừng

```powershell
docker compose logs -f backend
```

Nhấn Ctrl+C để thoát theo dõi log; thao tác đó không dừng container.

```powershell
docker compose down
```

`down` dừng và gỡ container/network của project, giữ named volume. Chứng chỉ/Redis local còn nguyên; database và file ứng dụng trên Supabase không bị xóa. `down -v` xóa named volume local của Compose, không reset Supabase. Không dùng lệnh này như bước cập nhật hoặc sửa thiếu cột.

### 11.4. Schema database

Backend có `create_all()` để tạo bảng thiếu và `apply_startup_migrations()` áp dụng SQL đã khai báo tại [main.py](backend/app/main.py). Bảng `startup_migrations` lưu dấu lệnh đã chạy. PostgreSQL dùng advisory lock để tránh nhiều worker áp dụng cùng lúc.

Nếu gặp thiếu cột/constraint:

1. Đọc log startup/migration.
2. Xác nhận backend đang kết nối đúng database.
3. Đối chiếu thay đổi ORM và SQL migration tương ứng trong mã được triển khai.
4. Áp dụng migration cần thiết theo phạm vi được phép, rồi khởi động lại backend.

Không tự xóa database/volume để bỏ lỗi schema. Cơ chế startup hiện tại không tự sinh migration cho mọi thay đổi ORM và chưa dùng Alembic.

## Benchmark

Phần này dùng Compose riêng; không thay thế cách chạy ứng dụng ở mục 1–5.

### 12.1. Cấu hình và cổng benchmark

| Nội dung | Giá trị mặc định |
|---|---|
| Project Compose | `team-chat-bench` |
| Backend | `http://localhost:8001`; `BENCH_PORT` đổi host port |
| DB | PostgreSQL 16, `teamchat_bench`; host port 5433 qua `BENCH_DB_PORT` |
| Redis | Host port 6380 qua `BENCH_REDIS_PORT`; backend dùng DB 1 |
| Storage | `local`, volume `bench_uploads` |
| Worker backend | `BENCH_WORKERS=1` |
| Cache | Bật, Redis |
| Message Queue | Tắt nếu không đặt `BENCH_ENABLE_MESSAGE_QUEUE` |
| JWT | Secret benchmark riêng |

Compose benchmark không có `env_file` nạp toàn bộ `.env` vào container. Compose vẫn nội suy biến khai báo từ shell/`.env`, bao gồm credentials LiveKit. Backend bind mount và Settings cũng có thể đọc `backend/.env` nếu file đó được tự tạo. Xác nhận các override đang dùng trước khi seed.

Các biến benchmark được ánh xạ riêng:

| Biến host | Tác dụng |
|---|---|
| `BENCH_BACKEND_DATABASE_URL` | Ghi đè DB benchmark; để mặc định local nếu không chủ đích đo DB khác |
| `BENCH_DB_POOL_SIZE`, `BENCH_DB_MAX_OVERFLOW` | Pool DB backend benchmark |
| `BENCH_ENABLE_REDIS_PUBSUB` | Bật/tắt Pub/Sub |
| `BENCH_ENABLE_MESSAGE_QUEUE` | Bật/tắt queue |
| `BENCH_MAX_QUEUE_SIZE`, `BENCH_MESSAGE_CONSUMER_CONCURRENCY` | Queue capacity và consumer |
| `BENCH_CACHE_ENABLED`, `BENCH_CACHE_TTL`, `BENCH_CACHE_BACKEND` | Cache |
| `BENCH_RATE_LIMIT_MSG_PER_MINUTE` | Hạn mức text của môi trường đo |
| `BENCH_LIVEKIT_URL` | URL SFU generator truy cập được |
| `BENCH_WORKERS` | Số process Uvicorn backend |

`BENCH_HOST` dùng bởi generator HTTP trên host, không phải địa chỉ bind backend. `--workers` của `run_load.py` là số tiến trình Locust, không phải `BENCH_WORKERS`.

### 12.2. Khởi động và seed

```powershell
docker compose --env-file .env -f docker-compose.bench.yml config --quiet
docker compose -f docker-compose.bench.yml up -d --build
docker compose -f docker-compose.bench.yml ps
```

Kiểm tra không có `BENCH_BACKEND_DATABASE_URL` trỏ nhầm DB thật trước khi chạy seed. Script seed xóa/tạo lại dữ liệu tại database được cấu hình, đồng thời tạo token và file mẫu.

```powershell
docker compose -f docker-compose.bench.yml run --rm backend python /benchmark/shared/seed_data.py
```

Mặc định script tạo 40 nhóm × 50 user, 10 phòng/nhóm và 250 tin/phòng. Có thể xem tùy chọn qua:

```powershell
docker compose -f docker-compose.bench.yml run --rm backend python /benchmark/shared/seed_data.py --help
```

Chỉ seed khi không có lượt đo đang chạy. Token/file sinh nằm ở `benchmark/shared/data/`, được ignore trong Git; không đưa token lên repository. Nếu token hết hạn, seed lại trước lượt đo mới.

### 12.3. Chạy HTTP generator

Trên máy tạo tải, cài Python và tạo môi trường nếu chưa có:

```powershell
if (!(Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install locust
.\.venv\Scripts\python.exe benchmark/run_load.py --help
```

Thử tải danh sách phòng với các mức nhỏ trước:

```powershell
.\.venv\Scripts\python.exe benchmark/run_load.py --scenario rooms --steps 50 100 --workers 1 --out "$env:TEMP\team-chat-rooms.json"
```

| Scenario | Tác vụ |
|---|---|
| `rooms` | Đọc danh sách phòng |
| `rooms_mixed` | Đọc phòng xen kẽ ghi tin |
| `history` | Đọc lịch sử |
| `send` | Gửi text |
| `upload` | Upload file mẫu |
| `session` | Phiên sử dụng nhiều tác vụ theo kịch bản có sẵn |

Kết quả ví dụ được ghi ra thư mục tạm, không ghi đè dữ liệu đo gốc. Khi generator ở máy khác, cần bản mã/bộ dữ liệu token tương ứng và đặt host truy cập được:

```powershell
$env:BENCH_HOST="http://<server-ip>:8001"
```

Thay IP thật trước khi chạy; backend port phải tới được từ generator. Không dùng token ứng dụng thay token benchmark.

### 12.4. Đổi worker benchmark

Ví dụ 4 worker backend:

```powershell
$env:BENCH_WORKERS="4"
docker compose -f docker-compose.bench.yml up -d --force-recreate backend
```

Giữ cấu hình đó trong các lệnh Compose của lượt đo. Khi xong có thể bỏ biến shell:

```powershell
Remove-Item Env:BENCH_WORKERS
```

Bỏ biến không đổi container đang chạy ngay; nhưng lần recreate tiếp theo sẽ dùng mặc định/giá trị từ `.env`. Ghi nhận cấu hình đã dùng cùng kết quả để tránh nhầm.

### 12.5. Truyền cấu hình Bulkhead cho benchmark

Các biến `FILE_BULKHEAD_*` chưa được Compose benchmark ánh xạ từ `.env` host. Đặt chúng ở `.env` host chưa đủ để thay cấu hình container benchmark. Muốn chạy với giá trị cụ thể, dùng override local, ví dụ `compose.bench.local.yml`:

```yaml
services:
  backend:
    environment:
      FILE_BULKHEAD_ENABLED: "true"
      FILE_BULKHEAD_MAX_CONCURRENT: "16"
      FILE_BULKHEAD_RETRY_AFTER_SECONDS: "1"
```

```powershell
docker compose -f docker-compose.bench.yml -f compose.bench.local.yml config --quiet
docker compose -f docker-compose.bench.yml -f compose.bench.local.yml up -d --force-recreate backend
```

Để A/B admission dùng cùng kịch bản, cấu hình tài nguyên và dữ liệu; đổi `FILE_BULKHEAD_ENABLED` theo lượt. Không đổi trần/tải cùng lúc rồi quy mọi chênh lệch cho Bulkhead. Tải upload riêng không tự chứng minh chat được bảo vệ; kịch bản hỗn hợp phải quan sát độ trễ/lỗi chat, transfer nhận/từ chối và tài nguyên. Đây là hướng dẫn cấu hình công cụ có sẵn, không có bộ đo mới được thêm bởi tài liệu này.

### 12.6. LiveKit self-hosted trong benchmark

Khi cần thử media, cấu hình secret/key LiveKit và URL generator truy cập được, rồi bật profile:

```powershell
docker compose -f docker-compose.bench.yml --profile livekit up -d --build
```

LiveKit benchmark kế thừa service self-hosted, dùng các cổng 7880/7881/7882. Nếu LiveKit ứng dụng đang chạy trên cùng host, sẽ có xung đột cổng. Chọn môi trường chạy phù hợp hoặc override đầy đủ; không tự dừng môi trường của người khác.

`BENCH_LIVEKIT_URL` là địa chỉ phía generator; backend benchmark vẫn gọi API nội bộ `http://livekit:7880`. Khi generator ở máy khác cần `LIVEKIT_NODE_IP` và firewall/media theo mạng thực tế.

Locust HTTP không đo khả năng chuyển tiếp video/audio; SFU cần công cụ publish/subscribe media. Không lấy throughput HTTP làm kết luận sức chịu tải media.

### 12.7. Kết quả và dừng benchmark

Danh sách báo cáo có sẵn: [README — Benchmark và kết quả đo](README.md#9-benchmark-và-kết-quả-đo). Giữ nguyên các file đo gốc khi thử lượt mới.

```powershell
docker compose -f docker-compose.bench.yml logs --tail=100 backend
docker compose -f docker-compose.bench.yml down
```

`down` giữ DB/file đo local. Chỉ dùng `down -v` khi chủ đích bỏ toàn bộ volume của môi trường đo và đã giữ những dữ liệu cần thiết; không dùng làm bước dừng thường lệ.

## 13. Xử lý sự cố

### 13.1. Docker hoặc cổng host

Nếu Docker chưa phản hồi, mở Docker Desktop và kiểm tra `docker version`. Nếu báo port already allocated, xác định đúng tiến trình/service đang dùng cổng trước khi đổi cấu hình.

```powershell
Get-NetTCPConnection -State Listen -LocalPort 80,443,8000,6379 -ErrorAction SilentlyContinue
```

Ví dụ đổi HTTPS host sang 8443 trong `.env`:

```dotenv
HTTPS_PORT=8443
```

Recreate `web`, truy cập `https://localhost:8443`; self-hosted public URL cần thêm `:8443` nếu đi qua Nginx đó. Cổng media LiveKit là cấu hình riêng.

### 13.2. Backend không khởi động, DB hoặc schema lỗi

```powershell
docker compose logs --tail=150 backend
```

- `ModuleNotFoundError: psycopg2`: đối chiếu URL driver với Psycopg 3, xem mục 2.2. Compose benchmark cũng có URL mặc định cần đối chiếu; có thể truyền `BENCH_BACKEND_DATABASE_URL` đúng driver/DB local cho môi trường đo.
- Lỗi authentication/SSL/connection: kiểm tra URL, password URL-encode, endpoint và quyền truy cập DB từ container.
- `column ... does not exist`: kiểm tra SQL startup migration và database thực tế, không reset volume để sửa Supabase.
- Lỗi Storage client/bucket: kiểm tra URL/key/tên bucket trước khi thử upload lại.

### 13.3. API 503, 429 hoặc tin queue chưa xuất hiện

| Dấu hiệu | Ý nghĩa và hướng kiểm tra |
|---|---|
| `unavailable` có database / readiness down | Health guard đang chặn; xem probe và kết nối DB |
| `upload_bulkhead_full`, `download_bulkhead_full` | Ngân sách attachment đầy; xem transfer còn chạy và mức đồng thời |
| Lý do Storage/LiveKit không khả dụng | Component tương ứng hoặc đường kết nối của nó |
| Queue đầy | Consumer không theo kịp hoặc đang lỗi; xem Redis/consumer |
| 429 | Rate limit, khác Bulkhead |
| HTTP 202 nhưng chưa có tin | Chỉ mới nhận job; xem persist, event/`message.failed` và log consumer |

Đọc body response và readiness trước khi tăng slot, pool hoặc worker. Tăng giới hạn không tự xử lý nguyên nhân component hỏng.

### 13.4. Gọi, file và frontend

| Hiện tượng | Kiểm tra |
|---|---|
| Không xin được SFU session | Membership/admission, call còn mở, credentials và LiveKit health |
| SFU signaling được nhưng không có media | Public URL, node IP, cổng ICE/media, firewall/NAT và chứng chỉ |
| DIRECT không có tiếng/hình | Camera/micro, `ICE_SERVERS`, TURN; không sửa bằng URL SFU |
| Chỉ thiết bị khác không vào được | Không dùng localhost; IP LAN, firewall, chứng chỉ và isolation Wi-Fi |
| File upload/download lỗi | Quyền phòng, bucket/key, Storage health, size và Bulkhead |
| Tunnel không tới origin | Chưa publish 8080 hoặc thiếu override khi recreate |
| Đổi `.env` chưa có hiệu lực | Recreate, kiểm tra biến shell/Compose ghi đè |
| Giao diện cũ | Ctrl+F5; Network/Console, CDN |

## 14. Checklist trước khi trình bày

- [ ] Docker đang chạy, đúng Compose/override và đúng deployment LiveKit.
- [ ] `docker compose ps` không có service cần thiết bị dừng/lỗi.
- [ ] Đã xem chi tiết readiness, không chỉ dựa vào `/health`.
- [ ] URL ứng dụng và URL SFU public tới được từ mọi thiết bị tham gia.
- [ ] Chứng chỉ/secure context, camera/micro và CDN hoạt động.
- [ ] Ít nhất hai tài khoản gửi/nhận tin, attachment thành công.
- [ ] Thử DIRECT và GROUP với đúng mạng và thiết bị sẽ sử dụng.
- [ ] Nếu có benchmark, giữ cấu hình worker, pool, Bulkhead, cache/queue, generator, DB và media cùng kết quả.
- [ ] Không đưa secret/token hoặc file dữ liệu sinh vào nội dung trình bày/Git.
