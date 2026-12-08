# Báo cáo File Bulkhead 16 slot tại tải 16 yêu cầu file/giây

Báo cáo đánh giá File Bulkhead với giới hạn **16 slot chung cho upload/download trên mỗi worker**, tại tải **16 yêu cầu file/giây**. Đối chiếu hai trạng thái trên cùng source và tài nguyên: **tắt Bulkhead** và **bật Bulkhead với 16 slot**. Nguồn số liệu: [Tắt Bulkhead](before_bulkhead.json) và [Bật Bulkhead — 16 slot](after_bulkhead.json). Trong các bảng, cặp số được trình bày theo thứ tự **tắt → bật**.

## 1. Cải thiện quan sát được

- Khi storage chậm, chat p95 giảm từ **6.792–10.891 ms xuống 39–44 ms** sau khi bật Bulkhead. Trong 300 yêu cầu chat của mỗi pha tải file, số lỗi giảm từ **1/146/89** ở upload/download/hỗn hợp xuống **0** ở cả ba kịch bản.
- Download chậm hoàn tất **320/960** yêu cầu thay vì **93/960**; upload/download chậm hoàn tất **320/960** thay vì **194/960**. Khi bật Bulkhead, không còn công việc file tồn đọng ở cuối lượt; khi tắt, download và hỗn hợp chậm vẫn còn request và stream chưa kết thúc.
- RSS server gộp đỉnh ở các kịch bản chậm giảm khoảng **50,0–66,7%**. CPU không giảm ở mọi kịch bản; lợi ích chính là giới hạn lượng công việc file và duy trì chat.
- Đánh đổi: mỗi kịch bản chậm khi bật Bulkhead chỉ hoàn tất **320/960** yêu cầu file và trả **640 phản hồi 503 Bulkhead**, tương đương **66,67%**. Upload chậm hoàn tất ít file hơn khi tắt Bulkhead (**320 so với 357**), dù chat phản hồi nhanh hơn.

## 2. Môi trường và cách đo

| Thành phần | Cấu hình |
|---|---|
| Máy đo | Kaggle/Linux; CPU hiệu dụng 4 lõi logic; RAM hiệu dụng 30 GiB |
| Ngân sách server | 2 CPU dùng chung cho backend, PostgreSQL và Redis |
| Nguồn tạo tải | 2 CPU riêng, giữ nguyên giữa hai trạng thái |
| Backend | 1 worker; DB pool 20, overflow 30 |
| Tắt / bật Bulkhead | Cùng snapshot source; `FILE_BULKHEAD_ENABLED=false` / `true`; cùng `FILE_BULKHEAD_MAX_CONCURRENT=16` |
| Chat | 50 client giữ WebSocket vào cùng phòng; tổng 5 API gửi text/giây, luân phiên người gửi |
| Tải file | Tổng 16 request/giây, mỗi file 1 MiB; giữ lịch gửi độc lập với thời gian phản hồi, không retry |
| Tải hỗn hợp | 50% upload và 50% download: mỗi loại 8 request/giây, dùng chung ngân sách file |
| Storage chậm | Thêm khoảng 3 giây chờ trong thao tác save hoặc phân bổ vào read chunks của local storage; không làm chậm DB |
| Các pha | Warmup 10 giây → chat baseline 30 giây → chat kèm file 60 giây → ngừng file mới, giữ chat 30 giây → drain 10 giây |
| Số lần lặp | 1 cho mỗi trạng thái ở mỗi kịch bản |
| Thành phần giữ nguyên | Health guards bật, Redis Pub/Sub/cache bật, Message Queue tắt; rate limit đặt cao giống nhau để không ràng buộc tải đo |
| Dữ liệu và storage | PostgreSQL, Redis và lưu file local riêng; không dùng Supabase |

Mỗi pha tải file có mục tiêu **300 yêu cầu text và 960 yêu cầu file**. 16 request/giây là tốc độ gửi file, không phải số người dùng hoặc số request đồng thời. Ở cả hai trạng thái, các pha tải file gửi đủ mục tiêu và không ghi nhận nguồn tải bỏ lịch.

## 3. Chat và giao nhận WebSocket

| Kịch bản | Chat p95 tắt → bật (ms) | Chat lỗi tắt → bật, trên 300 yêu cầu | WS nhận trong 1 giây tắt → bật |
|---|---:|---:|---:|
| Upload/download bình thường | 44,01 → 53,13 | 0 → 0 | 100,00% → 100,00% |
| Upload chậm | 6791,82 → 44,46 | 1 → 0 | 33,44% → 100,00% |
| Download chậm | 10840,59 → 38,62 | 146 → 0 | 29,22% → 100,00% |
| Upload/download chậm | 10891,16 → 40,42 | 89 → 0 | 43,60% → 100,00% |

Chat p95 tính cả request lỗi và timeout. WS chỉ đối chiếu ID tin nhắn text có phản hồi HTTP 201 hợp lệ; kỳ vọng bằng số tin thành công × 50 người nhận. Độ trễ WS tính từ lúc bắt đầu gửi HTTP đến lần nhận đầu tiên của từng người. Tất cả lượt nhận dự kiến đều được ghi nhận, không thiếu hoặc trùng; điều này không có nghĩa những yêu cầu HTTP thất bại cũng đã gửi thành công.

Khi tắt Bulkhead, upload chậm có một lỗi `ServerDisconnectedError`; download chậm có 142 timeout và 4 HTTP 500; hỗn hợp chậm có 89 timeout. Khi bật Bulkhead, cả bốn pha tải file đều có 300/300 yêu cầu text thành công, nhận đủ 15.000/15.000 lượt WS và 100% nhận trong 1 giây.

Khi storage bình thường, cả hai trạng thái đều giữ chat p95 dưới 54 ms; trạng thái bật Bulkhead ghi nhận p95 cao hơn trạng thái tắt trong case này. Với một lần lặp, không quy toàn bộ chênh lệch nhỏ cho riêng chi phí Bulkhead.

## 4. File thành công và yêu cầu bị từ chối

| Kịch bản | File hoàn tất tắt → bật, trên 960 yêu cầu | Timeout khi tắt | HTTP 500 file khi tắt | 503 khi bật Bulkhead | Goodput tắt → bật (MiB/s) | File p95 thành công tắt → bật (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Upload/download bình thường | 960 → 960 | 0 | 0 | 0 | 16,00 → 16,00 | 53,76 → 57,89 |
| Upload chậm | 357 → 320 | 603 | 0 | 640 | 5,95 → 5,07 | 10044,75 → 3056,28 |
| Download chậm | 93 → 320 | 865 | 2 | 640 | 1,55 → 5,07 | 6817,75 → 3052,36 |
| Upload/download chậm | 194 → 320 | 766 | 0 | 640 | 3,23 → 5,07 | 8591,17 → 3056,86 |

Số hoàn tất được nhóm theo thời điểm bắt đầu request trong pha 60 giây, có thể hoàn tất trong pha phục hồi/drain. Goodput chỉ tính byte thành công hoàn tất trong chính cửa sổ 60 giây. Ở ba kịch bản chậm khi bật Bulkhead, 320 yêu cầu hoàn tất gồm 304 hoàn tất trong cửa sổ và 16 hoàn tất muộn; vì vậy goodput là 304 MiB / 60 giây = **5,07 MiB/s**, không phải 320/60.

File chỉ được tính thành công khi phản hồi và dữ liệu hợp lệ; download phải đọc đủ byte và khớp SHA-256. Nhận header HTTP 200 nhưng timeout khi đọc body không được tính là tải file thành công. Upload được kiểm tra metadata và đối chiếu file local với DB sau các pha đo. Không ghi nhận sai byte/hash ở các file đã đối chiếu.

Ở tải hỗn hợp chậm, khi tắt Bulkhead có **110/480 upload và 84/480 download** hoàn tất. Khi bật Bulkhead có **162/480 upload và 158/480 download** hoàn tất; lần lượt 318 và 322 yêu cầu nhận 503. Hai loại dùng chung ngân sách 16 slot.

Các phản hồi 503 khi bật Bulkhead khớp `upload_bulkhead_full` hoặc `download_bulkhead_full`; không ghi nhận file timeout hoặc HTTP 500 khi bật Bulkhead. Đây là từ chối tải có chủ đích, vẫn là yêu cầu chưa được phục vụ thành công, không được cộng vào goodput hoặc dùng phản hồi nhanh để kết luận tốc độ file tăng.

## 5. Tài nguyên và tồn đọng

| Kịch bản | CPU server TB tắt → bật (lõi) | RSS server gộp đỉnh tắt → bật (MiB) | Giảm RSS gộp | AnyIO token dùng đồng thời cao nhất tắt → bật |
|---|---:|---:|---:|---:|
| Upload/download bình thường | 0,557 → 0,589 | 390,06 → 360,16 | 7,67% | 2 → 1 |
| Upload chậm | 0,590 → 0,323 | 999,27 → 391,09 | 60,86% | 40 → 17 |
| Download chậm | 0,246 → 0,266 | 1487,68 → 744,15 | 49,98% | 40 → 16 |
| Upload/download chậm | 0,342 → 0,310 | 1789,95 → 595,36 | 66,74% | 40 → 17 |

CPU server là tổng backend, PostgreSQL và Redis, không gồm nguồn tải; 1 lõi tương đương 100% CPU của một lõi logic. RSS server gộp được cộng tại cùng thời điểm, có thể đếm trùng trang nhớ dùng chung; không phải RAM được cấp riêng. CPU download khi bật Bulkhead tăng nhẹ trong khi số file hoàn tất tăng; không kết luận Bulkhead luôn giảm CPU.

Ở download và hỗn hợp chậm khi tắt Bulkhead, AnyIO đạt 40/40 token, PostgreSQL ghi nhận tối đa 52 kết nối (gồm kết nối quan sát/probe) và 50 phiên idle trong transaction. Khi bật Bulkhead, số liệu tương ứng tối đa 20/13 kết nối và 17/10 phiên idle trong transaction. Những dấu hiệu này phù hợp với việc nhiều request/stream giữ tài nguyên và kéo dài chờ đợi; số liệu tổng hợp chưa xác định chính xác từng điểm chờ hoặc chứng minh một deadlock cụ thể.

| Kịch bản chậm | Thời gian quan sát hết việc file tắt → bật (s) | Request file còn cuối lượt tắt → bật | Stream mở cuối lượt tắt → bật | Chat thành công trong pha phục hồi tắt → bật, trên 150 yêu cầu |
|---|---:|---:|---:|---:|
| Upload chậm | 17,93 → 2,71 | 0 → 0 | 0 → 0 | 148 → 150 |
| Download chậm | -- → 2,62 | 428 → 0 | 49 → 0 | 0 → 150 |
| Upload/download chậm | -- → 2,54 | 344 → 0 | 49 → 0 | 0 → 150 |

Thời gian hết việc file tính từ khi ngừng gửi file mới, quan sát request ASGI, storage đang chạy, stream mở và slot đều về 0 và giữ tới mẫu cuối. `--` nghĩa là chưa quan sát được trạng thái đó trong phần thời gian còn lại, không phải 0 giây. Lấy mẫu khoảng 0,5 giây; đây không phải thời điểm chính xác tuyệt đối.

Khi bật Bulkhead, ba kịch bản chậm hết việc file trong khoảng **2,54–2,71 giây** và chat pha phục hồi đều thành công 150/150. Khi tắt Bulkhead vẫn còn 428 request file/49 stream ở download, 344 request/49 stream ở hỗn hợp vào cuối lượt. Các request còn trên server không đồng nghĩa số client vẫn đang chờ: client timeout có thể đã ngừng chờ trong khi công việc phía server chưa kết thúc.

## 6. Health và phạm vi kết luận

Probe `/health/live` và `/health/ready` đều nhận HTTP 200 ở cả hai trạng thái. Tuy nhiên, trạng thái tắt Bulkhead có timeout khi probe danh sách phòng ở các kịch bản chậm mức cao; khi bật Bulkhead, các probe danh sách phòng đều nhận 200. Event loop và phép thử phụ thuộc còn phản hồi không bảo đảm request nghiệp vụ còn lấy được thread hoặc kết nối DB kịp thời.

Kết quả cho thấy File Bulkhead giới hạn được công việc file tồn đọng, giữ chat nhanh và giảm RSS gộp dưới tải file chậm đã đo. Đồng thời, nó chuyển phần quá tải từ chờ lâu/timeout sang từ chối 503, nên phải đọc lợi ích chat cùng tỷ lệ file thực sự hoàn tất. Timeout khi tắt Bulkhead không đồng nghĩa DB chưa ghi dữ liệu; `storage_audit.persisted_without_valid_http_success` ghi nhận các trường hợp có dữ liệu nhưng không có phản hồi thành công hợp lệ ở client.

Phép đo sử dụng API và WebSocket thật, file local, storage chậm có kiểm soát, một worker và một lần lặp cho mỗi kịch bản. Kết quả mô tả ảnh hưởng của việc bật Bulkhead 16 slot trong cấu hình này.
