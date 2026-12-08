# 11. File Storage, UoW và Bulkhead

Attachment và avatar dùng cùng port [IFileStorage](../backend/app/domain/interfaces/file_storage.py). Adapter được chọn tại [dependencies.py](../backend/app/api/dependencies.py): `STORAGE_BACKEND=local` dùng filesystem, các cấu hình khác theo nhánh hiện tại dùng SupabaseFileStorage.

## Hai adapter và nơi lưu

| Môi trường | Adapter | Nơi lưu |
|---|---|---|
| Ứng dụng Compose mặc định | [SupabaseFileStorage](../backend/app/infra/storage/supabase_storage.py) | Bucket Supabase |
| Benchmark mặc định | [LocalFileStorage](../backend/app/infra/storage/local_storage.py) | `/app/uploads`, volume bench_uploads |

Compose ứng dụng không có named volume `uploads`. Backend vẫn tạo thư mục UPLOAD_DIR nhưng không vì thế mà attachment ứng dụng đang lưu local. Tên object/file là UUID + extension giới hạn; tên gốc lưu trong metadata. UUID giảm rủi ro trùng/đường dẫn nhưng không thay thế kiểm tra nội dung.

`_safe_path()` thuộc LocalFileStorage; không phải hàm của Supabase adapter. Không mô tả mọi adapter đều dùng cùng cơ chế filesystem. Avatar Google có thể là URL từ provider trong user record, không phải object đã import vào bucket.

## Upload attachment

Nguồn: [messages router](../backend/app/api/routers/messages.py), [MessageService](../backend/app/services/message_service.py).

```text
POST upload
 → Auth / Bulkhead / RateLimit / multipart
 → Kiểm tra quyền trong transaction đọc ngắn, đóng
 → Storage.save
 → UoW mới: kiểm tra lại quyền
 → Attachment + FILE message
 → Commit
 → Event và response 201
```

UoW sở hữu session riêng và repository flush; metadata attachment/message cùng transaction. Không giữ transaction ghi DB qua toàn bộ I/O Storage. Nếu tạo entity hoặc ghi metadata lỗi, service thử xóa object vừa lưu. Cleanup là best-effort; Storage và DB không có distributed commit, không bảo đảm mọi lỗi đều dọn object thành công.

## Giới hạn và RAM

| Lớp | Hành vi |
|---|---|
| Nginx | Request body 30m |
| RateLimitMiddleware | Counter upload theo user và giới hạn request theo middleware |
| Attachment entity | 25 MiB |
| Avatar service | 5 MiB, MIME JPEG/PNG/GIF/WEBP |

Adapter Supabase hiện `read()` toàn bộ upload rồi gửi bytes; download tải bytes và bọc BytesIO. Object có thể được lưu trước khi entity kiểm tra size, sau đó service thử dọn nếu không hợp lệ. Không khẳng định có streaming end-to-end hoặc direct-to-storage. Truy cập backend trực tiếp bỏ qua giới hạn Nginx, dù middleware/entity vẫn có phạm vi riêng.

## Download và cleanup

GET attachment xác minh metadata/quyền phòng, kiểm tra object tồn tại, mở stream và trả [AttachmentStreamingResponse](../backend/app/api/routers/messages.py). Response sở hữu stream và đóng trong finally, cleanup được shield khi disconnect. Header Content-Disposition là inline cho media theo kind, attachment cho file khác.

Frontend fetch bằng Bearer token và tạo Blob URL để render/download. GET avatar công khai dùng luồng response riêng, không có cùng ngân sách Bulkhead/response class chỉ vì cũng là file. Không suy mọi đường stream đều đã có lifecycle cleanup giống attachment.

## Admission Bulkhead

[FileBulkheadMiddleware](../backend/app/api/middlewares/file_bulkhead_middleware.py) bảo vệ đúng:

- POST `/api/rooms/{id}/messages/upload`
- GET `/api/attachments/{id}`

Hai loại dùng chung 16 slot mỗi worker. Đầy trả 503, `Retry-After`, code upload/download_bulkhead_full; không có hàng chờ vô hạn. Middleware nằm sau auth/fail-fast nhưng trước rate-limit buffering và multipart parsing.

Slot gắn với task phía trong, chỉ nhả khi task hoàn tất, kể cả cleanup. Chờ request dùng shield để cancellation của HTTP waiter không làm ngân sách tưởng thread/stream đã dừng. Mỗi process có bộ đếm riêng; N worker có trần lý thuyết N × slot, không phải limiter phân tán.

Bulkhead không bao gồm avatar, không tạo executor hoặc băng thông riêng và không giảm RAM mỗi file. Đổi `.env` ứng dụng có tác dụng khi recreate; benchmark phải truyền environment qua override do Compose benchmark chưa ánh xạ các biến file này từ host.

## Xóa object và dữ liệu DB

| Thao tác | Hành vi |
|---|---|
| Đổi avatar | Service thử xóa ảnh cũ theo adapter |
| Upload attachment nhưng metadata lỗi | Service thử cleanup object mới |
| Soft-delete tin | Không tự xóa object |
| Xóa phòng/cascade DB | Không có hook bảo đảm dọn toàn bộ object Storage |

Không hướng dẫn xóa volume uploads để reset file ứng dụng: file đang trên Supabase. Backup/cleanup cần phối hợp object với metadata DB. Hiện không có tác vụ dọn orphan tổng quát hoặc virus scanning/content sniffing độc lập trong luồng đã đọc.

Xem [database](05-database.md), [security](13-security.md), [RUN_GUIDE](../RUN_GUIDE.md), [kết quả Bulkhead](../benchmark/experiments/10_file_bulkhead/results/report_summary.md).
