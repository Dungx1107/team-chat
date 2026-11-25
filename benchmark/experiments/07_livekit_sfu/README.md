# 07 — Cuộc gọi nhóm: mesh P2P → LiveKit SFU

Cải tiến của Nhân (nhánh `Nhan`, commit `337887e`): cuộc gọi **nhóm** chuyển từ mesh P2P
sang **LiveKit SFU tự host** (`livekit-server 1.13.11`, một node). Gọi 1-1 vẫn P2P.
Trình duyệt bật simulcast, adaptiveStream, dynacast.

Thư mục này là khung đo cho cải tiến đó. Bản đo trước của Nhân (Kaggle, trình duyệt
thật, server và người dùng giả chung 4 lõi) đã cho thấy upload mỗi người giảm 67–86%,
nhưng mức 24×4 hỏng vì **máy đo hết CPU** (fps mã hóa phía gửi tụt còn 11), nên chưa
nói được sức chịu của server.

## Nguyên tắc

1. **Server không tranh CPU với người dùng giả.** Ghim lõi: LiveKit một nhóm lõi, bot
   nhóm còn lại. Mỗi mức đều ghi CPU nhóm lõi của bot; vượt 85% thì mức đó bị đánh dấu
   không hợp lệ.
2. **Người dùng giả là bot nhẹ** (`lk load-test`): gửi video đã mã hóa sẵn có simulcast,
   nhận mà không giải mã. Rẻ hơn trình duyệt hàng chục lần.
3. **Không cần đẩy tới chỗ sập.** Đo tài nguyên ở nhiều mức, khớp đường thẳng
   *CPU server theo số luồng chuyển tiếp*, rồi suy ra sức chịu cho số lõi bất kỳ
   (mục "Đánh giá bằng tài nguyên").

## Bộ kịch bản

| | Câu hỏi | Cách đo | Công cụ | Trạng thái |
|---|---|---|---|---|
| **K0** | Máy tạo tải nuôi được bao nhiêu bot? | Cột "CPU bot" của mọi lần chạy | `sfu_load.py` | có sẵn |
| **K1** | Người dùng được lợi gì so với mesh? | 1 cuộc N = 2, 4, 6, 8 người, Chrome thật: upload, download, CPU trình duyệt, thời gian thấy hình | Chrome + `chrome://webrtc-internals` | bổ sung vào bảng cũ của Nhân |
| **K2a** | Nối tiếp bảng cũ: k cuộc × 4 người | `--scenario uniform`, k = 2 … 48 | `sfu_load.py` | có sẵn |
| **K2b** | Sức chịu với tải giống thật | `--scenario mixed`, 10 → 80 cuộc, cỡ cuộc trộn lẫn | `sfu_load.py` | có sẵn |
| **K3** | Một cuộc gọi tối đa bao nhiêu người? | `--scenario large`, 1 cuộc N = 16 … 100, 4 người bật camera | `sfu_load.py` | có sẵn |
| **K4** | Backend có nghẽn khi nhiều người cùng vào gọi? Reconciler theo kịp không? | Locust: `group → join → sfu-session` dồn trong 60 s; giữ X cuộc mở và đo một vòng đối soát | `call_storm.py`, `run_k4.sh` | **đã đo**, xem mục K4 |
| **K5** | Gọi video có làm chậm chat? | Chat `session` 500 người (thí nghiệm 05) chạy cùng K2b | Locust + `sfu_load.py` | chưa viết |
| **K6** | LiveKit sập 30 s thì sao? | Tắt LiveKit giữa cuộc gọi: backend trả 503 nhanh không, client tự nối lại không | thủ công | tùy chọn |

### Mô hình tải K2b (công ty ~2000 người)

- Lúc cao điểm khoảng 100–150 người đang trong cuộc gọi **nhóm**, khoảng 30–40 cuộc.
  Thang đo 10 → 80 cuộc phủ từ mức thường tới gấp đôi cao điểm.
- Cỡ cuộc gọi: 60% có 3–4 người, 30% có 5–8 người, 10% có 10–16 người.
- 60% người bật camera (`--camera-ratio`), mọi người bật micro (`--mic-ratio 1`, bi quan).
- Video `medium` (360p, hợp với ô lưới nhỏ của app), simulcast bật như frontend.
- Hạt giống ngẫu nhiên cố định: lần chạy nào cũng ra cùng danh sách cuộc gọi.

Đây là giả định của nhóm, ghi rõ trong báo cáo. Đổi bằng tham số nếu nhóm chốt số khác.

### Một cuộc gọi được mô phỏng thế nào

Cuộc gọi N người, c bật camera, a bật micro = c bot phát video + a bot phát âm thanh +
(N − 1) bot nhận. SFU phải chuyển tiếp **đúng bằng cuộc gọi thật**: c(N−1) luồng video,
a(N−1) luồng âm thanh. Số kết nối thì nhiều hơn thật (c + a + N − 1 so với N), nên kết
quả hơi bi quan.

### Tiêu chí đạt mỗi mức

- mọi cuộc gọi kết nối được, nhận ≥ 99% số luồng dự kiến
- mất gói phía người nhận ≤ 2%
- CPU nhóm lõi của LiveKit ≤ 80%
- CPU nhóm lõi của bot ≤ 85% (không thì mức đó không hợp lệ, không phải lỗi của server)

## Chạy

### Trên Kaggle (4 lõi: LiveKit lõi 0-1, bot lõi 2-3)

Bật Internet trong Settings của notebook, rồi:

```python
!git clone --depth 1 -b Dat https://github.com/Dungx1107/team-chat.git
%cd team-chat/benchmark/experiments/07_livekit_sfu
!nproc; free -g

# K2a: nối tiếp bảng cũ (k cuộc x 4 người)        ~35 phút
!python sfu_load.py --scenario uniform --steps "2 4 8 16 24 32 48"
# K2b: tải giống thật                               ~25 phút
!python sfu_load.py --scenario mixed --steps "10 20 40 60 80"
# K3: phòng lớn                                     ~20 phút
!python sfu_load.py --scenario large --steps "16 32 50 100"

!zip -qr /kaggle/working/sfu_results.zip results
```

Tải `sfu_results.zip` ở tab Output, giải nén vào `results/` của thư mục này.

- Script tự tải `livekit-server` và `lk` vào `bin/`, không cần Docker.
- Mặc định mỗi mức đo 180 s và **dừng ở mức đầu tiên không đạt**. Muốn đo tiếp thì
  thêm `--keep-going`.
- In lại bảng bất cứ lúc nào: `python summarize.py results/<tệp>.json`.

### Trên máy có Docker (thử nhanh)

```bash
cd benchmark/experiments/07_livekit_sfu
MSYS_NO_PATHCONV=1 docker run --rm --cpuset-cpus=0-3 -v "$PWD:/w" -w /w python:3.12-slim \
  sh -c "pip install -q psutil; python sfu_load.py --scenario uniform --steps '2 6' --seconds 30 --server-cpus 0,1 --bot-cpus 2,3"
```

## Số đo

Mỗi mức tải ghi vào `results/<kịch bản>_<thời gian>.json`:

| Nhóm | Trường |
|---|---|
| Tải | `calls`, `participants`, `cameras`, `video_streams_forwarded`, `audio_streams_forwarded`, `call_sizes` |
| Chất lượng phía người nhận (bot) | `tracks_received / tracks_expected`, `subscriber_loss_pct`, `subscriber_kbps_avg`, `bot_errors` |
| Tài nguyên LiveKit | `server_cpu` (số lõi, trung bình và đỉnh), `server_cores_util` (% nhóm lõi), `server_rss_mb`, `server_in_mbps`, `server_out_mbps` |
| Kết nối | `calls_connected`, `connect_seconds`, `join_latency_ms` (của LiveKit) |
| Máy tạo tải | `bots_cpu`, `bot_cores_util` |

Kèm theo: `*_timeline.json` (mẫu CPU/RAM mỗi 2 s) và `*_logs/` (log LiveKit, kết quả
từng bot).

## Đánh giá bằng tài nguyên

Khi không đo được tới giới hạn thật (máy đo nhỏ), `summarize.py` dùng các mức hợp lệ để
khớp:

    CPU server (lõi) ≈ a + b × (số luồng video chuyển tiếp)

rồi in:

- **chi phí đơn vị**: số lõi cho mỗi 100 luồng, Mbps mỗi luồng, MB RAM mỗi người
- **suy ra**: với 1, 2, 4, 8 lõi (giữ CPU ≤ 80%) thì chịu được bao nhiêu luồng / cuộc gọi
- **R²**: gần 1 nghĩa là tải tăng tuyến tính, phép suy ra đáng tin. Nên có ít nhất 4 mức hợp lệ.

Hai giới hạn cần nêu trong báo cáo:

1. Bot và LiveKit nói chuyện qua `localhost`: không có độ trễ, mất gói hay giới hạn băng
   thông của mạng thật. Kết quả là sức chịu **CPU**. Giới hạn **mạng** thì tính từ
   `server_out_mbps`: ví dụ 0,6 Mbps mỗi luồng × 500 luồng = 300 Mbps cổng ra.
2. Bot không giải mã video, nên không đo được trải nghiệm hình ảnh. Phần đó lấy từ K1
   (Chrome thật, ít người).

## So với mesh

Server của mesh chỉ chuyển tín hiệu, gần như không tốn tài nguyên media, nên **không so
CPU server giữa mesh và SFU**. So sánh công bằng là:

- phía người dùng (K1 và bảng cũ của Nhân): upload mỗi người mesh = (N−1) × bitrate, SFU = 1 luồng (vài lớp simulcast)
- chi phí đổi lại: SFU cần X lõi và Y Mbps cổng ra cho mỗi 100 luồng (K2)

Chạy thử nhỏ trên laptop (Docker, LiveKit 2 lõi, 8 cuộc / 33 người) thấy khoảng 0,6 lõi
cho mỗi 100 luồng video, 0,6 Mbps mỗi luồng. Chỉ để kiểm tra script, **không dùng làm
kết quả**.

## Kết quả K2, K3: sức chịu media của LiveKit

Kaggle, 4 lõi, 31 GB RAM, ngày 25/11/2026. LiveKit ghim lõi 0-1, bot ghim lõi 2-3. Mỗi
mức đo 180 s, video `medium` có simulcast. Mỗi mức đo 1 lần. Tệp: `results/uniform_*`,
`mixed_*`, `large_*`.

### K2a: k cuộc × 4 người (nối tiếp bảng cũ của Nhân)

| Cuộc × người | Luồng video chuyển tiếp | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | CPU bot |
|---|---|---|---|---|---|---|---|
| 2 × 4 | 24 | 48/48 | 0% | 0,21 lõi | 107 MB | 15 Mbps | 15% |
| 4 × 4 | 48 | 96/96 | 0% | 0,37 lõi | 155 MB | 29 Mbps | 30% |
| 8 × 4 | 96 | 192/192 | 0% | 0,65 lõi | 265 MB | 59 Mbps | 57% |
| 16 × 4 | 192 | 384/384 | 0% | 1,02 lõi (51% của 2 lõi) | 467 MB | 118 Mbps | **92%, mức không hợp lệ** |

Ở 16 × 4, LiveKit vẫn nhận đủ luồng và không mất gói, chỉ dùng một nửa 2 lõi được cấp;
mức này bị loại vì **máy tạo tải** đã 92%. Khớp 3 mức hợp lệ (R² = 0,998):
**0,6 lõi cho mỗi 100 luồng video 360p**, suy ra 2 lõi ≈ 21 cuộc × 4 người, 4 lõi ≈ 43
cuộc (172 người cùng bật camera).

Bản đo trước (trình duyệt thật, chung 4 lõi) hỏng ở 24 × 4 với fps mã hóa phía gửi tụt
còn 11: đó là giới hạn của máy đo, không phải của SFU.

### K2b: tải giống thật (cỡ cuộc trộn lẫn)

| Cuộc | Người | Luồng video chuyển tiếp | Nhận / dự kiến | Mất gói | CPU LiveKit | Ra | CPU bot |
|---|---|---|---|---|---|---|---|
| 10 | 41 | 84 | 222/222 | 0% | 0,69 lõi | 49 Mbps | 63% |
| 20 | 110 | 373 | 1007/1007 | 0,9% | 1,13 lõi (56%) | 103 Mbps | **96%, không hợp lệ** |

Bot ở kịch bản này nặng hơn (mọi người bật micro, cuộc 10–16 người), nên máy tạo tải
hết sức ở 20 cuộc. Chỉ có một mức hợp lệ, **chưa đủ để khớp mô hình**: cần đo lại
(mục "Cần đo thêm").

### K3: một phòng lớn, 4 người bật camera

| Người | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | Download mỗi người | CPU bot |
|---|---|---|---|---|---|---|---|
| 16 | 120/120 | 0% | 0,24 lõi | 126 MB | 12 Mbps | 747 kbps | 19% |
| 32 | 248/248 | 0% | 0,40 lõi | 183 MB | 24 Mbps | 742 kbps | 29% |
| 50 | 392/392 | 0% | 0,45 lõi | 249 MB | 38 Mbps | 737 kbps | 31% |
| 100 | 792/792 | 0% | 0,71 lõi | 450 MB | 77 Mbps | 724 kbps | 50% |

**Phòng 100 người vẫn đạt**, LiveKit chưa tới 1 lõi. Download mỗi người giữ khoảng
0,73 Mbps dù phòng 16 hay 100 người: simulcast và bố cục lưới nhỏ cho người xem nhận
lớp chất lượng thấp. Với mesh, phòng 100 người là không thể (mỗi người phải gửi 99 luồng).
Chưa tìm được giới hạn: lần sau thử 150, 200, 300.

### Quy luật chung: CPU theo băng thông ra

Chi phí mỗi "luồng" khác nhau giữa các kịch bản (luồng 360p ở K2a nặng hơn luồng lớp
thấp ở K3), nhưng gộp cả 8 mức hợp lệ của ba kịch bản thì CPU LiveKit bám theo
**băng thông ra** khá sát (R² = 0,89):

    CPU (lõi) ≈ 0,15 + 0,0082 × Mbps ra   →   khoảng 1 lõi cho mỗi 120 Mbps chuyển tiếp

Giữ CPU ≤ 80%: 2 lõi ≈ 175 Mbps, 4 lõi ≈ 370 Mbps, 8 lõi ≈ 750 Mbps. Tức là với máy
4–8 lõi, **cổng mạng và chi phí băng thông ra sẽ là giới hạn trước CPU**: cần
khoảng 0,4–0,8 Gbps ổn định.

## Kết quả K4: luồng điều khiển cuộc gọi nhóm

Ngày đo 25/11/2026, nhánh `sfu-bench` (= `Nhan` + công cụ đo). Laptop, Docker; backend
**4 worker**, Postgres local **trễ 90 ms** (như Supabase của nhóm), LiveKit tự host,
không bật webhook (reconciler là cơ chế duy nhất phát hiện người rớt). Mỗi cuộc 4 người;
các cuộc bắt đầu rải trong 60 s. Bot không phát media (media đã đo ở K2). Mỗi mức đo 1 lần.

| Cuộc gọi (người) | Vào được | Bấm gọi → JOINED p50 / p95 | `POST group` p95 | `sfu-sync` p95 | `leave` p95 | Truy vấn reconciler mỗi vòng 10 s (mỗi cuộc) | Phát hiện rớt p95 | Xóa người rớt p95 |
|---|---|---|---|---|---|---|---|---|
| 10 (40) | 40/40 | 8,7 / 10,4 s | 5,4 s | 5,6 s | 10,7 s | 354 (35) | 3,6 s | 38,7 s |
| 20 (80) | 80/80 | 8,3 / 11,4 s | 5,1 s | 5,8 s | 14,6 s | 546 (27) | 5,0 s | 40,2 s |
| 40 (160) | 160/160 | 8,4 / 10,8 s | 5,4 s | 5,0 s | 30,2 s | 836 (21) | 14,4 s | 48,9 s |
| 80 (320) | **287/320** | 10,3 / **28,9 s** | 5,2 s | 5,1 s | 44,8 s | 879 (11) | **29,4 s** | **70,1 s** (2 người không bị xóa) |

CPU trung bình ở mức 80 cuộc: backend 70% của một lõi (4 worker), DB 23%, LiveKit 48%,
tức **không nghẽn CPU**. Thời gian đến từ số lượt đi về DB và khóa.

Nhận xét:

1. **Vào cuộc gọi chậm ngay cả khi tải nhỏ**: khoảng 8–9 s từ lúc bấm gọi tới khi backend
   xác nhận JOINED, gần như không đổi từ 10 đến 40 cuộc. Mỗi request chạy nhiều truy vấn
   tuần tự (`GET /calls/{id}` đã ~760 ms ≈ 8 lượt × 90 ms) và khóa phòng bằng
   `SELECT … FOR UPDATE`, nên người cùng cuộc xếp hàng chờ nhau.
2. **Reconciler bão hòa trong khoảng 40–80 cuộc**: tổng truy vấn mỗi vòng gần như dừng
   tăng (836 → 879) trong khi số cuộc gấp đôi, nghĩa là một vòng không còn xong trong
   10 s. Hệ quả thấy được: thời gian phát hiện người rớt vượt chu kỳ 10 s (14 s rồi
   29 s), xóa người rớt từ ~40 s lên 70 s và có người không bị xóa. Nguyên nhân trong
   code: `sync_group_media` gọi `get_member` cho từng người (N+1), mỗi vòng khóa phòng,
   và **mỗi worker chạy một reconciler riêng** (4 worker = 4 lần cùng một việc).
3. `leave` chậm dần (11 → 45 s) vì tranh khóa phòng với reconciler.
4. Ở 80 cuộc, 33/320 bot không kết nối được LiveKit trong 30 s. **Chưa rõ nguyên nhân**:
   cả 320 kết nối WebRTC của bot chạy trong một tiến trình Python, có thể chính bot là
   giới hạn. Cần đo lại với bot chia ra nhiều container trước khi kết luận.

Hướng cải tiến (đo lại bằng đúng `run_k4.sh` để so trước/sau):

- Gộp truy vấn trong `sync_group_media` và các API gọi nhóm (Batch Query, như thí nghiệm 04, 06)
- Chỉ một worker chạy reconciler (khóa Redis / Leader Election), hoặc
- Bật webhook LiveKit để phản ứng theo sự kiện, reconciler chỉ còn là lưới an toàn

## Cần đo thêm

1. **Kaggle, chia lõi 1 + 3** (`--server-cpus 0 --bot-cpus 1-3 --keep-going`) cho
   `uniform` và `mixed`: LiveKit chỉ có 1 lõi nên chạm 80% trước máy tạo tải. Có điểm
   bão hòa thật để kiểm chứng phép suy ra, và có đủ mức hợp lệ cho `mixed`.
2. **K3 lên 150, 200, 300 người** để tìm giới hạn một phòng.
3. **K4 mức 80 cuộc với bot chia ra nhiều container**, để biết 33 bot không kết nối được
   là do bot hay do LiveKit.
4. (Tùy chọn) K1 bằng Chrome thật, 4–8 người, bổ sung download và CPU trình duyệt cho bảng cũ.
