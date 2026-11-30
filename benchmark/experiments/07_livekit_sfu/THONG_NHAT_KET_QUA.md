# Thống nhất kết quả đo cuộc gọi nhóm (mesh → LiveKit SFU)

Gửi Nhân và cả nhóm. Tài liệu này đề xuất cách ghép kết quả đo của Nhân và của Đạt thành
**một báo cáo chung** cho cải tiến cuộc gọi nhóm. Cuối tài liệu có 3 việc cần Nhân trả lời
hoặc làm.

## 1. Hai bộ đo trả lời hai câu hỏi khác nhau

Cả hai cùng đo LiveKit SFU của Nhân (nhánh `Nhan`), nhưng mỗi bộ nhìn một phía.

| | Bộ đo của Nhân | Bộ đo của Đạt |
|---|---|---|
| Người dùng giả | Chrome thật (mã hóa, giải mã video thật) | Bot `lk load-test` (gửi video đã mã hóa sẵn, nhận không giải mã) |
| Đo phía | **Người dùng** | **Máy chủ** (LiveKit) và **backend** (API cuộc gọi) |
| Câu hỏi | Người dùng được lợi gì so với mesh? | Máy chủ chịu được bao nhiêu? Backend có nghẽn không? |
| Mạnh ở | Bitrate, chất lượng hình, CPU trình duyệt là số thật | Máy chủ và máy tạo tải được ghim lõi CPU riêng, nên đo được giới hạn của máy chủ |
| Yếu ở | Chrome và máy chủ chung 4 lõi, nên chưa đo được giới hạn máy chủ | Bot phát khoảng 0,8 Mbps mỗi người, thấp hơn Chrome thật; không đo được trải nghiệm hình ảnh |

Hai bộ **bổ sung cho nhau**, không thay thế nhau. Báo cáo chung giữ nguyên số liệu của
từng người, không trộn.

## 2. Chia phần trong báo cáo

| Phần | Người phụ trách | Nội dung |
|---|---|---|
| **A. Phía người dùng** | Nhân | Bảng mesh so với SFU bằng Chrome thật: upload, download, CPU trình duyệt, fps, chất lượng hình |
| **B. Sức chịu máy chủ media** | Đạt | K2a, K2b, K2c, K3: bao nhiêu lõi chịu bao nhiêu cuộc, phòng tối đa bao nhiêu người, quy luật CPU theo băng thông |
| **C. Luồng điều khiển cuộc gọi** | Đạt | K4: thời gian vào cuộc gọi, reconciler, phát hiện người rớt mạng |

## 3. Bảng đo thống nhất (phần A và B)

Một bảng chung cho cả hai bộ đo, cùng tiêu chí và cùng cách đếm:

- **Luồng video:** chỉ đếm video, không gộp âm thanh. Một cuộc N người, c người bật camera
  thì có c × (N − 1) luồng video phải tới người nhận.
- **Tiêu chí đạt:** nhận ≥ 99% luồng, mất gói ≤ 2%, CPU máy chủ ≤ 80%.
- **"Không hợp lệ"** nghĩa là máy tạo tải (Chrome hoặc bot) hết CPU trước, nên mức đó
  không nói gì về máy chủ.
- Dấu "—" là chưa có số đo.

| Mã | Kiến trúc | Kịch bản (cuộc × người) | Người dùng giả | Máy chủ | Luồng video nhận / dự kiến | Mất gói | Upload mỗi người | CPU máy chủ | Kết quả |
|---|---|---|---|---|---|---|---|---|---|
| K1 | Mesh | 1 × 4 | Chrome (Nhân) | chung 4 lõi với Chrome | — | — | 6,07 Mbps | không đo | đạt |
| K1 | SFU | 1 × 4 | Chrome (Nhân) | chung 4 lõi với Chrome | — | — | 2,02 Mbps (−66,67%) | không đo | đạt |
| K1 | Mesh | 1 × 8 | Chrome (Nhân) | chung 4 lõi với Chrome | — | — | 14,17 Mbps | không đo | đạt |
| K1 | SFU | 1 × 8 | Chrome (Nhân) | chung 4 lõi với Chrome | — | — | 2,02 Mbps (−85,71%) | không đo | đạt |
| K1 | Mesh | 1 × 16 | Chrome (Nhân) | chung 4 lõi với Chrome | 206 / 240 | — | ≈ 28 Mbps | không đo | **không đạt** |
| K1 | SFU | 1 × 16 | Chrome (Nhân) | chung 4 lõi với Chrome | 240 / 240 | — | 2,02 Mbps | không đo | đạt |
| K1 | Mesh | 8 × 4 | Chrome (Nhân) | chung 4 lõi với Chrome | 92 / 96 | — | 6,07 Mbps | không đo | không hợp lệ (máy đo hết CPU) |
| K1 | SFU | 16 × 4 | Chrome (Nhân) | chung 4 lõi với Chrome | 192 / 192 | — | 2,02 Mbps | không đo | đạt |
| K1 | SFU | 24 × 4 | Chrome (Nhân) | chung 4 lõi với Chrome | — | 46% | — | không đo | không hợp lệ (fps mã hóa tụt còn 11) |
| K2a | SFU | 16 × 4 | bot (Đạt) | LiveKit 2 lõi riêng | 192 / 192 | 0% | ≈ 0,8 Mbps | 1,02 lõi (51%) | không hợp lệ (bot 92%); LiveKit vẫn dư |
| K2a | SFU | 14 × 4 | bot (Đạt) | LiveKit 1 lõi riêng | 168 / 168 | 0% | ≈ 0,8 Mbps | 0,76 lõi (76%) | **đạt** |
| K2c | SFU | 4 × 8, ai cũng bật camera | bot (Đạt) | LiveKit 1 lõi riêng | 224 / 224 | 0% | ≈ 0,8 Mbps | 0,71 lõi (71%) | **đạt** |
| K2c | SFU | 6 × 8, ai cũng bật camera | bot (Đạt) | LiveKit 1 lõi riêng | 336 / 336 | 0% | ≈ 0,8 Mbps | 0,92 lõi (93%) | vượt ngưỡng CPU |
| K2c | SFU | 2 × 16, ai cũng bật camera | bot (Đạt) | LiveKit 1 lõi riêng | 480 / 480 | 0% | ≈ 0,8 Mbps | 0,78 lõi (78%) | **đạt** |
| K2c | SFU | 3 × 16, ai cũng bật camera | bot (Đạt) | LiveKit 1 lõi riêng | 720 / 720 | 0,001% | ≈ 0,8 Mbps | 0,99 lõi (100%) | vượt ngưỡng CPU |
| K2b | SFU | 8 cuộc trộn (35 người) | bot (Đạt) | LiveKit 1 lõi riêng | 80 / 80 | 0% | ≈ 0,8 Mbps | 0,47 lõi (47%) | **đạt** |
| K2b | SFU | 12 cuộc trộn (68 người) | bot (Đạt) | LiveKit 1 lõi riêng | 263 / 263 | 0% | ≈ 0,8 Mbps | 0,85 lõi (88%) | vượt ngưỡng CPU |
| K3 | SFU | 1 × 200, 4 người bật camera | bot (Đạt) | LiveKit 2 lõi riêng | 796 / 796 | 0% | ≈ 0,8 Mbps | 1,13 lõi (57%) | **đạt** |
| K3 | SFU | 1 × 300, 4 người bật camera | bot (Đạt) | LiveKit 2 lõi riêng | 1196 / 1196 | 11% | ≈ 0,8 Mbps | 1,43 lõi (72%) | **không đạt** (mất gói) |

Ghi chú:

- K1 là số đo của Nhân (Chrome thật). Upload mỗi người của SFU không đổi khi phòng đông
  lên, còn của mesh tăng theo (N − 1). Mức giảm khớp đúng công thức (N − 1) luồng → 1 luồng.
- Mesh 8 × 4 và SFU 24 × 4 đều hỏng quanh **96 bộ mã hóa video** chạy cùng lúc trên máy đo
  (mesh: 32 người × 3; SFU: 96 người × 1). Hai kiến trúc khác nhau cùng gãy ở một ngưỡng,
  nên đó là giới hạn của máy đo. K2a 16 × 4 xác nhận: cùng tải đó, LiveKit chỉ dùng 51% của 2 lõi.
- Bot phát ≈ 0,8 Mbps mỗi người, thấp hơn Chrome (2,02 Mbps). Mục 7 đề xuất cách hiệu chỉnh.
- Số đo phía Đạt: Kaggle 4 lõi, ngày 25/11/2026, mỗi mức đo 180 s, đo 1 lần.

**Suy ra sức chịu máy chủ** (từ các dòng "đạt" ở 1 lõi):

| Kiểu cuộc gọi | 1 lõi LiveKit, CPU ≤ 80% (đo) | Ước tính máy chủ 4 lõi |
|---|---|---|
| Phòng 4 người, cả 4 bật camera | 14 cuộc, 56 người (chưa chạm trần) | 42–56 cuộc |
| Phòng 8 người, cả 8 bật camera | 4 phòng, 32 người | 15–20 phòng |
| Phòng 16 người, cả 16 bật camera | 2 phòng, 32 người | 6–8 phòng |
| Tải trộn giống thật (phòng 3–16 người, 60% bật camera) | khoảng 10–12 cuộc, 50–60 người | 35–50 cuộc |
| Một phòng lớn, 4 người bật camera | 200 người (LiveKit 2 lõi) | giới hạn một phòng 200–300 người |

- Cột "1 lõi" là số đo thật. LiveKit bị ghim vào 1 lõi, 3 lõi còn lại chạy bot, nên LiveKit
  chạm trần trước bot. Ngưỡng 80% chừa chỗ cho lúc tải tăng đột ngột.
- Cột "4 lõi" là ước tính: số 1 lõi nhân 3 đến 4. Lấy cận dưới ×3 vì chạy nhiều lõi có hao
  phí (ở 2 lõi, LiveKit tốn CPU cho mỗi luồng nhiều hơn khoảng 35% so với 1 lõi).
- Quy luật chung: **khoảng 1 lõi CPU cho mỗi 110–150 Mbps** LiveKit chuyển tiếp, tăng tuyến tính.
- Download mỗi người ở phòng đông giữ khoảng 0,7 Mbps, không đổi từ 16 đến 200 người, nhờ simulcast.
- Khi LiveKit chạm trần, chất lượng chưa sụp ngay, nhưng thời gian vào phòng tăng từ vài ms
  lên 300–460 ms.

## 4. Phần C: luồng điều khiển cuộc gọi

Backend 4 worker, DB trễ 90 ms như Supabase. Đo bằng `call_storm.py`, mỗi cuộc 4 người.

| Số cuộc gọi (người) | Bấm gọi → JOINED p50 / p95 | `leave` p95 | Phát hiện rớt mạng p95 |
|---|---|---|---|
| 10 (40) | 8,7 / 10,4 s | 10,7 s | 3,6 s |
| 40 (160) | 8,4 / 10,8 s | 30,2 s | 14,4 s |
| 80 (320) | 10,3 / 28,9 s | 44,8 s | 29,4 s |

- Vào cuộc gọi mất 8–9 s ngay cả khi tải nhỏ, do nhiều truy vấn DB tuần tự và khóa cả phòng.
- Reconciler bão hòa trong khoảng 40–80 cuộc, vì mỗi worker chạy một reconciler riêng.
  Hướng 4 trong tài liệu cải tiến của Nhân (worker đối soát riêng) sẽ giải quyết phần này.

Chi tiết, bảng đầy đủ và số liệu thô: `benchmark/experiments/07_livekit_sfu/README.md`
và thư mục `results/` trên nhánh `sfu-bench`.

## 5. Thống nhất cách gọi tên và tiêu chí

- **Tên kịch bản:** bảng của Nhân là **K1** (mesh so với SFU bằng Chrome thật). Phần của Đạt giữ tên K2a, K2b, K2c, K3, K4.
- **Tiêu chí đạt:** nhận ≥ 99% số luồng, mất gói ≤ 2%, CPU máy chủ ≤ 80%.
- **Đơn vị:** Mbps, số lõi CPU, ms.
- **Số luồng:** ghi tách riêng video và âm thanh. Ví dụ 4 cuộc × 4 người: bảng của Nhân
  ghi 48/48 (video), bảng của Đạt ghi 96/96 (gộp video và âm thanh). Đây là cùng một tải.

## 6. Sửa lại cách diễn đạt mức 24 × 4

Bảng cũ cho thấy mức 24 cuộc × 4 người không đạt. Đề xuất ghi trong báo cáo chung:

> Mức 24 × 4 không đạt do **máy đo** hết CPU: 96 Chrome chạy chung 4 lõi với máy chủ, fps
> mã hóa phía gửi tụt còn 11. Đây không phải giới hạn của SFU. Khi đo riêng phía máy chủ
> (phần B), 1 lõi LiveKit chịu 14 × 4; ước tính 4 lõi chịu 42–56 × 4.

Ngoài đời mỗi người dùng có máy riêng, nên giới hạn đó không xảy ra trong thực tế.

## 7. Nối hai bộ số bằng một lần đo hiệu chỉnh

Chỗ vênh duy nhất là bitrate: bot phát khoảng 0,8 Mbps mỗi người, Chrome của Nhân phát
khoảng 2 Mbps. Vì CPU máy chủ tăng theo Mbps, số sức chịu ở phần B có thể hơi lạc quan
nếu mọi người cùng xem hình lớn 720p.

Cách nối (khoảng 30 phút, dùng notebook Chrome Nhân đã có):

1. Chạy 1–2 cuộc gọi bằng Chrome thật, LiveKit ghim lõi riêng (ví dụ `taskset -c 0 livekit-server ...`).
2. Ghi CPU LiveKit và băng thông ra (Mbps).
3. Tính số lõi trên mỗi Mbps, so với quy luật của bot (khoảng 1 lõi cho mỗi 110–150 Mbps).
   - Gần nhau: số sức chịu ở phần B áp dụng được cho video thật.
   - Lệch: nhân hệ số hiệu chỉnh vào và ghi rõ trong báo cáo.

## 8. Cấu trúc báo cáo chung

1. Kiến trúc trước và sau: mesh → LiveKit SFU (sơ đồ)
2. Phương pháp đo: hai bộ công cụ, mỗi bộ đo được gì và không đo được gì
3. **Kết quả A** (Nhân): phía người dùng
4. **Kết quả B** (Đạt): sức chịu máy chủ media
5. **Kết quả C** (Đạt): luồng điều khiển cuộc gọi
6. Bảng tổng kết so với mesh, ghép A và B
7. Hạn chế và hướng cải tiến tiếp:
   - worker đối soát riêng (Nhân, hướng 4)
   - tăng tốc luồng vào cuộc gọi nhóm: gộp truy vấn, giảm phạm vi khóa (Đạt)

## 9. Nơi lưu

- Thư mục chung: `benchmark/experiments/07_livekit_sfu/`.
- Nhân bỏ số liệu thô và notebook Chrome vào thư mục con `browser/`.
- `README.md` trong thư mục đó là báo cáo chung, theo cấu trúc ở mục 8.
- Nhánh `sfu-bench` (tách từ `Nhan`) chứa phần của Đạt. Mở PR vào `Nhan` để Nhân xem và bổ sung phần A.

## 10. Cần Nhân trả lời hoặc làm

1. Lúc đo bằng Chrome, trình duyệt phát ở độ phân giải nào (720p hay 1080p)? Có bật simulcast không?
2. Nhân có đồng ý cách diễn đạt mức 24 × 4 ở mục 6 không?
3. Nhân có chạy được lần đo hiệu chỉnh ở mục 7 không?
