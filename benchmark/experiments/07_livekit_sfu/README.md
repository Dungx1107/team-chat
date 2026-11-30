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
| **K2a** | Nối tiếp bảng cũ: k cuộc × 4 người | `--scenario uniform`, k = 2 … 16 | `sfu_load.py` | **đã đo** |
| **K2c** | Phòng 8 và 16 người, ai cũng bật camera | `--scenario uniform --size 8` / `--size 16` | `sfu_load.py` | **đã đo** |
| **K2b** | Sức chịu với tải giống thật | `--scenario mixed`, 4 → 20 cuộc, cỡ cuộc trộn lẫn | `sfu_load.py` | **đã đo** |
| **K3** | Một cuộc gọi tối đa bao nhiêu người? | `--scenario large`, 1 cuộc N = 16 … 300, 4 người bật camera | `sfu_load.py` | **đã đo** |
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

Lượt 2 (LiveKit chỉ 1 lõi để chạm trần thật, bot 3 lõi), khoảng 2,5 giờ:

```python
!python sfu_load.py --scenario uniform --steps "2 4 6 8 10 12 14" --resolution high --server-cpus 0 --bot-cpus 1-3 --keep-going
!python sfu_load.py --scenario mixed --steps "4 8 12 16 20" --server-cpus 0 --bot-cpus 1-3 --keep-going
!python sfu_load.py --scenario large --steps "150 200 300" --keep-going
!python sfu_load.py --scenario uniform --size 8 --steps "1 2 4 6 8" --server-cpus 0 --bot-cpus 1-3 --keep-going
!python sfu_load.py --scenario uniform --size 16 --steps "1 2 3 4" --server-cpus 0 --bot-cpus 1-3 --keep-going
!zip -qr /kaggle/working/sfu_results2.zip results
```

Tải file zip ở tab Output, giải nén vào `results/` của thư mục này.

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

## Tóm tắt sức chịu media

Bảng đo thống nhất giữa bộ đo của Nhân (Chrome thật) và bộ đo này (bot): xem
[THONG_NHAT_KET_QUA.md](THONG_NHAT_KET_QUA.md), mục 3.

Hai lượt đo trên Kaggle (4 lõi, 31 GB RAM, ngày 25/11/2026), mỗi mức 180 s, mỗi mức đo
1 lần. Lượt 2 chỉ cho LiveKit **1 lõi** để nó chạm trần trước máy tạo tải, nên các con
số ở cột "1 lõi" là **đo thật**, không phải suy ra.

| Kiểu cuộc gọi | 1 lõi LiveKit, CPU ≤ 80% (đo) | Chạm trần 1 lõi ở | Ước tính 4 lõi |
|---|---|---|---|
| Phòng 4 người, cả 4 bật camera | **14 cuộc, 56 người** (76%) | chưa chạm ở 14 cuộc | 42–56 cuộc (170–220 người) |
| Phòng 8 người, cả 8 bật camera | **4 phòng, 32 người** (71%) | 6 phòng (93%), 8 phòng (100%) | 15–20 phòng (120–160 người) |
| Phòng 16 người, cả 16 bật camera | **2 phòng, 32 người** (78%) | 3 phòng (100%), 4 phòng mất gói 1,3% | 6–8 phòng (100–130 người) |
| Tải trộn giống thật (K2b) | **8 cuộc, 35 người** (47%); 12 cuộc, 68 người ở 88% | 16 cuộc (99%) | 35–50 cuộc (170–240 người) |
| Một phòng lớn, 4 người bật camera (LiveKit 2 lõi) | **200 người** (57% của 2 lõi) | 300 người: mất gói 11% | — |

Cột "4 lõi" lấy con số 1 lõi nhân 3 đến 4. Lấy cận dưới ×3 vì lượt 1 (LiveKit 2 lõi) tốn
CPU cho mỗi luồng nhiều hơn lượt 2 (1 lõi) khoảng 35%: chia việc ra nhiều lõi có chi phí.

Đối chiếu mô hình tải K2b (công ty ~2000 người, cao điểm 30–40 cuộc, 100–150 người đang
gọi nhóm): **một máy 4 lõi đủ cho cao điểm**, 2 lõi thì sát giới hạn.

Khi LiveKit chạm 100% CPU, chất lượng chưa sụp ngay (mất gói vẫn ≈ 0% ở phòng 8 người),
nhưng **thời gian vào phòng** (`join_latency_ms` của LiveKit) tăng vọt: từ 3–6 ms lên
90–460 ms. Đây là dấu hiệu sớm nên đặt cảnh báo khi vận hành.

## Kết quả K2, K3: sức chịu media của LiveKit

### Lượt 1: LiveKit 2 lõi

LiveKit ghim lõi 0-1, bot ghim lõi 2-3, video `medium` có simulcast. Tệp:
`results/uniform_20261125_1051*`, `mixed_20261125_1108*`, `large_20261125_1116*`.

#### K2a: k cuộc × 4 người (nối tiếp bảng cũ của Nhân)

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

#### K2b: tải giống thật (cỡ cuộc trộn lẫn)

| Cuộc | Người | Luồng video chuyển tiếp | Nhận / dự kiến | Mất gói | CPU LiveKit | Ra | CPU bot |
|---|---|---|---|---|---|---|---|
| 10 | 41 | 84 | 222/222 | 0% | 0,69 lõi | 49 Mbps | 63% |
| 20 | 110 | 373 | 1007/1007 | 0,9% | 1,13 lõi (56%) | 103 Mbps | **96%, không hợp lệ** |

Bot ở kịch bản này nặng hơn (mọi người bật micro, cuộc 10–16 người), nên máy tạo tải
hết sức ở 20 cuộc. Chỉ có một mức hợp lệ; lượt 2 đo lại với nhiều mức nhỏ hơn.

#### K3: một phòng lớn, 4 người bật camera

| Người | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | Download mỗi người | CPU bot |
|---|---|---|---|---|---|---|---|
| 16 | 120/120 | 0% | 0,24 lõi | 126 MB | 12 Mbps | 747 kbps | 19% |
| 32 | 248/248 | 0% | 0,40 lõi | 183 MB | 24 Mbps | 742 kbps | 29% |
| 50 | 392/392 | 0% | 0,45 lõi | 249 MB | 38 Mbps | 737 kbps | 31% |
| 100 | 792/792 | 0% | 0,71 lõi | 450 MB | 77 Mbps | 724 kbps | 50% |

**Phòng 100 người vẫn đạt**, LiveKit chưa tới 1 lõi. Download mỗi người giữ khoảng
0,73 Mbps dù phòng 16 hay 100 người: simulcast và bố cục lưới nhỏ cho người xem nhận
lớp chất lượng thấp. Với mesh, phòng 100 người là không thể (mỗi người phải gửi 99 luồng).

### Lượt 2: LiveKit 1 lõi, chạm trần thật

LiveKit ghim lõi 0, bot ghim lõi 1-3 (riêng `large` vẫn chia 2 + 2). Tệp:
`results/uniform_20261125_1833*` (4 người), `uniform_20261125_1935*` (8 người),
`uniform_20261125_1957*` (16 người), `mixed_20261125_1903*`, `large_20261125_1921*`.
Cột "Vào phòng" là `join_latency_ms` của LiveKit.

**K2a: k cuộc × 4 người, cả 4 bật camera** (chạy với `--resolution high`, xem ghi chú bên dưới)

| Cuộc × người | Luồng video | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | Vào phòng | CPU bot |
|---|---|---|---|---|---|---|---|---|
| 2 × 4 | 24 | 48/48 | 0% | 0,15 lõi | 115 MB | 15 Mbps | 5 ms | 13% |
| 4 × 4 | 48 | 96/96 | 0% | 0,27 lõi | 174 MB | 30 Mbps | 6 ms | 25% |
| 6 × 4 | 72 | 144/144 | 0% | 0,38 lõi | 231 MB | 44 Mbps | 9 ms | 35% |
| 8 × 4 | 96 | 192/192 | 0% | 0,48 lõi | 287 MB | 59 Mbps | 7 ms | 48% |
| 10 × 4 | 120 | 240/240 | 0% | 0,59 lõi | 357 MB | 74 Mbps | 10 ms | 59% |
| 12 × 4 | 144 | 288/288 | 0% | 0,69 lõi | 426 MB | 89 Mbps | 27 ms | 69% |
| 14 × 4 | 168 | 336/336 | 0% | 0,76 lõi | 505 MB | 103 Mbps | 47 ms | 75% |

Cả 7 mức đều đạt; 1 lõi LiveKit chịu **14 cuộc × 4 người** ở 76% CPU (R² = 0,996,
0,43 lõi cho mỗi 100 luồng video). Đây là gấp 1,75 lần mức hỏng của mesh trong bảng
cũ của Nhân (8 × 4), chỉ với **một lõi** cho server.

Ghi chú về độ phân giải: `--resolution high` của `lk load-test` **không làm tăng bitrate**
(mỗi bot phát vẫn ≈ 0,8 Mbps, bằng lượt 1 ở `medium`). Vậy chưa mô phỏng được mức
upload ≈ 2 Mbps mỗi người trong bảng của Nhân. Vì CPU bám theo Mbps (mục "Quy luật
chung"), nếu người nhận thật sự kéo lớp 720p thì sức chịu giảm theo tỉ lệ bitrate. Thực
tế frontend bật `adaptiveStream`, ô lưới nhỏ chỉ kéo lớp thấp, nên ảnh hưởng nhỏ hơn.

**K2c: phòng 8 và 16 người, ai cũng bật camera** (số luồng tăng theo bình phương cỡ phòng)

| Phòng × người | Luồng video | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | Vào phòng | CPU bot | Đạt |
|---|---|---|---|---|---|---|---|---|---|
| 1 × 8 | 56 | 112/112 | 0% | 0,21 lõi | 124 MB | 33 Mbps | 4 ms | 16% | đạt |
| 2 × 8 | 112 | 224/224 | 0% | 0,39 lõi | 196 MB | 65 Mbps | 4 ms | 30% | đạt |
| 4 × 8 | 224 | 448/448 | 0% | 0,71 lõi | 346 MB | 130 Mbps | 29 ms | 58% | đạt |
| 6 × 8 | 336 | 672/672 | 0% | 0,92 lõi | 512 MB | 194 Mbps | 91 ms | 74% | CPU 93% |
| 8 × 8 | 448 | 896/896 | 0% | 0,98 lõi | 757 MB | 246 Mbps | 297 ms | 79% | CPU 100% |
| 1 × 16 | 240 | 480/480 | 0% | 0,43 lõi | 259 MB | 46 Mbps | 6 ms | 31% | đạt |
| 2 × 16 | 480 | 960/960 | 0% | 0,78 lõi | 473 MB | 93 Mbps | 40 ms | 60% | đạt |
| 3 × 16 | 720 | 1440/1440 | 0,001% | 0,99 lõi | 776 MB | 143 Mbps | 156 ms | 74% | CPU 100% |
| 4 × 16 | 960 | 1920/1920 | 1,33% | 0,98 lõi | 1191 MB | 200 Mbps | 457 ms | 72% | CPU 100% |

Phòng 16 người bật hết camera vẫn chạy tốt: một phòng chỉ tốn 0,43 lõi. Lý do là
simulcast: với 15 ô trên màn hình, người nhận chỉ kéo lớp thấp (≈ 0,19 Mbps mỗi luồng
so với 0,6 Mbps ở phòng 4 người). Với mesh, phòng này cần mỗi người gửi 15 luồng.

**K2b: tải trộn giống thật**

| Cuộc | Người | Luồng video | Nhận / dự kiến | Mất gói | CPU LiveKit | Ra | Vào phòng | CPU bot | Đạt |
|---|---|---|---|---|---|---|---|---|---|
| 4 | 19 | 48 | 124/124 | 0% | 0,29 lõi | 29 Mbps | 4 ms | 25% | đạt |
| 8 | 35 | 80 | 214/214 | 0% | 0,47 lõi | 48 Mbps | 6 ms | 44% | đạt |
| 12 | 68 | 263 | 707/707 | 0% | 0,85 lõi | 88 Mbps | 65 ms | 77% | CPU 88% |
| 16 | 85 | 283 | 767/767 | 0% | 0,97 lõi | 130 Mbps | 48 ms | **88%, không hợp lệ** | CPU 99% |

Bước 8 → 12 cuộc nhảy mạnh vì danh sách ngẫu nhiên rơi vào vài cuộc 10–16 người. Một
lõi chịu khoảng 10–12 cuộc trộn (50–60 người) ở mức ≤ 80%.

**K3: một phòng 150 → 300 người** (LiveKit 2 lõi, 4 người bật camera)

| Người | Nhận / dự kiến | Mất gói | CPU LiveKit | RAM | Ra | Download mỗi người | Vào phòng | CPU bot | Đạt |
|---|---|---|---|---|---|---|---|---|---|
| 150 | 1192/1192 | 0% | 0,94 lõi (47%) | 641 MB | 116 Mbps | 711 kbps | 4 ms | 66% | đạt |
| 200 | 1592/1592 | 0% | 1,13 lõi (57%) | 827 MB | 153 Mbps | 691 kbps | 6 ms | 74% | đạt |
| 300 | 2392/2392 | **11%** | 1,43 lõi (72%, đỉnh 86%) | 1325 MB | 170 Mbps | — | 8 ms | 83% | **không** |

**Một phòng chịu được 200 người**; ở 300 người mất gói 11%. Lúc đó LiveKit chưa hết CPU
(72%), nhưng log có hàng nghìn dòng `could not get packet from bucket`: người nhận xin
gửi lại gói (NACK) mà gói đã trôi khỏi bộ đệm, băng thông vào tăng từ 0,9 lên 3,1 Mbps vì
gửi lại. Máy tạo tải cũng đã 83%, nên chưa tách được lỗi do LiveKit hay do bot. Kết luận
an toàn: **giới hạn một phòng nằm trong khoảng 200–300 người** trên 2 lõi. Một app chat
nội bộ hiếm khi có cuộc gọi trên 100 người, nên mức này dư.

### Quy luật chung: CPU theo băng thông ra

Chi phí mỗi "luồng" khác nhau giữa các kịch bản (luồng ở phòng 4 người nặng hơn luồng
lớp thấp ở phòng đông), nhưng CPU LiveKit bám theo **băng thông ra** khá sát.

- Lượt 1 (2 lõi), 8 mức hợp lệ: CPU ≈ 0,15 + 0,0082 × Mbps ra (R² = 0,89)
- Lượt 2 (16 mức đạt, mọi kịch bản): CPU ≈ 0,08 + 0,0066 × Mbps ra (R² = 0,91)

Tức là **khoảng 1 lõi cho mỗi 110–150 Mbps chuyển tiếp**. Giữ CPU ≤ 80%: 2 lõi ≈ 175–
220 Mbps, 4 lõi ≈ 370–470 Mbps, 8 lõi ≈ 750–950 Mbps. Với máy 4–8 lõi, **cổng mạng và
chi phí băng thông ra sẽ là giới hạn trước CPU**: cần khoảng 0,4–0,9 Gbps ổn định.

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

## Kết luận so với mesh

| | Mesh (bảng cũ của Nhân) | SFU LiveKit (đo ở đây) |
|---|---|---|
| Nhiều phòng 4 người | hỏng ở 8 × 4 (máy người dùng hết CPU) | 1 lõi server: 14 × 4 vẫn đạt; 4 lõi ước 42–56 × 4 |
| Mỗi người gửi | N − 1 luồng | 1 luồng (vài lớp simulcast) |
| Phòng 8 / 16 người bật hết camera | mỗi người gửi 7 / 15 luồng, thực tế không chạy nổi | 1 phòng 16 người tốn 0,43 lõi server |
| Phòng lớn | không khả thi trên vài chục người | 200 người đạt, mất gói 0% |
| Download mỗi người ở phòng đông | tăng theo số người | ≈ 0,7 Mbps, không đổi từ 16 đến 200 người |
| Chi phí đổi lại | không có server media | ≈ 1 lõi cho mỗi 110–150 Mbps chuyển tiếp, tăng tuyến tính |

## Hạn chế của phép đo

- Bot và LiveKit cùng máy, nói chuyện qua `localhost`: không đo được ảnh hưởng của mạng thật.
- Bot phát ≈ 0,8 Mbps mỗi người dù chọn `high`; trình duyệt thật ở 720p có thể phát gấp
  đôi đến ba lần.
- Mỗi mức đo 1 lần, 180 s.
- Cột "4 lõi" là ước tính từ số đo 1 lõi, chưa đo trực tiếp trên máy 4 lõi riêng cho LiveKit.

## Cần đo thêm (tùy chọn)

1. **K4 mức 80 cuộc với bot chia ra nhiều container**, để biết 33 bot không kết nối được
   là do bot hay do LiveKit.
2. K1 bằng Chrome thật, 4–8 người, bổ sung download, CPU trình duyệt và độ trễ đầu cuối
   cho bảng cũ; đồng thời kiểm tra bật/tắt camera, micro.
3. Đo lại K4 sau khi sửa reconciler (Batch Query, Leader Election hoặc webhook) để có số
   trước/sau.
