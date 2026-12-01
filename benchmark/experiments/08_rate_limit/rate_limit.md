# Cải tiến: Rate Limiting (Giới hạn tần suất Request)

## 1. Vấn đề (Problem)
Trong Pha 1, hệ thống chưa có cơ chế bảo vệ chống lại các cuộc tấn công từ chối dịch vụ (DDoS) hoặc hành vi spam. 
- **Spam tin nhắn:** Một user có thể gửi hàng nghìn tin nhắn trong 1 giây, làm phình to Database (Supabase) và gây nghẽn cổ chai tài nguyên.
- **Spam Upload:** Một user có thể liên tục upload các file dung lượng lớn, làm cạn kiệt băng thông và bộ nhớ lưu trữ (Storage).
- **Brute-force Login:** Kẻ tấn công có thể thử hàng loạt mật khẩu vào endpoint đăng nhập để dò tìm tài khoản.

## 2. Giải pháp (Solution)
Triển khai cơ chế **Rate Limiting 2 tầng** (2-tier):

### Tầng 1: Nginx (Edge Layer - Chặn theo IP)
- **Mục tiêu:** Chặn đứng các cuộc tấn công Brute-force Login từ bên ngoài trước khi chúng chạm tới Backend.
- **Kỹ thuật:** Sử dụng module `limit_req_zone` của Nginx.
- **Cấu hình:** Giới hạn 10 request/phút cho mỗi IP, cho phép bung tối đa 20 request (`burst=20`). Trả về mã `429 Too Many Requests` nếu vượt ngưỡng.
- **Phạm vi:** Áp dụng cho các route `/api/auth/login`, `/api/auth/register`, `/api/auth/google`.

### Tầng 2: FastAPI Middleware (Application Layer - Chặn theo UserID)
- **Mục tiêu:** Kiểm soát hành vi của từng User đã đăng nhập, tránh việc họ lạm dụng tài nguyên hệ thống.
- **Kỹ thuật:** Viết **Pure ASGI Middleware** (tối ưu hơn `BaseHTTPMiddleware` của Starlette), sử dụng **Redis** làm bộ đếm trung tâm (Distributed Counter).
- **Cấu hình (trong `config.py`):**
  - Chat: Tối đa `60 tin nhắn / 1 phút`.
  - Upload: Tối đa `50 MB / 5 phút`.

## 3. Kiến trúc triển khai (Architecture)

### 3.1. Vị trí các file thay đổi
| File | Vai trò |
| :--- | :--- |
| `deploy/nginx/nginx.conf` | Cấu hình chặn IP ở tầng Nginx (Tầng 1). |
| `backend/app/config.py` | Thêm các biến môi trường cấu hình ngưỡng Rate Limit. |
| `backend/app/api/middlewares/rate_limit_middleware.py` | Chứa logic đếm bằng Redis (Tầng 2). |
| `backend/app/main.py` | Đăng ký Middleware (đảm bảo chạy sau `AuthenticationMiddleware`). |
| `benchmark/experiments/08_rate_limit/test_rate_limit.py` | Kịch bản test tự động. |

### 3.2. Luồng hoạt động (Workflow)
1. **Nginx** nhận request. Nếu là API Auth và IP vi phạm -> Trả về `429` ngay lập tức.
2. Request lọt qua Nginx tới **FastAPI**.
3. `AuthenticationMiddleware` giải mã JWT, lấy `user_id` và gắn vào `request.state`.
4. `RateLimitMiddleware` can thiệp:
   - Nếu là **Chat**: Dùng lệnh `INCR` của Redis để đếm số request trong 60s. Nếu > 60 -> Trả về `429`.
   - Nếu là **Upload**: Đọc dung lượng file (hỗ trợ cả `Content-Length` và `Transfer-Encoding: chunked`), dùng lệnh `INCRBYFLOAT` cộng dồn dung lượng trong 5 phút. Nếu > 50MB -> Trả về `429`.

### 3.3. Tại sao phải dùng Redis? (Distributed Counters)
Nếu dùng biến trong bộ nhớ (RAM) của Python (`dict`), khi chạy **nhiều worker** (ví dụ 4 workers), mỗi worker sẽ đếm riêng lẻ. User có thể spam 4 lần giới hạn (60 x 4 = 240 tin) bằng cách gửi request rải đều qua các worker. Nhờ có **Redis**, bộ đếm được chia sẻ chung (Global) giữa tất cả các worker, đảm bảo tính chính xác tuyệt đối.

## 4. Kết quả kiểm thử (Benchmark / Test Cases)
Sử dụng script `test_rate_limit.py` để kiểm chứng:

| Kịch bản | Hành động | Kết quả mong đợi | Kết quả thực tế | Trạng thái |
| :--- | :--- | :--- | :--- | :--- |
| **Spam Chat** | Gửi 70 tin nhắn trong 3 giây | 60 thành công (201), 10 bị chặn (429) | 60/10 | ✅ ĐẠT |
| **Spam Upload** | Upload 4 file (15MB/file) | 3 file đầu qua, file thứ 4 bị chặn | 3 qua, 1 chặn | ✅ ĐẠT |
| **Spam Login** | Gửi 40 request login sai từ 1 IP | IP bị Nginx chặn (429) | Chặn từ request thứ 22 | ✅ ĐẠT |

## 5. Đánh giá tác động (Impact)
- **Bảo mật (Security):** Ngăn chặn hiệu quả các cuộc tấn công Brute-force và Spam.
- **Độ ổn định (Availability):** Bảo vệ Database và Storage không bị quá tải bởi các request rác, giúp hệ thống duy trì trạng thái ổn định.
- **Chi phí (Cost):** Tránh việc phát sinh chi phí không đáng có do lạm dụng băng thông của Supabase.
- **Hạn chế:** Việc đọc Body của file upload để đếm dung lượng thực tế (để chống lại `chunked encoding`) sẽ tốn thêm một chút RAM của Backend trong lúc xử lý.