# Báo cáo so sánh cuộc gọi mesh và LiveKit SFU

Nguồn số liệu: [before\_mesh.json](before_mesh.json) và [after\_sfu.json](after_sfu.json). Mỗi file chứa hai kịch bản độc lập trong `experiments`: `presentation_60_people` và `group_call_6_people`. Các bảng dưới đây lấy từ `results[]` của từng kịch bản; cấu hình và môi trường đi kèm được giữ trong cùng JSON.

## 1. Kết quả chính

* **Thuyết trình:** SFU nhận đủ media ở cả 1–6 phòng, mỗi phòng 60 người. Tại 3 phòng (180 người), FPS thấp nhất 29,89 và sequence gap lớn nhất 0%; các số đo còn trong các điều kiện tham chiếu. Tại 4 phòng (240 người), media vẫn đủ, FPS thấp nhất 29,57 và gap 0,068%; nguồn âm thanh và tổng thời gian vào phòng vượt điều kiện tham chiếu. Từ 5 phòng, FPS và âm thanh giảm rõ. Mesh chưa thiết lập đủ media ngay tại một phòng 60 người.
* **Gọi nhóm:** SFU duy trì đủ media cho 6 cuộc đồng thời (36 người), FPS thấp nhất 29,80 và gap 0,661%. Tại 8 cuộc (48 người), vẫn đủ luồng nhưng gap tăng lên 1,392% và nguồn âm thanh hụt nhịp. Mesh đủ media tại 4 cuộc, bắt đầu thiếu luồng ở 6 cuộc.
* **Upload người phát:** tại 4 cuộc gọi nhóm, cùng số người và media đầy đủ, upload RTP trung vị giảm từ 10,0601 xuống 2,0247 Mbps khi chuyển sang SFU, tương đương **79,87%**. SFU đồng thời sử dụng thêm tài nguyên server để chuyển tiếp media.

## 2. Môi trường và cách đo

| Thành phần        | Cấu hình                                                                                                      |
| ----------------- | ------------------------------------------------------------------------------------------------------------- |
| Máy chạy          | Linux trên Kaggle; CPU hiệu dụng 4 lõi logic; RAM hiệu dụng 30 GiB                                            |
| Ngân sách server  | 2 CPU dùng chung cho backend, PostgreSQL, Redis; nhánh SFU có thêm LiveKit self-hosted                        |
| Ngân sách tạo tải | 2 CPU riêng, giữ nguyên giữa mesh và SFU                                                                      |
| Backend           | 4 worker                                                                                                      |
| Media             | VP8/Opus mã hóa sẵn; video 1280 × 720, 30 FPS, target 2 Mbps                                                  |
| Thời gian         | Làm nóng 10 giây; đo media 180 giây; mỗi mức lặp 1 lần                                                        |
| Thuyết trình      | 60 người/phòng: 1 người phát video + âm thanh, 59 người chỉ nhận; 1/2/3/4/5/6 phòng                           |
| Gọi nhóm          | 6 người/phòng, tất cả cùng phát video + âm thanh; 4/6/8/10/12 cuộc                                            |
| Tương tác khi gọi | Mỗi phòng gửi 1 tin nhắn/5 giây, người gửi xoay vòng; đọc trạng thái cuộc gọi và lịch sử tin nhắn mỗi 10 giây |
| Kết thúc case     | Không đo API rời phòng; đóng kết nối và tạo lại dữ liệu local trước case tiếp theo                            |
| Dừng nhánh        | Tiếp tục đo các mức đã cấu hình dù số đo vượt điều kiện tham chiếu                                            |

Hai kiến trúc sử dụng cùng file media và cùng cấu hình trong mỗi kịch bản. Mesh là snapshot trước SFU; SFU là snapshot ứng dụng sau cải tiến. Hai snapshot có thể khác cả những phần ngoài SFU, vì vậy không quy toàn bộ chênh lệch CPU/API cho riêng cơ chế chuyển tiếp media.

Mỗi người phát được tất cả thành viên còn lại trong phòng nhận media. Một phòng thuyết trình có 59 lượt nhận video và 59 âm thanh; một cuộc nhóm 6 người có 30 lượt nhận video và 30 âm thanh. Các lượt nhận này không phải số request HTTP.

## 3. Thuyết trình: 60 người/phòng, 1 người phát

Số luồng âm thanh nhận được trùng với số luồng video trong bảng. FPS là giá trị thấp nhất trên các luồng video nhận được.

| Phòng | Tổng người | Mesh: video nhận / dự kiến | SFU: video nhận / dự kiến | SFU: FPS thấp nhất | SFU: gap lớn nhất (%) | SFU: toàn bộ client sẵn sàng (giây) |
| ----- | ---------- | -------------------------- | ------------------------- | ------------------ | --------------------- | ----------------------------------- |
| 1     | 60         | 28/59                      | 59/59                     | 30,00              | 0,000                 | 30,82                               |
| 2     | 120        | 57/118                     | 118/118                   | 29,98              | 0,000                 | 60,30                               |
| 3     | 180        | 55/177                     | 177/177                   | 29,89              | 0,000                 | 98,82                               |
| 4     | 240        | 57/236                     | 236/236                   | 29,57              | 0,068                 | 159,82                              |
| 5     | 300        | 31/295                     | 295/295                   | 25,58              | 21,258                | 250,86                              |
| 6     | 360        | 58/354                     | 354/354                   | 16,92              | 48,398                | 432,93                              |

### Phân tích media

* **Mesh:** tất cả người dùng được API tiếp nhận ở mỗi mức, nhưng media không đầy đủ: một phòng chỉ nhận 28/59 luồng mỗi loại; sáu phòng nhận 58/354. FPS và gap của các luồng còn nhận được không đại diện cho những luồng bị thiếu. Ở 5–6 phòng xuất hiện ngắt WebSocket hoặc lỗi kết nối/signaling. Dữ liệu chưa xác định được nguyên nhân riêng của từng kết nối không hoàn tất.
* **SFU ở 1–3 phòng:** đầy đủ người và luồng, FPS thấp nhất khoảng 29,89–30,00; gap 0%. Tại 3 phòng, nhịp nguồn video/âm thanh thấp nhất lần lượt 99,65% và 99,08%.
* **SFU ở 4 phòng:** cả 240 người có kết nối media khỏe; FPS thấp nhất 29,57, âm thanh nhận thấp nhất 48,82 gói/giây trên mục tiêu 50. Nhịp nguồn âm thanh 97,63% thấp hơn tham chiếu 98%; tổng thời gian đưa toàn bộ 240 client vào trạng thái sẵn sàng là 159,82 giây, vượt 120 giây. Đây là thời gian toàn bộ client vào và thiết lập kết nối theo trình tự của bộ đo, không phải thời gian chờ của từng người. Media vẫn được duy trì, nhưng số đo không còn nằm trong toàn bộ điều kiện tham chiếu.
* **SFU ở 5–6 phòng:** vẫn đủ luồng và người tham gia, nhưng FPS thấp nhất giảm còn 25,58 rồi 16,92; gap lớn nhất tăng lên 21,26% rồi 48,40%. Âm thanh nhận thấp nhất còn 36,81 rồi 23,88 gói/giây. Đây là suy giảm chất lượng truyền media, dù các kết nối vẫn tồn tại.

### Tài nguyên SFU trong cửa sổ media

| Phòng/cuộc | CPU server TB (lõi / ngân sách 2) | CPU bot TB (lõi / ngân sách 2) | RSS server gộp đỉnh (MiB) | RSS bot đỉnh (MiB) |
| ---------- | --------------------------------- | ------------------------------ | ------------------------- | ------------------ |
| 1          | 0,427                             | 0,465                          | 1092,62                   | 214,89             |
| 2          | 0,782                             | 0,849                          | 1304,56                   | 401,51             |
| 3          | 1,131                             | 1,183                          | 1630,46                   | 602,88             |
| 4          | 1,428                             | 1,437                          | 1936,54                   | 883,77             |
| 5          | 1,900                             | 1,692                          | 2158,04                   | 1285,60            |
| 6          | 1,925                             | 1,684                          | 2456,21                   | 1560,95            |

Tại 5–6 phòng, toàn server sử dụng khoảng 95–96% ngân sách 2 CPU. Nguồn video và âm thanh cũng hụt nhịp, nên biên suy giảm phản ánh cả server và máy tạo tải trên cùng môi trường. Không coi đây là công suất tối đa riêng của LiveKit.

## 4. Gọi nhóm: 6 người cùng phát trong mỗi cuộc

Số luồng âm thanh nhận được trùng với số luồng video trong bảng.

| Cuộc gọi | Tổng người | Mesh: video nhận / dự kiến | SFU: video nhận / dự kiến | SFU: FPS thấp nhất | SFU: gap lớn nhất (%) |
| -------- | ---------- | -------------------------- | ------------------------- | ------------------ | --------------------- |
| 4        | 24         | 120/120                    | 120/120                   | 29,99              | 0,011                 |
| 6        | 36         | 176/180                    | 180/180                   | 29,80              | 0,661                 |
| 8        | 48         | 228/240                    | 240/240                   | 29,61              | 1,392                 |
| 10       | 60         | 238/300                    | 300/300                   | 27,01              | 17,308                |
| 12       | 72         | 336/360                    | 360/360                   | 17,60              | 44,485                |

* **Mesh:** tại 4 cuộc, đủ 120 luồng video và 120 âm thanh. Từ 6 cuộc, xuất hiện thiếu luồng và hụt nhịp nguồn. Tại 12 cuộc, bot dùng 1,964/2 CPU; nhịp nguồn video chỉ còn 11,04%, âm thanh 7,97%. FPS thấp nhất 2,22 và gap lớn nhất 62,02%. CPU server mesh trung bình chỉ 0,124 lõi, nên các số đo này chưa chứng minh backend bị sập; máy tạo tải không duy trì được nguồn theo yêu cầu.
* **SFU ở 4–6 cuộc:** đầy đủ media và người tham gia. Tại 6 cuộc, FPS thấp nhất 29,80, gap lớn nhất 0,661%, nguồn video/âm thanh lần lượt 99,35% và 98,61%.
* **SFU ở 8 cuộc:** vẫn đủ 240 luồng mỗi loại và 48 người có kết nối media khỏe. FPS thấp nhất 29,61; gap lớn nhất 1,392% vượt tham chiếu 1%, nguồn âm thanh 97,59% thấp hơn 98%. Đây là mức bắt đầu vượt điều kiện tham chiếu, không phải toàn bộ cuộc gọi ngừng hoạt động.
* **SFU ở 10–12 cuộc:** FPS thấp nhất giảm còn 27,01 rồi 17,60; gap lớn nhất tăng lên 17,31% rồi 44,48%. Âm thanh nhận thấp nhất còn 37,84 rồi 23,82 gói/giây. Tại 12 cuộc, server dùng 1,912/2 CPU, bot dùng 1,821/2 CPU; nguồn âm thanh chỉ còn 84,91% mục tiêu.

### Tài nguyên SFU trong cửa sổ media

| Phòng/cuộc | CPU server TB (lõi / ngân sách 2) | CPU bot TB (lõi / ngân sách 2) | RSS server gộp đỉnh (MiB) | RSS bot đỉnh (MiB) |
| ---------- | --------------------------------- | ------------------------------ | ------------------------- | ------------------ |
| 4          | 0,885                             | 0,990                          | 1324,64                   | 327,82             |
| 6          | 1,176                             | 1,235                          | 1724,21                   | 522,14             |
| 8          | 1,368                             | 1,407                          | 1777,48                   | 715,93             |
| 10         | 1,719                             | 1,717                          | 2225,26                   | 940,86             |
| 12         | 1,912                             | 1,821                          | 2594,13                   | 1157,24            |

## 5. API và tin nhắn trong lúc gọi

Các yêu cầu vào phòng đều thành công ở cả hai kịch bản và cả hai kiến trúc. Trong cửa sổ media, các lỗi hoặc lượt nhận tin còn thiếu được ghi như sau:

| Kịch bản     | Bản  | Phòng/cuộc | HTTP media lỗi / lượt | HTTP p95 (ms) | POST tin thành công / mục tiêu | Lượt nhận tin / dự kiến |
| ------------ | ---- | ---------- | --------------------- | ------------- | ------------------------------ | ----------------------- |
| Thuyết trình | Mesh | 2          | 1/144                 | 135,32        | 71/72                          | 4260/4260               |
| Thuyết trình | Mesh | 5          | 0/360                 | 718,12        | 180/180                        | 10584/10800             |
| Thuyết trình | Mesh | 6          | 0/432                 | 537,78        | 216/216                        | 12852/12960             |
| Thuyết trình | SFU  | 4          | 1/288                 | 453,83        | 143/144                        | 8580/8580               |
| Thuyết trình | SFU  | 6          | 1/432                 | 600,48        | 215/216                        | 12900/12900             |
| Gọi nhóm     | Mesh | 12         | 46/864                | 4449,62       | 386/432                        | 2316/2316               |

Các mức không có trong bảng trên không ghi nhận lỗi HTTP media hoặc thiếu lượt nhận tin. Các lỗi HTTP trong bảng đều là lỗi truyền tải phía client ghi nhận với status 0, không phải phản hồi HTTP 5xx. Không có dữ liệu chi tiết để xác định nguyên nhân từng lỗi truyền tải.

Lượt nhận tin dự kiến được tính trên các POST đã thành công. Ví dụ, mesh ở 12 cuộc nhóm gửi thành công 386/432 tin; 2.316/2.316 lượt nhận chỉ xác nhận việc phân phối 386 tin đó, không có nghĩa toàn bộ 432 tin mục tiêu đã gửi thành công.

SFU ở kịch bản gọi nhóm không ghi nhận lỗi HTTP media và nhận đủ 8.640/8.640 lượt tin trong tổng số các case. HTTP p95 tăng từ 163,65 ms tại 4 cuộc lên 546,20 ms tại 12 cuộc, trong khi media ở tải cao đã suy giảm. API/chat còn đáp ứng không đồng nghĩa video và âm thanh giữ nguyên chất lượng.

## 6. Cải thiện và chi phí khi chuyển sang SFU

| Chỉ số tại 4 cuộc nhóm, mỗi cuộc 6 người | Mesh             | SFU              |
| ---------------------------------------- | ---------------- | ---------------- |
| Video / âm thanh nhận được               | 120/120 mỗi loại | 120/120 mỗi loại |
| Upload RTP trung vị/người phát (Mbps)    | 10,0601          | 2,0247           |
| CPU server trung bình (lõi)              | 0,048            | 0,885            |
| CPU bot trung bình (lõi)                 | 0,934            | 0,990            |
| RSS server gộp đỉnh (MiB)                | 1086,75          | 1324,64          |
| RSS bot đỉnh (MiB)                       | 699,02           | 327,82           |

**Lợi ích trực tiếp ở người phát:** tại 4 cuộc nhóm, upload RTP trung vị trên mỗi người phát giảm từ **10,0601 xuống 2,0247 Mbps**, tương đương **79,87%**, còn khoảng một phần năm so với mesh. Cả hai bản đều nhận đủ 120 luồng video và 120 luồng âm thanh, nên mức giảm này được quan sát ở cùng tải và đầy đủ media, không phải do SFU gửi thiếu video cho người nhận. Số liệu lấy từ `publisher_upload_rtp_mbps.median` của case `calls=4` trong `group_call_6_people` ở hai JSON nguồn.

Nguyên nhân là cách phân phối media khác nhau. Với một lớp media cố định, gọi `b` là băng thông của một bản nguồn, chưa cộng overhead và truyền lại:

| Kịch bản trong một phòng | Mesh: upload của một người phát | SFU: upload của một người phát |
| ------------------------- | -------------------------------- | ------------------------------- |
| Gọi nhóm 6 người          | Gửi riêng tới 5 người: khoảng `5 × b` | Gửi một bản nguồn tới LiveKit: khoảng `b` |
| Thuyết trình 60 người     | Gửi riêng tới 59 người: khoảng `59 × b` | Gửi một bản nguồn tới LiveKit: khoảng `b` |

Đây là quan hệ theo kiến trúc khi truyền đầy đủ cùng một nguồn, không phải số liệu upload đo thêm. Nhờ không phải gửi lại nguồn theo từng người nhận, SFU giảm yêu cầu đối với đường upload của người phát, đặc biệt trong phòng đông người; đường truyền phía người phát ít có nguy cơ trở thành nút thắt hơn. Trong dữ liệu thuyết trình một phòng, người phát SFU dùng 2,0247 Mbps upload RTP và cung cấp đủ 59 luồng video cùng 59 luồng âm thanh cho người nhận.

**Chi phí được chuyển sang server SFU:** LiveKit nhận nguồn rồi chuyển tiếp tới từng người nhận, nên vẫn cần băng thông đầu ra và tài nguyên xử lý tương ứng. Người nhận vẫn cần download các nguồn mà họ xem; giảm upload người phát không có nghĩa tổng băng thông toàn hệ thống hay download của người nhận giảm cùng tỷ lệ. Trong cặp gọi nhóm trên, SFU còn giảm RSS bot nhưng tăng CPU/RSS server. Các kết quả không chứng minh tổng CPU toàn hệ thống giảm. Bộ đo dùng một lớp media cố định; nếu triển khai simulcast, người phát có thể gửi nhiều lớp chất lượng nên upload không còn tương đương đúng một bản nguồn.

Ở thuyết trình, SFU cung cấp đầy đủ media cho các phòng 60 người trong khi mesh thiếu media ngay tại một phòng. Không tính tỷ lệ tiết kiệm upload giữa hai bản thuyết trình vì độ đầy đủ media khác nhau.

## 7. Điều kiện tham chiếu và phạm vi kết luận

Các điều kiện dùng để mô tả vùng tải quan sát gồm: nguồn phát ít nhất 98% nhịp mục tiêu; FPS nhận ít nhất 28,5; âm thanh nhận ít nhất 47,5 gói/giây; sequence gap lớn nhất không quá 1%; lỗi HTTP media không quá 1%; HTTP p95 không quá 2.000 ms; phân phối đủ các tin đã POST thành công và duy trì ít nhất 95% số tin mục tiêu; toàn bộ client sẵn sàng trong 120 giây. Đồng thời cần đủ đúng luồng, đầy đủ người có kết nối media khỏe, đúng kích thước và không có lỗi ghi media hoặc sự kiện kết nối bất thường. Đây là tham chiếu của bài đo, không phải tiêu chuẩn chất lượng sản phẩm.

Theo các điều kiện đó, mức cao nhất liên tiếp trong các tải đã thử là 3 phòng thuyết trình của SFU và 6 cuộc nhóm của SFU; mesh có số đo đầy đủ điều kiện tại 4 cuộc nhóm. Những mức cao hơn vẫn được giữ nguyên số liệu để phân tích. Đây không phải công suất tối đa production: mỗi mức mới lặp một lần; một số case có nguồn bot hụt nhịp hoặc chưa thiết lập đủ kết nối.

FPS được đếm từ khung VP8 encoded nhận đủ gói, chưa đo giải mã/hiển thị trên trình duyệt. Client dùng media mã hóa sẵn; không đo chi phí browser encode/decode, Internet/NAT/TURN, simulcast hoặc track chia sẻ màn hình riêng. Thuyết trình ở đây là một nguồn camera + micro. Mesh giữ full PeerConnections giữa các thành viên dù người chỉ nhận không phát media.

CPU trong bảng là số lõi logic tiêu thụ trung bình, không phải phần trăm toàn máy. RAM là RSS; tổng RSS server được lấy ở cùng thời điểm và có thể đếm trùng trang chia sẻ. Các case SFU còn ít nhất khoảng 24,1 GiB RAM trống ở thuyết trình và 24,8 GiB ở gọi nhóm; không ghi nhận dừng do ngưỡng dự trữ RAM.

Hai kịch bản là hai lượt độc lập, không cộng thành số lần lặp. Cả hai chỉ dùng cấu hình server 2 CPU.
