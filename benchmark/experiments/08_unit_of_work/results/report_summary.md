# 08 — Hiệu quả sau khi áp dụng Unit of Work

Unit of Work (UoW) gom các thay đổi DB thuộc một nghiệp vụ vào cùng transaction: thành công thì chốt dữ liệu, có lỗi thì rollback các thay đổi trong transaction đó. Báo cáo so sánh bản trước và sau UoW ở ba nghiệp vụ: tạo phòng, gửi tin nhắn kèm file và refresh token.

## 1. Những cải thiện chính

| Nghiệp vụ        | Trước UoW                                                          | Sau UoW                                                                                                 | Cải thiện quan sát được                                                        |
| ---------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Tạo phòng        | Tại 200 client, cả 1.200 request đo chính đều timeout              | Tại 200 client, 8.382 request thành công; tiếp tục phục vụ đến 1.000 client không lỗi trong các lượt đo | Duy trì phục vụ ở tải cao hơn; tại 100 client, RPS tăng 5,55%, p95 giảm 17,13% |
| Gửi file 100 KiB | Tại 200 client, lỗi 81,30%; chỉ 241/1.289 request thành công       | Tại 200 client, 3.504/3.504 request thành công; tiếp tục phục vụ 300–500 client không lỗi               | Giảm timeout và duy trì xử lý khi tăng tải                                     |
| Refresh token    | Ở mức đặt 1.000 client, chỉ còn 403 client gửi request sau warm-up | Giữ đủ 1.000 client, không có lỗi warm-up hoặc đo chính                                                 | Giữ được đầy đủ mức tải đặt ra; ở 800 client, RPS tăng 50,35%, p95 giảm 33,04% |

## 2. Cách đo và cách đọc số liệu

Nguồn số liệu: [before\_uow.json](before_uow.json) và [after\_uow.json](after_uow.json). Mỗi JSON có môi trường, cấu hình và ba mục kết quả riêng: `create_room`, `upload_file`, `refresh_token` trong `scenarios`.

| Thiết lập             | Giá trị                                                                                                      |
| --------------------- | ------------------------------------------------------------------------------------------------------------ |
| Máy đo                | Kaggle Linux, quota CPU 4 lõi, RAM 30 GiB; backend, DB, Redis và máy tạo tải cùng phiên                      |
| Backend / máy tạo tải | 1 worker Uvicorn 0.55.0; 2 worker Locust 2.47.0, giống nhau ở trước/sau                                      |
| DB / Redis            | PostgreSQL 16.15; Redis server 7.0.15; pool 20 + 30 kết nối, chờ lấy kết nối tối đa 30 giây                  |
| Một client            | Gửi request, chờ phản hồi, nghỉ 1 giây rồi gửi tiếp; tổng client được chia cho hai worker Locust             |
| Một mức tải           | Tăng client trong 20 giây → warm-up 10 giây sau khi đủ client → đo chính 60 giây → nghỉ 15 giây              |
| Lặp / timeout         | Một lượt cho mỗi mức thực chạy ở từng bản; thời gian chờ HTTP cấu hình 10 giây, không tự gửi lại request lỗi |
| Dữ liệu thử           | DB, Redis và storage local riêng từng case; dữ liệu warm-up giữ lại khi vào đo chính                         |

Ba nghiệp vụ chạy riêng. Tạo phòng gọi `POST /api/rooms`; gửi file gọi `POST /api/rooms/{room_id}/messages/upload` với file **100 KiB = 102.400 byte**, cùng một phòng thử; refresh token gọi `POST /api/auth/refresh`, mỗi client có một chuỗi token riêng.

| Chỉ số         | Cách hiểu                                                                                                                          |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Client         | Số người dùng ảo. Do mỗi client phải chờ phản hồi rồi nghỉ, 100 client không đồng nghĩa 100 request/giây                           |
| RPS thành công | Số phản hồi thành công hoàn tất trong cửa sổ 60 giây, chia cho 60; càng cao càng xử lý được nhiều request trong cửa sổ             |
| p95            | 95% mẫu request thành công có thời gian phản hồi không vượt quá giá trị này; 1.000 ms = 1 giây                                     |
| Lỗi            | Số request lỗi và tỷ lệ lỗi trong đo chính. Lỗi warm-up được ghi riêng                                                             |
| `--`           | Không có số liệu thích hợp cho ô đó. Nếu RPS bằng 0, lỗi 100% và p95 là `--` thì đã chạy nhưng không có mẫu thành công để tính p95 |

RPS chỉ tính các thành công hoàn tất trong cửa sổ. p95 tính trên các request thành công bắt đầu trong cửa sổ, gồm cả phần hoàn tất muộn. Ví dụ: tạo phòng sau UoW tại 1.000 client có **7.166 thành công**, nhưng chỉ **6.342 hoàn tất trong 60 giây**, nên RPS là **105,70**, không phải 7.166/60.

Bộ đo dừng các mức tiếp theo của riêng một bản khi lỗi đo chính vượt 50%. Đây là điều kiện dừng thử tiếp.

## 3. Kết quả từng nghiệp vụ

### 3.1. Tạo phòng

**Cải thiện nổi bật:** bản trước timeout toàn bộ ở 200 client; bản UoW tiếp tục phục vụ đến 1.000 client không lỗi trong các lượt đo.

| Client | RPS trước | RPS sau UoW | p95 trước (ms) | p95 sau UoW (ms) | Lỗi trước       | Lỗi sau UoW     |
| -----: | --------: | ----------: | -------------: | ---------------: | --------------- | --------------- |
|     50 |     42,42 |       41,90 |         401,19 |           324,18 | 0%              | 0%              |
|    100 |     73,25 |       77,32 |         544,01 |           450,81 | 0%              | 0%              |
|    200 |      0,00 |      139,02 |             -- |           556,79 | 1.200 (100,00%) | 0%              |
|    300 |        -- |      137,48 |             -- |         1.303,34 | --              | 0%              |
|    500 |        -- |      141,67 |             -- |         2.558,10 | --              | 0%              |
|    800 |      0,00 |      100,15 |             -- |         6.456,28 | 4.523 (100,00%) | 0%              |
|  1.000 |        -- |      105,70 |             -- |         7.861,20 | --              | 0%              |
|  1.500 |        -- |        0,00 |             -- |               -- | --              | 8.096 (100,00%) |

* **200 client:** trước có 1.200 timeout; sau có 8.382/8.382 request thành công, RPS 139,02 và p95 556,79 ms.
* **800 client:** trước có 4.523 timeout; sau có 6.809/6.809 request thành công.
* **Cùng 100 client:** RPS tăng 73,25 → 77,32 (**5,55%**), p95 giảm 544,01 → 450,81 ms (**17,13%**), CPU backend giảm 91,46% → 61,56%.
* **Mức hoạt động cao hơn:** sau UoW, 500 client có 9.000 request thành công, p95 2,56 giây; 1.000 client có 7.166 thành công, p95 7,86 giây.
* **Quan sát còn lại:** ở 50 client, p95 giảm 19,20% nhưng RPS giảm 1,22%, p50 tăng 176,20 → 243,97 ms. Ở 1.500 client, cả 8.096 request đo chính timeout; p95 của request lỗi là 10,46 giây.

### 3.2. Gửi tin nhắn kèm file 100 KiB

**Cải thiện nổi bật:** tại 200 client, lỗi giảm từ 81,30% xuống 0%; bản UoW tiếp tục phục vụ 300 và 500 client không lỗi trong đo chính.

| Client | RPS trước | RPS sau UoW | p95 trước (ms) | p95 sau UoW (ms) | Lỗi trước      | Lỗi sau UoW     |
| -----: | --------: | ----------: | -------------: | ---------------: | -------------- | --------------- |
|     50 |     30,73 |       30,13 |         742,35 |           824,46 | 0%             | 0%              |
|    100 |     61,60 |       63,53 |         761,22 |           782,01 | 0%             | 0%              |
|    200 |      4,02 |       55,07 |       3.182,90 |         2.722,43 | 1.048 (81,30%) | 0%              |
|    300 |        -- |       52,45 |             -- |         4.757,27 | --             | 0%              |
|    500 |        -- |       50,00 |             -- |         7.830,45 | --             | 0%              |
|    800 |        -- |        0,00 |             -- |               -- | --             | 4.390 (100,00%) |
|  1.000 |        -- |          -- |             -- |               -- | --             | --              |
|  1.500 |        -- |          -- |             -- |               -- | --             | --              |

* **200 client:** trước chỉ thành công 241/1.289 request, có 1.048 timeout; sau thành công 3.504/3.504 request. RPS tăng **4,02 → 55,07**.
* p95 thành công ở 200 client giảm 3.182,90 → 2.722,43 ms. Giá trị trước UoW chỉ tính trên 241 request thành công, không bao gồm 1.048 timeout.
* **300–500 client:** sau UoW có lần lượt 3.300 và 3.500 request thành công; RPS 52,45 và 50,00; p95 4,76 và 7,83 giây.
* **Tải thấp:** ở 50 client, RPS giảm 1,95%, p95 tăng 11,06%; ở 100 client, RPS tăng 3,14% nhưng p95 tăng 2,73%. Lợi ích rõ nhất trong lượt đo này là giảm lỗi và duy trì xử lý ở tải cao.
* **800 client:** sau UoW có 4.390/4.390 request timeout, p95 request lỗi 10,11 giây.

### 3.3. Refresh token

**Cải thiện nổi bật:** ở 50–800 client, hai bản đều giữ đủ client và không có lỗi warm-up hoặc đo chính; bản UoW có RPS cao hơn và p95 thấp hơn tại cả sáu mức.

| Client | RPS trước | RPS sau UoW | p95 trước (ms) | p95 sau UoW (ms) | Lỗi trước | Lỗi sau UoW |
| -----: | --------: | ----------: | -------------: | ---------------: | --------- | ----------- |
|     50 |     46,67 |       48,77 |         187,00 |            41,34 | 0%        | 0%          |
|    100 |     83,23 |       92,47 |         385,39 |           185,09 | 0%        | 0%          |
|    200 |     91,85 |      124,13 |       1.294,56 |           760,35 | 0%        | 0%          |
|    300 |     83,85 |      124,28 |       2.667,70 |         1.541,10 | 0%        | 0%          |
|    500 |     78,78 |      119,60 |       5.111,05 |         3.212,59 | 0%        | 0%          |
|    800 |     76,67 |      115,27 |       8.370,63 |         5.604,74 | 0%        | 0%          |

| Client | RPS tăng sau UoW | p95 giảm sau UoW |
| -----: | ---------------: | ---------------: |
|    200 |           35,15% |           41,27% |
|    500 |           51,81% |           37,14% |
|    800 |           50,35% |           33,04% |

**Riêng mức đặt 1.000–1.500 client: xét số client thực.**

Khi refresh timeout, token cũ có thể đã bị thu hồi trên server nhưng client chưa nhận được token mới. Bộ đo dừng riêng client đó để tránh dùng lại token có kết quả chưa rõ. Vì vậy, 0% lỗi trong đo chính có thể đi kèm việc nhiều client đã dừng từ warm-up.

| Mức đặt | Bản    | Client thực đo chính | Client dừng sau warm-up | Request lỗi warm-up | Request đo chính thành công | RPS ghi nhận |
| ------: | ------ | -------------------: | ----------------------: | ------------------: | --------------------------: | -----------: |
|   1.000 | before |                  403 |                     597 |                 597 |                       4.602 |        71,05 |
|   1.000 | after  |                1.000 |                       0 |                   0 |                       7.268 |       105,93 |
|   1.500 | before |                    0 |                   1.500 |               1.500 |                           0 |           -- |
|   1.500 | after  |                  166 |                   1.334 |               1.334 |                       6.652 |       110,25 |

* **1.000 client:** trước UoW chỉ còn 403 client sau warm-up; sau UoW giữ đủ 1.000 client, không lỗi warm-up và có 7.268 request thành công. Đây là cải thiện khả năng duy trì mức tải đặt ra.
* **1.500 client:** trước UoW không còn client đo chính; sau UoW còn 166 client và xử lý được 6.652 request. Bản sau duy trì được một phần hoạt động, nhưng chưa giữ đủ mức tải 1.500 client.
* Không tính phần trăm thay đổi RPS hay p95 giữa các mức có số client thực khác nhau. Latency gốc vẫn có trong JSON, được đánh dấu không dùng so sánh ở 1.000–1.500 client.

## 4. UoW thay đổi việc xử lý DB như thế nào?

**Commit** là chốt thay đổi trong transaction; **SQL** là lệnh đọc/ghi DB; **lấy kết nối** là mượn một kết nối từ pool để sử dụng. Bảng sau ghi số lần trên một request, đo riêng ở tải thấp.

| Nghiệp vụ     | Commit trước → sau | SQL trước → sau | Lần lấy kết nối DB trước → sau |
| ------------- | -----------------: | --------------: | -----------------------------: |
| Tạo phòng     |              2 → 1 |           4 → 2 |                          3 → 1 |
| Gửi file      |              2 → 1 |           8 → 8 |                          3 → 2 |
| Refresh token |              2 → 1 |           5 → 3 |                          3 → 1 |
| Gửi text      |              1 → 1 |           6 → 6 |                          2 → 2 |

* **Tạo phòng:** phòng và OWNER cùng transaction; số commit, SQL và lần lấy kết nối đều giảm.
* **Gửi file:** metadata attachment và tin nhắn dùng cùng transaction DB; giảm commit và lần lấy kết nối. File vật lý được ghi ngoài transaction DB.
* **Refresh token:** thu hồi token cũ và tạo token mới cùng transaction; giảm commit, SQL và lần lấy kết nối.
* **Gửi text:** các số đếm không thay đổi; nghiệp vụ này chưa có bài tải lớn trong báo cáo.

Số đếm nhất quán qua bốn lượt, mỗi lượt 3 request/API/bản ở 1 RPS. Đây là kiểm tra cơ chế, tách khỏi bài tải lớn bằng Locust.

**Kiểm tra rollback:** mỗi lượt có 32 kiểm thử PostgreSQL hoàn tất. Khi cố tình gây lỗi INSERT OWNER hoặc lỗi lúc COMMIT, bản trước còn 1 phòng và 0 membership; bản UoW còn 0 phòng và 0 membership. Không có event thành công trong các fault này. UoW tránh để lại phòng dở dang ở các lỗi đã thử.

## 5. Đọc lỗi timeout và đối chiếu dữ liệu

### Khi pool DB bị cạn

Pool 20 + 30 cho phép tối đa 50 kết nối của worker. Các request dùng rồi trả kết nối để request khác tái sử dụng; giới hạn này không đồng nghĩa chỉ phục vụ được 50 client.

Ở bản trước, tạo phòng tại 200 và 800 client, gửi file tại 200 client có lỗi QueuePool đạt giới hạn. Mẫu DB có 50 kết nối `idle in transaction`: transaction còn mở và DB đang chờ ứng dụng. Đây là bằng chứng nghẽn kết nối; chưa xác định chính xác đoạn xử lý giữ kết nối do thiếu stack luồng.

Client có thể hết thời gian chờ HTTP 10 giây trong khi backend vẫn chờ kết nối DB đến 30 giây. Vì thế, timeout không tự chứng minh tiến trình backend đã bị tắt.

### Khi DB đã lưu nhưng client không nhận được thành công

Bộ đo kiểm tra dữ liệu sau các request. Cột cuối dưới đây là số thao tác đã thấy lưu trong DB dù phía client không có xác nhận HTTP thành công; các thao tác đó không được cộng vào RPS thành công.

| Nghiệp vụ     | Bản    | Request đo chính | HTTP thành công | Đối chiếu DB đúng | Đã lưu nhưng không có HTTP thành công |
| ------------- | ------ | ---------------: | --------------: | ----------------: | ------------------------------------: |
| Tạo phòng     | before |           12.663 |           6.940 |             6.940 |                                     0 |
| Tạo phòng     | after  |           55.078 |          46.982 |            46.982 |                                 6.564 |
| Gửi file      | before |            6.933 |           5.885 |             5.885 |                                   109 |
| Gửi file      | after  |           20.346 |          15.956 |            15.956 |                                 2.789 |
| Refresh token | before |           33.768 |          33.768 |            33.768 |                                     0 |
| Refresh token | after  |           52.694 |          52.694 |            52.694 |                                     0 |

* Tạo phòng sau UoW tại 1.500 client: **6.564 phòng đã lưu dù client timeout**.
* Gửi file trước UoW tại 200 client: **109 trường hợp** đã lưu dù không có HTTP thành công; sau UoW tại 800 client: **2.789 trường hợp**.
* Tất cả phản hồi thành công được đối chiếu đúng DB, không ghi nhận trường hợp thiếu hoặc không khớp dữ liệu. Với file, kiểm tra cả tin nhắn, attachment, kích thước và hash file local. Với refresh, kiểm tra token cũ đã thu hồi, token mới thuộc đúng tài khoản; mỗi tài khoản có request đo chính còn một token active lúc audit.

Timeout phía client không tự hủy thao tác trên server. Các con số audit là ảnh chụp tại lúc kiểm tra; thao tác đang chờ có thể tiếp tục sau đó. Tạo phòng UoW tại 1.500 client và gửi file UoW tại 800 client không có lỗi QueuePool tương tự bản trước trong log; số kết nối DB tối đa trong mẫu lần lượt là 38 và 40. Chưa đủ dữ liệu để chốt nguyên nhân gốc của các timeout này.

## 6. Tài nguyên và phạm vi áp dụng

| Chỉ số tài nguyên    | Cách đọc                                                                                                            |
| -------------------- | ------------------------------------------------------------------------------------------------------------------- |
| CPU                  | 100% tương đương một lõi logic, không phải toàn bộ quota 4 lõi. Backend 115% tương đương trung bình khoảng 1,15 lõi |
| CPU máy tạo tải      | Gồm driver, Locust master và các worker                                                                             |
| RAM tiến trình (RSS) | Đỉnh RAM lấy mẫu, không phải tổng RAM hệ thống; RSS DB có thể cộng trùng vùng nhớ dùng chung                        |
| Độ trễ máy tạo tải   | Thời gian client bắt đầu request muộn so với lịch tiếp theo; khác thời gian chờ phản hồi API                        |

**Các quan sát chính:** tạo phòng sau UoW ở 200–1.000 client có CPU máy tạo tải khoảng 11–12%, độ trễ p95 khoảng 2–6 ms. Gửi file ở 200–500 client có CPU máy tạo tải khoảng 8,5–8,6%, backend khoảng 115–116%. Các mẫu này không cho thấy máy tạo tải bão hòa một lõi ở các mức đó.

Ở các mức timeout cao, áp lực phía máy tạo tải tăng: gửi file UoW ở 800 client có CPU máy tạo tải 46,14%; tạo phòng UoW ở 1.500 client là 73,63%. Refresh ở 800 client có CPU backend trước/sau 120,46% / 112,79%, CPU máy tạo tải 14,81% / 19,52%. Ở mức refresh 1.000–1.500, luôn đọc tài nguyên cùng số client thực còn hoạt động.

**Phạm vi của kết quả:** ba nghiệp vụ chạy riêng trên cùng phiên Kaggle. Upload dùng file 100 KiB và storage local. Khả năng tiếp tục phục vụ ở mức client cao hơn là cải thiện đã quan sát, chưa phải công suất tối đa ổn định lâu dài hoặc kết quả cho mọi kích thước file và cấu hình triển khai.

## Phụ lục — CPU và RAM của các mức tạo phòng, gửi file

Bảng giữ số liệu chi tiết; các mức refresh có đầy đủ tài nguyên trong hai JSON nguồn. CPU 100% = một lõi; RAM tiến trình dùng đơn vị MiB.

| Nghiệp vụ | Client | Bản    | CPU backend % | CPU máy tạo tải % | CPU DB % | RAM backend MiB | Trễ tạo tải p95 ms |
| --------- | -----: | ------ | ------------: | ----------------: | -------: | --------------: | -----------------: |
| Tạo phòng |     50 | before |         51,19 |              4,83 |     7,67 |          137,71 |               1,19 |
| Tạo phòng |     50 | after  |         32,55 |              4,10 |     2,64 |          138,80 |               1,39 |
| Tạo phòng |    100 | before |         91,46 |              7,78 |     8,83 |          142,55 |               1,33 |
| Tạo phòng |    100 | after  |         61,56 |              7,17 |     4,21 |          141,95 |               1,51 |
| Tạo phòng |    200 | before |          6,45 |              8,01 |     0,30 |          201,57 |              14,84 |
| Tạo phòng |    200 | after  |        108,70 |             11,72 |     6,12 |          146,26 |               2,06 |
| Tạo phòng |    300 | after  |        111,92 |             12,13 |     7,79 |          153,14 |               2,58 |
| Tạo phòng |    500 | after  |        113,72 |             12,39 |     9,32 |          167,21 |               2,50 |
| Tạo phòng |    800 | before |         29,17 |             36,74 |     0,55 |          428,27 |              25,06 |
| Tạo phòng |    800 | after  |        112,72 |             11,42 |    12,05 |          183,18 |               4,89 |
| Tạo phòng |  1.000 | after  |        113,11 |             11,17 |    11,53 |          194,14 |               5,77 |
| Tạo phòng |  1.500 | after  |        107,92 |             73,63 |     9,45 |          361,04 |             194,32 |
| Gửi file  |     50 | before |         58,23 |              4,94 |     9,04 |          154,59 |               5,03 |
| Gửi file  |     50 | after  |         53,62 |              4,71 |     7,40 |          155,02 |               5,99 |
| Gửi file  |    100 | before |        114,81 |              8,91 |    19,76 |          162,25 |               6,68 |
| Gửi file  |    100 | after  |        112,12 |              9,12 |    16,15 |          160,83 |               7,30 |
| Gửi file  |    200 | before |         21,56 |              9,40 |     3,68 |          281,24 |               2,06 |
| Gửi file  |    200 | after  |        115,47 |              8,56 |    18,86 |          188,39 |              10,46 |
| Gửi file  |    300 | after  |        115,35 |              8,52 |    18,77 |          206,34 |              12,30 |
| Gửi file  |    500 | after  |        116,00 |              8,61 |    20,98 |          243,01 |              13,76 |
| Gửi file  |    800 | after  |        109,97 |             46,14 |    19,62 |          619,42 |              25,23 |

