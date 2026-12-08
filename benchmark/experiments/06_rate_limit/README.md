# Báo cáo kỹ thuật: Rate Limiting 2 tầng

## 1. Vấn đề và kiến trúc giải pháp

### 1.1. Rủi ro trước khi áp dụng

Trong Pha 1, các API chưa có kiểm soát tần suất phù hợp cho các hành vi lạm dụng tài nguyên:

- **Spam tin nhắn:** Gửi dồn dập làm tăng ghi vào PostgreSQL/Supabase, tăng tải truy vấn và có thể làm nghẽn database.
- **Spam upload:** Tải nhiều tệp lớn làm tiêu thụ băng thông, storage và tài nguyên xử lý upload.
- **Brute-force đăng nhập:** Thử mật khẩu liên tục vào API xác thực nhằm dò tài khoản.

Giải pháp chia trách nhiệm theo hai phạm vi: Nginx chặn request xác thực theo IP trước khi tới ứng dụng; FastAPI chặn chat và upload theo danh tính người dùng đã xác thực.

### 1.2. Hai tầng giới hạn

**Tầng 1 — Nginx Edge Layer, theo IP:** `deploy/nginx/nginx.conf` khai báo `limit_req_zone $binary_remote_addr zone=auth_limit:10m rate=10r/m;`. Các location `/api/auth/login`, `/api/auth/register` và `/api/auth/google` dùng `limit_req zone=auth_limit burst=20 nodelay` và trả mã `429` khi vượt ngưỡng. Cấu hình có ở cả cổng TLS `443` và cổng tunnel `8080`. `nodelay` cho phép xử lý ngay các request trong burst thay vì xếp hàng; đây không phải giới hạn theo tài khoản.

**Tầng 2 — FastAPI Pure ASGI Middleware + Redis, theo `user_id`:** `RateLimitMiddleware` chỉ kiểm tra các request `POST` đã có `scope["state"]["user_id"]` và khớp route cụ thể. Chat có giới hạn mặc định `60` tin trong cửa sổ `60` giây, dùng key `rl:msg:<uid>`. Upload có ngân sách mặc định `50 MiB` trong `300` giây (`50 × 1024 × 1024` byte), dùng key `rl:upload:<uid>`. Request upload riêng lẻ còn bị giới hạn ở `30 MiB` (`30 × 1024 × 1024` byte) trong middleware; Nginx cũng đặt `client_max_body_size 30m`.

```mermaid
flowchart TD
    C[Client] --> N[Nginx Edge]
    N -->|POST Auth: 10r/m, burst=20, nodelay| A{Auth IP limit}
    A -->|Vượt ngưỡng| R1[429 từ Nginx]
    A -->|Cho qua| F[FastAPI]
    F --> AU[AuthenticationMiddleware: xác thực JWT, gắn user_id]
    AU --> RL[RateLimitMiddleware: Pure ASGI]
    RL -->|Chat: rl:msg:<uid>, 60 / 60s| RC[(Redis: Lua nguyên tử)]
    RL -->|Upload: rl:upload:<uid>, 50 MiB / 300s| RC
    RC -->|Vượt hạn mức| R2[429 + Retry-After]
    RC -->|Cho phép hoặc fail-open| API[Router / xử lý upload]
```

### 1.3. Luồng request và nhận dạng

Ở runtime, `AuthenticationMiddleware` giải mã JWT và đặt `user_id` vào `request.state`; Starlette chia sẻ state này qua ASGI scope. Mặc dù `main.py` gọi `add_middleware(RateLimitMiddleware, ...)` trước dòng đăng ký `AuthenticationMiddleware`, thứ tự middleware thực thi được xếp để xác thực chạy trước Rate Limit; comment trong `main.py` cũng mô tả Rate Limit chạy ngay sau xác thực. Vì vậy middleware giới hạn chỉ có định danh người dùng hợp lệ để tạo key Redis. Các route login không yêu cầu đăng nhập vẫn được bảo vệ ở Nginx theo IP.

## 2. Cài đặt kỹ thuật và các cải tiến

### 2.1. Các tệp liên quan

| Tệp | Trách nhiệm |
| :--- | :--- |
| `deploy/nginx/nginx.conf` | Tầng 1: vùng đếm IP, giới hạn các endpoint Auth trên cổng `443` và `8080`. |
| `backend/app/config.py` | Khai báo `RATE_LIMIT_MSG_PER_MINUTE=60` và `RATE_LIMIT_UPLOAD_MB_PER_5M=50.0`. |
| `backend/app/api/middlewares/rate_limit_middleware.py` | Tầng 2: khớp route, đếm Redis/Lua, kiểm tra upload và fail-open. |
| `backend/app/main.py` | Cấu hình `RateLimitMiddleware` cùng các giá trị từ `settings`; đặt sau xác thực ở thứ tự thực thi. |
| `benchmark/experiments/06_rate_limit/test_rate_limit.py` | Ba kịch bản cơ bản: spam chat, upload và login qua Nginx. |
| `benchmark/experiments/06_rate_limit/test_multiworker_limit.py` | Chín kịch bản kiểm tra đa worker, TTL, upload đồng thời, chunked và tùy chọn Redis down. |

### 2.2. Bộ đếm phân tán cho nhiều worker

Bộ đếm trong RAM của từng tiến trình không thể áp hạn mức toàn cục: với bốn worker, user có thể đạt gần `60 × 4 = 240` tin/phút nếu các request được chia đều. Middleware dùng Redis chung cho mọi worker, key được phân vùng theo user (`rl:msg:<uid>`, `rl:upload:<uid>`), còn benchmark cấu hình Redis DB `1` (`redis://redis:6379/1`) để tách khỏi dữ liệu khác. Cách này giữ một ngân sách dùng chung thay vì một ngân sách riêng trên từng tiến trình.

### 2.3. Lua nguyên tử và tự khôi phục TTL

`_CHAT_LUA` gộp `INCR`, kiểm tra `TTL` và `EXPIRE` vào một lần thực thi nguyên tử trên Redis. Script đặt TTL cửa sổ `60` giây khi key mới được tạo, và nếu thấy key tồn tại nhưng không còn hạn (`TTL < 0`) thì gắn lại TTL để tránh bộ đếm chat bị giữ vĩnh viễn. Middleware trả `429` khi bộ đếm vượt `max_msg`.

`_UPLOAD_LUA` đọc tổng byte hiện tại, so sánh `cur + add` với hạn mức rồi chỉ `INCRBY` nếu còn trong ngân sách; thao tác kiểm tra-và-cộng diễn ra nguyên tử nên các upload đồng thời không thể cùng vượt qua bằng cách cùng đọc một giá trị cũ. Khi key upload thiếu TTL, script gắn lại cửa sổ `300` giây, cả khi request vượt hạn mức lẫn khi được cộng. Đơn vị lưu là số nguyên byte, không cộng dồn số thực MB. Cả hai loại từ chối có thể kèm `Retry-After` theo TTL còn lại.

### 2.4. Upload chunked và giới hạn bộ nhớ

Khi không có `Content-Length` (ví dụ `Transfer-Encoding: chunked`), middleware đọc từng thông điệp ASGI, cộng dồn `len(body)` theo byte và kiểm tra ngay hai ngưỡng: kích thước một request (`30 MiB`, trả `413`) và hạn mức còn lại của user (`50 MiB/300 giây`, trả `429`). Khi vượt ngưỡng, nó ngừng đọc và từ chối thay vì tiếp tục nhận toàn bộ body. Nếu hợp lệ, các chunk đã đọc được giữ lại và `_replay` phát chúng cho router để body không bị mất.

Do `_replay` lưu các chunk hợp lệ trước khi chuyển cho router, đây là kiểm tra sớm có giới hạn chứ không phải streaming xuyên suốt với bộ nhớ bằng không: request chunked được chấp nhận có thể giữ tối đa xấp xỉ ngưỡng request cùng multipart overhead trong RAM. Tệp có `Content-Length` lớn hơn ngưỡng bị từ chối trước khi gọi router; nếu kích thước cho trước hợp lệ, middleware đặt trước byte quota bằng script nguyên tử.

### 2.5. Khớp route chính xác và độ bền khi Redis lỗi

Chỉ các đường dẫn khớp đầy đủ `^/api/rooms/\d+/messages/?$` và `^/api/rooms/\d+/messages/upload/?$` mới chịu giới hạn. Regex tránh bắt nhầm route có chuỗi tương tự, như reaction. Đây là bộ lọc cho `POST`; các method khác được chuyển tiếp không qua bộ đếm.

Redis client có `socket_timeout=0.5` và `socket_connect_timeout=0.5` giây. Khi thao tác Redis lỗi, `_failed` mở circuit trong `BREAK_SECONDS=5.0`; trong thời gian đó middleware cho request đi qua (fail-open) thay vì để sự cố Redis chặn toàn bộ chat/upload. Đây là lựa chọn ưu tiên tính sẵn sàng; trong khoảng lỗi, rate limit không được đảm bảo. Mã nguồn hiện thực cơ chế này, nhưng kết quả benchmark hiện có không xác nhận runtime cho tình huống Redis down (T6 được bỏ qua).

## 3. Môi trường và kết quả kiểm thử

### 3.1. Lệnh chạy

Môi trường benchmark dùng PostgreSQL local, Redis DB `1`, storage local và backend gọi trực tiếp tại cổng `8001`; không có Nginx trong compose benchmark. Khởi động bốn worker bằng:

```bash
BENCH_WORKERS=4 docker compose -f docker-compose.bench.yml up -d --build --force-recreate
```

Chạy bộ đa worker với tên container theo `docker-compose.bench.yml`:

```bash
python benchmark/experiments/06_rate_limit/test_multiworker_limit.py \
  --base-url http://localhost:8001 \
  --redis-container teamchat_bench_redis \
  --backend-container teamchat_bench_backend \
  --out benchmark/experiments/06_rate_limit/results/multiworker_limit.json
```

Để chạy thêm tình huống Redis down, cần chủ động thêm `--with-redis-down`; script sẽ dừng và bật lại container Redis. Ba ca cơ bản trong `test_rate_limit.py` dùng backend tại `http://localhost:8000` và Nginx TLS tại `https://localhost`, nên phải chạy trong môi trường có các endpoint đó; bộ compose benchmark tách biệt không cung cấp Nginx.

```bash
python benchmark/experiments/06_rate_limit/test_rate_limit.py
```

### 3.2. Tổng hợp 12 kịch bản

Ba ca cơ bản dưới đây phản ánh kết quả đã ghi trong báo cáo hiện có; script cơ bản không xuất JSON riêng. Chín ca nâng cao được đối chiếu trực tiếp với `results/multiworker_limit.json`, tạo lúc `2026-12-04T08:02:40+00:00`. JSON xác nhận `workers_detected=4`, `limit=60`, `upload_limit_mb=50.0`, `file_mb=15.0`, Redis container `teamchat_bench_redis`; tổng cộng 8 PASS và 1 SKIP.

| Mã | Kịch bản / điều kiện | Kết quả thực tế đã ghi | Trạng thái |
| :--- | :--- | :--- | :--- |
| TC1 | Gửi 70 tin nhắn trong khoảng 3 giây qua backend; giới hạn 60/phút. | 60 thành công, 10 bị `429` (báo cáo cơ bản hiện có). | Đạt theo báo cáo cơ bản |
| TC2 | Gửi tuần tự 4 tệp 15 MB với cùng user; quota 50 MiB/5 phút. | 3 tệp qua, 1 tệp bị `429` (báo cáo cơ bản hiện có). | Đạt theo báo cáo cơ bản |
| TC3 | Gửi 40 lần login sai từ cùng IP qua Nginx. | Nginx bắt đầu trả `429` từ request thứ 22 (báo cáo cơ bản hiện có). | Đạt theo báo cáo cơ bản |
| T1 | Bốn worker; gửi đồng thời 100 tin (60 giới hạn + 40). | Lọt qua giới hạn đúng `60/100`; chặn 40, lỗi mạng 0. | PASS |
| T1b | Kiểm tra header khi chat bị giới hạn. | 40 phản hồi `429`; mẫu `Retry-After` là `60` giây. | PASS |
| T2 | Kiểm tra TTL và tổng bộ đếm sau T1. | `TTL=60s`; bộ đếm `100`. | PASS |
| T3 | Xóa TTL bằng `PERSIST`, sau đó gửi request khi vẫn vượt hạn mức. | Trả `429`; key được gắn lại `TTL=60s`, không còn TTL `-1`. | PASS |
| T3b | Cho key hết hạn sau 3 giây rồi gửi lại. | Sau khi đợi 4 giây, request trả `201`, không còn bị `429`. | PASS |
| T4 | Sáu upload đồng thời, mỗi tệp `15.0 MiB`. | Đúng `3/6` được chấp nhận: `[201, 201, 201, 429, 429, 429]`. | PASS |
| T5a | Upload multipart chunked hợp lệ, không có `Content-Length`. | Router trả `201`; Redis đếm chính xác `5.243.061` byte (5,243,061). | PASS |
| T5b | Gửi multipart chunked chứa tệp 45 MiB, vượt trần request 30 MiB. | Trả `413` sau `0.0s`, thay vì nhận hết body rồi mới kiểm tra. | PASS |
| T6 | Dừng Redis và gửi tin để xác nhận fail-open (`--with-redis-down`). | **SKIP**; kết quả JSON ghi rõ tùy chọn `--with-redis-down` không được bật. Chưa có số liệu đo runtime cho ca này. | SKIP |

**Lưu ý diễn giải:** T1/T4 cùng với T5a/T5b có số đo chi tiết trong JSON. Các giá trị TC1–TC3 là kết quả được ghi trong báo cáo cơ bản hiện hữu, không có bản ghi JSON đi kèm trong thư mục kết quả. T6 chỉ có implementation và tiêu chí trong script, không được xem là ca đã xác minh thành công.

## 4. Đánh giá tác động và hạn chế

### 4.1. Tác động

- **Bảo mật:** Giảm brute-force trên các route Auth theo IP và hạn chế lạm dụng gửi tin/tải tệp theo user đã xác thực.
- **Ổn định:** Redis dùng chung giữ quota nhất quán giữa worker; Lua loại bỏ race giữa kiểm tra và cập nhật quota upload. Chặn sớm chunked quá ngưỡng giảm lượng dữ liệu không cần tiếp tục đọc/xử lý.
- **Băng thông và storage:** Request bị chặn ở edge hoặc middleware không tiếp tục tới phần xử lý nghiệp vụ, hạn chế chi phí tài nguyên do spam.
- **Hiệu năng ứng dụng:** Middleware tầng hai viết theo Pure ASGI, không dựng `Request`/`BaseHTTPMiddleware` cho mọi request; các request không phải HTTP `POST`, không khớp route hoặc chưa có `user_id` được chuyển tiếp. Redis có timeout ngắn để tránh treo lâu khi backend phụ trợ lỗi.

### 4.2. Hạn chế và lưu ý vận hành

- **Fixed Window:** Bộ đếm chat/upload dùng cửa sổ cố định theo TTL của key, không phải token bucket hay sliding window. User có thể gửi gần toàn bộ quota sát cuối cửa sổ rồi tiếp tục gần toàn bộ quota ngay sau khi cửa sổ hết hạn (hiệu ứng biên cửa sổ).
- **Địa chỉ IP sau proxy/tunnel:** `limit_req_zone` dùng `$binary_remote_addr`. Nếu Nginx nhận kết nối từ một reverse proxy/tunnel mà chưa cấu hình `real_ip`/trusted proxy phù hợp, nhiều người dùng có thể bị tính chung IP của proxy; cấu hình hiện tại cần đánh giá theo topology triển khai.
- **Bộ nhớ upload chunked:** Chunked body hợp lệ được giữ trong `chunks` đến khi kiểm tra xong rồi mới phát lại bằng `_replay`; mức dùng bộ nhớ bị chặn bởi trần request, nhưng nhiều upload đồng thời vẫn tạo áp lực RAM. Muốn streaming xuyên suốt cần chuyển cơ chế kiểm tra/forward body sang một thiết kế stream có backpressure.
- **Fail-open:** Khi Redis lỗi hoặc circuit đang mở, request hợp lệ được cho qua nên quota không được thực thi trong thời gian đó. Đây là đánh đổi availability/security và cần giám sát Redis, log cảnh báo, cũng như đánh giá yêu cầu fail-closed nếu chính sách sản phẩm đòi hỏi.
- **Bằng chứng kiểm thử:** T6 bị SKIP trong JSON hiện tại; cần chạy lại với `--with-redis-down` trên môi trường benchmark phù hợp trước khi kết luận fail-open đã được kiểm chứng thực nghiệm.