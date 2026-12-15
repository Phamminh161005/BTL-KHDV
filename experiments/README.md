# Thực nghiệm

Tài liệu gồm ba phần: mục 1–6 là thực nghiệm hiệu năng các cách giải và thời gian xếp lại khi có sự cố của bài toán A (KHOE-4); mục 7 là độ nhạy trọng số và đường cong đánh đổi (MINH-4); mục cuối là thực nghiệm bài toán B (KHOE-5).

## 1. Mục tiêu và phạm vi

Thực nghiệm đánh giá chất lượng nghiệm và thời gian xử lý của các phương pháp xếp lịch thi, đồng thời kiểm tra khả năng điều chỉnh lịch khi phát sinh sự cố. Kết quả dùng để lựa chọn chiến lược phù hợp cho các bộ dữ liệu `medium` và `large`.

Các bộ dữ liệu được lấy từ thư mục `data/`: `toy`, `toy_gen`, `medium` và `large`. Các phép đo được thực hiện tuần tự trên cùng một máy, hạn chế tác vụ nặng chạy đồng thời.

## 2. Phương pháp thực nghiệm

### 2.1. Hiệu năng giải lịch ban đầu

| Bộ dữ liệu        | Phương pháp                                   |       Số lần chạy |
| ----------------- | --------------------------------------------- | ----------------: |
| `toy`, `toy_gen`  | CP-SAT `single`, CP-SAT `two_phase`, PuLP/CBC | 3 lần/phương pháp |
| `medium`, `large` | CP-SAT `single`, CP-SAT `two_phase`           | 3 lần/phương pháp |

Tổng cộng 30 lần giải: 24 lần CP-SAT và 6 lần PuLP/CBC.

Với CP-SAT, dùng `random_seed` lần lượt là `0`, `1`, `2`, `num_workers = 8` và `time_limit_sec = 300`. PuLP/CBC chạy một luồng và không sử dụng `random_seed`; ba lượt của mỗi bộ dữ liệu là các phép đo lặp, không phải ba cấu hình ngẫu nhiên khác nhau. CBC có cơ chế dừng cứng riêng nên thời gian thực tế có thể vượt 300 giây.

Các chỉ số đánh giá gồm trạng thái nghiệm, giá trị mục tiêu `Z`, thời gian giải, số vi phạm ràng buộc, số lượt thi và các KPI liên quan đến sinh viên, giám thị.

Khoảng cách tới cận dưới được tính theo:

`gap = (objective - max(best_bound, 0)) / objective`

Chỉ tính `gap` khi có đủ `objective`, `best_bound` và `objective` khác 0; trường hợp không có cận dưới thì để trống, không mặc định bằng 0. Vì Z là tổng các điểm phạt không âm nên Z luôn lớn hơn hoặc bằng 0; cận dưới âm (CP-SAT báo như vậy trên `medium` và `large`) không cho thông tin gì hơn cận 0 nên được thay bằng 0. Do đó gap nằm trong khoảng 0 đến 1: gap bằng 0 là đã chứng minh tối ưu, gap bằng 1 là chưa chứng minh được gì. Cột `best_bound` trong CSV vẫn giữ giá trị gốc solver báo. Với bài toán cực tiểu, objective và gap càng thấp càng tốt, với điều kiện lịch hợp lệ.

Một lượt được xem là có nghiệm hợp lệ khi trạng thái là `FEASIBLE` hoặc `OPTIMAL` và không có vi phạm ràng buộc cứng. Trường hợp `two_phase` chuyển sang `single` dự phòng được nhận diện bằng thông báo `S04` trong JSON; các lượt này cần được phân biệt khi phân tích hiệu quả riêng của hai pha.

### 2.2. Thời gian xếp lại khi có sự cố

Trên mỗi bộ `medium` và `large`, sử dụng lịch do CP-SAT `two_phase` với seed `0` tạo ra làm lịch ban đầu.

Ba kịch bản được kiểm tra:

1. Một phòng đang sử dụng bị hỏng trong một ca thi.
2. Một giám thị đang được phân công không thể coi thi trong cả ngày.
3. Hai phòng khác nhau bị hỏng tại hai ca, đồng thời một giám thị bận cả ngày.

Phòng, giám thị và thời điểm sự cố được chọn từ lịch thực tế, theo quy tắc xác định để có thể tái lập.

Mỗi kịch bản được đo một lần, tổng cộng 6 lần xếp lại. Việc xếp lại sử dụng `src.reschedule.reschedule`, với chiến lược `single` và giới hạn solver theo `configs/default.json` (hiện là 45 giây), giải hai bước: xếp lại cục bộ rồi giải trên toàn lịch (mục 6.4, model_spec A.14).

`total_time_sec` đo từ ngay trước lúc gọi hàm `reschedule` đến khi hàm trả kết quả, bao gồm đọc dữ liệu, dựng mô hình, giải, hậu xử lý và ghi lịch ra JSON. Thời gian tạo lịch ban đầu không tính vào phép đo xếp lại.

Mỗi kịch bản được đánh giá theo hai tiêu chí riêng.

Thời gian (KPI dưới 60 giây trong scope) đạt khi đồng thời thỏa mãn:

- Trạng thái `FEASIBLE` hoặc `OPTIMAL`.
- Không có vi phạm ràng buộc cứng (`violations = 0`).
- `total_time_sec < 60` giây.

Chất lượng đạt khi thời gian đạt và Z của lịch mới không tăng quá 10% so với lịch cũ (`objective_after <= 1,1 × objective_before`). Tiêu chí này được thêm vì chỉ đo thời gian thì một lần xếp lại xáo trộn gần hết lịch vẫn được tính là đạt. Ngưỡng 10% do nhóm tự chọn: một sự cố nhỏ (một phòng, một giảng viên) chỉ nên ảnh hưởng một phần nhỏ của lịch. Bảng kết quả ghi kèm số lượt thay đổi và số sinh viên bị ảnh hưởng để người đọc tự đánh giá mức xáo trộn.

## 3. Cách chạy thực nghiệm

Chạy các lệnh sau trong PowerShell tại thư mục gốc dự án:

```powershell
py -m pip install -r requirements.txt
py -m pytest -v

py experiments/perf.py
py experiments/reschedule_perf.py
py experiments/update_report.py
```

Script lưu kết quả sau mỗi lần chạy và bỏ qua các tổ hợp đã có trong CSV, nên có thể tiếp tục sau khi gián đoạn. Muốn chạy lại toàn bộ và thay thế kết quả cũ, dùng tùy chọn `--force` tương ứng.

Nên chạy `perf.py` trước để script xếp lại dùng cùng lịch nền seed `0`.

### Các tệp kết quả

| Đường dẫn                            | Nội dung                            |
| ------------------------------------ | ----------------------------------- |
| `experiments/results/perf.csv`       | Kết quả 30 lượt giải, 14 cột        |
| `experiments/results/reschedule.csv` | Kết quả 6 kịch bản xếp lại, 13 cột  |
| `experiments/README.md`              | Phương pháp, kết quả và đánh giá    |
| `docs/model_spec.md` (A.13)          | Bảng tóm tắt và kết luận            |
| `output/perf/`                       | Lịch giải chi tiết và thông tin máy |
| `output/reschedule_perf/`            | Lịch gốc và lịch sau sự cố          |

## 4. Môi trường thực nghiệm

Thông tin máy được ghi tại `output/perf/machine.json` và cập nhật tự động vào đây sau khi chạy `experiments/update_report.py`. Đây là máy đo `perf.csv`; `reschedule.csv` được đo lại trên một máy khác (mục 6.4).

<!-- EXPERIMENT_MACHINE_BEGIN -->

- CPU: 11th Gen Intel(R) Core(TM) i5-11400H @ 2.70GHz (12 luồng logic)
- RAM: 15.73 GB
- Hệ điều hành: Windows-11-10.0.26300-SP0; Python: 3.13.7
- Giới hạn mỗi lượt: 300 giây; CP-SAT 8 workers; CBC một luồng.
<!-- EXPERIMENT_MACHINE_END -->

## 5. Kết quả thực nghiệm

Các bảng dưới đây được tổng hợp trực tiếp từ `perf.csv` và `reschedule.csv` bằng `experiments/update_report.py`. Chỉ đưa ra kết luận chính thức khi số liệu đã được thu thập đầy đủ.

<!-- EXPERIMENT_RESULTS_BEGIN -->

Tiến độ: 30/30 lượt giải; 6/6 kịch bản xếp lại.

| Bộ dữ liệu | Phương pháp        | Nghiệm hợp lệ / lượt đo | OPTIMAL / lượt đo |        Z TB (min–max) | Thời gian TB (s) | Gap TB |
| ---------- | ------------------ | ----------------------: | ----------------: | --------------------: | ---------------: | -----: |
| toy        | cp-sat / single    |                     3/3 |               3/3 |    2391.0 (2391–2391) |             12.0 |  0.000 |
| toy        | cp-sat / two_phase |                     3/3 |               3/3 |    2391.0 (2391–2391) |              4.3 |  0.000 |
| toy        | pulp / single      |                     3/3 |               0/3 |    2391.0 (2391–2391) |            300.0 |      — |
| toy_gen    | cp-sat / single    |                     3/3 |               3/3 |    3650.0 (3650–3650) |             23.2 |  0.000 |
| toy_gen    | cp-sat / two_phase |                     3/3 |               0/3 |    3650.0 (3650–3650) |              8.4 |  0.005 |
| toy_gen    | pulp / single      |                     3/3 |               0/3 |    3670.0 (3650–3710) |            300.2 |      — |
| medium     | cp-sat / single    |                     3/3 |               0/3 | 14994.7 (13609–16251) |            300.7 |  1.000 |
| medium     | cp-sat / two_phase |                     3/3 |               0/3 | 13050.3 (12268–14231) |            240.8 |  1.000 |
| large      | cp-sat / single    |                     3/3 |               0/3 | 43494.0 (41950–46318) |            302.1 |  1.000 |
| large      | cp-sat / two_phase |                     3/3 |               0/3 | 38758.0 (37660–40018) |            242.6 |  1.000 |

Dấu «—» biểu thị thiếu giá trị để tính, không phải bằng 0. Thời gian trung bình tính trên các lượt đã ghi; Z/gap chỉ tính từ nghiệm hợp lệ. Cận dưới âm được kẹp về 0 vì Z không âm, nên gap = 1 nghĩa là chưa chứng minh được gì.

### Fallback của `two_phase`

`S04` ghi nhận pha 2 không tìm được nghiệm và đã thử chuyển sang `single`; không đồng nghĩa fallback đã tìm được nghiệm. Khi đánh giá hai pha thuần túy, cần tách riêng các lượt này.

- `toy`: 0/3 lượt có thông báo `S04`.
- `toy_gen`: 0/3 lượt có thông báo `S04`.
- `medium`: 0/3 lượt có thông báo `S04`.
- `large`: 0/3 lượt có thông báo `S04`.

### Lựa chọn chiến lược

- medium: đề xuất `two_phase` (single 3/3 nghiệm hợp lệ, two_phase 3/3; Z TB 14994.7 / 13050.3; gap TB 1.000 / 1.000; thời gian TB 300.7s / 240.8s).
- large: đề xuất `two_phase` (single 3/3 nghiệm hợp lệ, two_phase 3/3; Z TB 43494.0 / 38758.0; gap TB 1.000 / 1.000; thời gian TB 302.1s / 242.6s).

### Xếp lại khi có sự cố

Hai tiêu chí được đánh giá riêng. Thời gian: có lịch hợp lệ và tổng thời gian dưới 60 giây (KPI trong scope). Chất lượng: Z của lịch mới không tăng quá 10% so với lịch cũ.

| Bộ dữ liệu | Kịch bản           | Trạng thái | Tổng thời gian (s) |         Z trước → sau | Lượt thay đổi / dời ca | SV bị ảnh hưởng | Thời gian | Chất lượng |
| ---------- | ------------------ | ---------- | -----------------: | --------------------: | ---------------------: | --------------: | --------- | ---------- |
| medium     | room_one_period    | FEASIBLE   |             42.551 | 12507 → 12507 (+0.0%) |                  1 / 0 |              27 | ĐẠT       | ĐẠT        |
| medium     | lecturer_whole_day | FEASIBLE   |             44.064 | 12507 → 12507 (+0.0%) |                  1 / 0 |               0 | ĐẠT       | ĐẠT        |
| medium     | three_simultaneous | FEASIBLE   |             45.744 | 12507 → 12527 (+0.2%) |                  3 / 0 |              56 | ĐẠT       | ĐẠT        |
| large      | room_one_period    | FEASIBLE   |             46.083 | 42246 → 42262 (+0.0%) |                  1 / 0 |              16 | ĐẠT       | ĐẠT        |
| large      | lecturer_whole_day | FEASIBLE   |             43.597 | 42246 → 42246 (+0.0%) |                  2 / 0 |               0 | ĐẠT       | ĐẠT        |
| large      | three_simultaneous | FEASIBLE   |             47.169 | 42246 → 42432 (+0.4%) |                  2 / 0 |              83 | ĐẠT       | ĐẠT        |

Kết luận xếp lại trên large: đạt KPI dưới 60 giây trên cả ba kịch bản đã đo; giữ được chất lượng lịch ở cả ba kịch bản.

Giới hạn: mỗi cấu hình solver được đo với ba seed; mỗi kịch bản xếp lại chỉ đo một lần. Kết quả phụ thuộc môi trường máy và dữ liệu thực nghiệm.

<!-- EXPERIMENT_RESULTS_END -->

## 6. Đánh giá và kết luận

### 6.1. `two_phase` so với `single`

Trên `medium` và `large`, cùng seed thì `two_phase` luôn cho Z thấp hơn `single`:

| Bộ dữ liệu                        | Seed 0        | Seed 1        | Seed 2        | Z TB         |
| --------------------------------- | ------------- | ------------- | ------------- | ------------ |
| `medium` (`single` / `two_phase`) | 13609 / 12268 | 16251 / 14231 | 15124 / 12652 | thấp hơn 13% |
| `large` (`single` / `two_phase`)  | 46318 / 37660 | 42214 / 40018 | 41950 / 38596 | thấp hơn 11% |

Số sinh viên thi nhiều môn trong một ngày cũng ít hơn: 2–7 so với 17–23 trên `medium`, 38–54 so với 45–76 trên `large`.

`two_phase` đạt kết quả này dù chỉ dùng khoảng 241 trong 300 giây. Theo A.7, pha 1 được tối đa 80% thời gian, còn pha 2 (chỉ phân giám thị trên lịch đã cố định) xong trong vài giây, nên khoảng 60 giây còn lại không được dùng. Cho pha 1 dùng phần thời gian này là một hướng cải tiến.

Lý do `two_phase` tốt hơn: pha 1 không có biến giám thị nên mô hình nhỏ hơn nhiều, và không bị chậm bởi các lời giải tương đương sinh ra khi đổi chỗ các giám thị rảnh cùng lúc (A.7, A.13). Không lần chạy nào phải chuyển sang `single` (không có thông báo `S04`).

Trên dữ liệu nhỏ, `two_phase` chứng minh được tối ưu `toy` trong khoảng 4 giây, so với 12 giây của `single`. Trên `toy_gen`, `two_phase` cho cùng Z = 3650 với `single` nhưng chỉ là `FEASIBLE`: cận dưới của pha 1 là 3630 vì pha 1 bỏ A-S5, mà lịch tối ưu có A-S5 = 1 (trọng số 20), nên cận không bao giờ chạm 3650.

Trên `medium` và `large`, cận dưới của cả hai chiến lược đều âm, nên gap bằng 1: không lần nào chứng minh được gì về chất lượng lời giải. Vì vậy chỉ so sánh hai chiến lược bằng Z, không bằng gap. (Đã sửa sau đợt đo này: cận dưới báo ra nay lấy max với cận tĩnh của `src/bounds.py`, nên không còn âm; gap đo lại khoảng 0,89 với `medium` và 0,96 với `large`, xem mục "Bổ sung" cuối file.) Dao động giữa các seed khá lớn (`two_phase` trên `medium`: 12268–14231), nên số lần chạy cho mỗi tổ hợp không nên ít hơn 3.

### 6.2. CP-SAT so với PuLP/CBC

| Bộ dữ liệu | CP-SAT                                                | PuLP/CBC                                                       |
| ---------- | ----------------------------------------------------- | -------------------------------------------------------------- |
| `toy`      | Z = 2391, chứng minh tối ưu trong 4–14 giây           | Z = 2391, chạy hết 300 giây, không chứng minh được tối ưu      |
| `toy_gen`  | Z = 3650, `single` chứng minh tối ưu trong 18–26 giây | Z = 3650, 3650, 3710; chạy hết 300 giây, không chứng minh được |
| `medium`   | Lời giải hợp lệ trong 300 giây                        | Không tìm được lời giải nào (A.13)                             |

CBC tìm được lời giải tốt cho dữ liệu nhỏ, nhưng có lần trên `toy_gen` dừng ở 3710 thay vì 3650 (kém 1,6%). CBC không dùng seed, nên khác biệt giữa ba lần đo là do thời điểm dừng. Nguyên nhân CBC yếu hơn đã phân tích ở A.13: nới lỏng tuyến tính của mô hình cho cận dưới yếu nên nhánh và cận phải duyệt rất nhiều nút, CBC chạy một luồng; còn CP-SAT dùng 8 luồng, kết hợp lan truyền ràng buộc và học mệnh đề. PuLP/CBC chỉ có vai trò đối chứng: kiểm tra hai cài đặt độc lập của cùng một mô hình cho cùng giá trị tối ưu.

### 6.3. Chiến lược được chọn

- `medium` và `large`: dùng `two_phase`.
- Dữ liệu nhỏ: giữ `single`, vì chứng minh được tối ưu trong vài chục giây.

Mặc định trong `configs/default.json` nay là `auto`: từ 15 môn trở lên dùng `two_phase`, ít hơn dùng `single` (model_spec A.7). Vì vậy `toy` vẫn giải bằng `single` và các kiểm thử dựa trên lời giải tối ưu 2391 không đổi, còn `medium`/`large` tự dùng `two_phase` như kết luận ở trên.

### 6.4. Xếp lại khi có sự cố

Lần đo đầu tiên (máy của Khỏe, lịch nền `large` có Z = 37660) dùng cách xếp lại cũ: giải trên toàn lịch, chỉ dùng lịch cũ làm gợi ý. Cả 6 kịch bản đều dưới 60 giây, nhưng kịch bản ba sự cố cùng lúc trên `large` cho lịch gần như mới hoàn toàn: Z tăng từ 37660 lên 108280, 98 lượt thay đổi, 39 lượt dời ca, 999 trong 1000 sinh viên bị ảnh hưởng.

Vì vậy cách xếp lại được sửa thành hai bước (model_spec A.14):

1. Xếp lại cục bộ: chỉ mở lại các môn có lượt dùng phòng hoặc giám thị vừa báo bận, các môn khác giữ nguyên như lịch cũ. Nếu vô nghiệm thì mở rộng sang các môn thi cùng ngày với sự cố, cuối cùng là toàn bộ lịch.
2. Với thời gian còn lại, giải trên toàn lịch với lời giải bước 1 làm gợi ý. Lời giải bước 2 chỉ được dùng khi tổng Z + chi phí thay đổi thấp hơn.

Bảng ở mục 5 là kết quả đo lại sau khi sửa, trên máy của Minh (Intel Core i7-1165G7, 8 luồng logic, 15,8 GB RAM, Python 3.12.10). Lịch nền được tạo lại bằng `two_phase` seed 0 trên máy này (`medium` Z = 12507, `large` Z = 42246), nên sự cố được chọn khác với lần đo đầu.

So sánh trên cùng lịch nền và cùng ba sự cố của `large` (phòng E3-LAB2 ca 1, phòng G2-103 ca 1, giảng viên GV01 cả ngày 14/12):

| Cách xếp lại                      | Lượt thay đổi (dời ca) | SV bị ảnh hưởng | Z             | Tổng Z + chi phí thay đổi | Thời gian |
| --------------------------------- | ---------------------- | --------------- | ------------- | ------------------------- | --------- |
| Cũ: toàn lịch, gợi ý bằng lịch cũ | 77 (27)                | 985             | 42246 → 59094 | 90894                     | 46 giây   |
| Mới, riêng bước 1                 | 2 (0)                  | 83              | 42246 → 42432 | 42792                     | 12 giây   |

Bước 1 mở lại 2 trong 60 môn, nên mô hình còn rất ít biến tự do và CP-SAT chứng minh được tối ưu trong phạm vi đó. Trên `medium`, hai cách cho cùng một lịch (3 lượt thay đổi, 56 sinh viên), nhưng bước 1 xong trong 9,5 giây so với 38 giây của cách cũ. Trên `toy`, bước 2 tìm được lời giải tốt hơn lời giải cục bộ và chứng minh tối ưu, nên kết quả giống hệt cách cũ.

Sau khi sửa, cả 6 kịch bản đạt cả hai tiêu chí: 42–47 giây, Z tăng không quá 0,5%, 1–3 lượt thay đổi, không lượt nào bị dời ca. Ở cả 6 kịch bản, bước 2 không tìm được lời giải tốt hơn bước 1 trong thời gian còn lại. Tổng thời gian vẫn gần 45 giây vì bước 2 chạy hết phần thời gian còn lại, dù lời giải cuối cùng đã có sau 10–12 giây. Trạng thái được báo là `FEASIBLE`, vì lời giải cục bộ chỉ chứng minh tối ưu trong phạm vi đã mở lại.

Hướng cải tiến: trả lời giải bước 1 cho người dùng ngay, rồi để bước 2 chạy tiếp và chỉ thông báo khi tìm được lịch tốt hơn.

### 6.5. Giới hạn

`perf.csv` được đo trên máy của Khỏe (mục 4), `reschedule.csv` trên máy của Minh (mục 6.4); mỗi kịch bản xếp lại chỉ chạy một lần. Vì vậy chúng phản ánh hiệu năng của các lần chạy đã đo, không phải bảo đảm cho mọi dữ liệu và môi trường triển khai.

## 7. Độ nhạy trọng số (MINH-4)

Mục đích: trả lời câu hỏi thứ 5 của Daskin cho bài toán A, tức là lời giải thay đổi thế nào khi các trọng số và tham số thay đổi. Cụ thể có ba câu hỏi:

1. Trọng số nào làm lịch thay đổi nhiều nhất?
2. Thêm hoặc bớt một lượt thi (A-S6) thì sinh viên được hoặc mất bao nhiêu?
3. Trọng số mặc định trong `configs/default.json` có hợp lý không?

### Cách chạy

Từ thư mục gốc của repo:

```
py -3.12 -m experiments.sensitivity                       # chạy tất cả 65 lần, khoảng 2 giờ 30 phút
py -3.12 -m experiments.sensitivity --only weight noise   # chỉ chạy một số thí nghiệm
py -3.12 -m experiments.sensitivity --dataset toy_gen     # chỉ chạy trên một bộ dữ liệu
py -3.12 -m experiments.sensitivity --list                # in các lần chạy còn thiếu, không chạy
```

Mỗi lần chạy ghi ngay một dòng vào `results/sensitivity.csv`. Chạy lại thì các lần đã có trong file được bỏ qua, nên bị ngắt giữa chừng chỉ cần chạy lại lệnh cũ. Script kiểm tra từng lịch: nếu có vi phạm ràng buộc cứng hoặc điểm phạt của solver không khớp với điểm tính lại từ lịch thì dừng ngay, không ghi số sai. Cả 65 lần chạy đều qua kiểm tra này.

Các cột của `results/sensitivity.csv`:

| Cột                                                                                               | Ý nghĩa                                                                                                                     |
| ------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `experiment`, `parameter`, `value`                                                                | Thí nghiệm, trọng số hoặc tham số được đổi, giá trị đã dùng (với `weight` là hệ số nhân)                                    |
| `dataset`, `strategy`, `seed`                                                                     | Bộ dữ liệu, chiến lược giải, `random_seed` của CP-SAT                                                                       |
| `status`, `objective`                                                                             | Trạng thái và giá trị hàm mục tiêu                                                                                          |
| `A-S1` ... `A-S6`                                                                                 | Điểm phạt từng ràng buộc mềm (chưa nhân trọng số)                                                                           |
| `students_multi_exam_day`, `avg_gap_days`, `proctor_load_range`, `num_sittings`, `seat_fill_rate` | KPI của lịch                                                                                                                |
| `solve_time_sec`                                                                                  | Thời gian giải                                                                                                              |
| `sittings_moved`, `students_affected`, `change_cost`, `A-R1` ... `A-R4`                           | Chỉ có ở thí nghiệm xếp lại: số lượt bị dời ca, số sinh viên bị ảnh hưởng, chi phí thay đổi và điểm phạt từng loại thay đổi |

Với thí nghiệm xếp lại, `objective` là tổng phạt mềm Z của lịch mới. Hàm mục tiêu khi xếp lại là Z cộng `change_cost` (model_spec A.14).

### Thiết kế

| Thí nghiệm          | Bộ dữ liệu                        | Nội dung                                                                             | Số lần |
| ------------------- | --------------------------------- | ------------------------------------------------------------------------------------ | ------ |
| `noise`             | toy_gen (3 seed), medium (3 seed) | Cấu hình mặc định, chỉ đổi seed                                                      | 6      |
| `weight`            | toy_gen                           | Nhân từng trọng số A-S1..A-S6 với 0; 0,5; 2; 5                                       | 24     |
| `tradeoff`          | toy_gen; medium (3 seed)          | A-S6 = 0, 50, 100, 200, 400, 800 (toy_gen); 0, 200, 800, 1600 (medium)               | 18     |
| `param`             | toy_gen; medium (3 seed)          | `forbid_own_course` = true; `proctors_per_room` = 3                                  | 8      |
| `time_limit`        | medium (3 seed)                   | Giới hạn 900 giây thay vì 300 giây                                                   | 3      |
| `reschedule_weight` | toy                               | Sự cố phòng G2-LAB1 ngày 2026-12-15 ca 3; A-R1 = 200, 1000, 5000; A-R3 = 10, 50, 200 | 6      |

Lý do chọn bộ dữ liệu, rút ra từ các lần chạy thử:

- toy quá chật: chỉ có một phòng máy nên mọi cách xếp đều cần cùng số lượt thêm, và lịch gần như không phản ứng với trọng số. Bộ này chỉ dùng cho thí nghiệm xếp lại, vì đã có lịch tham chiếu.
- toy_gen giải được tối ưu (OPTIMAL) trong 5 đến 170 giây, nên mọi khác biệt giữa các cấu hình là do trọng số. Đây là bộ chính để đo độ nhạy.
- medium chỉ đạt FEASIBLE trong 300 giây (chiến lược two_phase), nên chỉ dùng để xem xu hướng.

Hệ số 0,5 được cài bằng cách giữ nguyên trọng số đang xét và nhân các trọng số khác với 2, vì CP-SAT chỉ nhận số nguyên (A-S4 = 1 không chia đôi được). Cách này cho cùng lời giải tối ưu, chỉ có `objective` lớn gấp đôi.

### Độ tin cậy của số liệu

Kiểm tra theo lý thuyết. Khi lời giải là tối ưu, tăng trọng số của một tiêu chí thì điểm phạt của tiêu chí đó không được tăng. Trên toy_gen, cả sáu trọng số đều thỏa điều này:

| Hệ số                           | 0   | 0,5 | 1   | 2   | 5   |
| ------------------------------- | --- | --- | --- | --- | --- |
| Phạt A-S1 khi đổi trọng số A-S1 | 65  | 0   | 0   | 0   | 0   |
| Phạt A-S2 khi đổi trọng số A-S2 | 128 | 113 | 113 | 113 | 80  |
| Phạt A-S5 khi đổi trọng số A-S5 | 3   | 1   | 1   | 1   | 1   |
| Phạt A-S6 khi đổi trọng số A-S6 | 2   | 1   | 1   | 1   | 1   |

A-S3 luôn bằng 0 và A-S4 luôn bằng 40.

Kiểm tra theo seed:

- toy_gen: ba seed cho cùng một lịch (objective 3650), nên số liệu tin được hoàn toàn.
- medium: ở cấu hình mặc định, ba seed cho 12072, 11805 và 15291. Số sinh viên thi hai môn cùng ngày lần lượt là 7, 6 và 29. Ở các cấu hình khác, các seed lệch nhau 8% đến 35%. Có thêm bằng chứng là solver chưa tìm được tối ưu: lịch tìm được khi đặt A-S6 = 0, chấm lại theo trọng số mặc định, được 11972 điểm, tốt hơn lịch chạy với trọng số mặc định ở seed 0 (12072).
- Cho medium thêm thời gian không giúp gì:

  | Seed | 300 giây | 900 giây |
  | ---- | -------- | -------- |
  | 0    | 12072    | 12075    |
  | 1    | 11805    | 11082    |
  | 2    | 15291    | 15453    |

  Seed 2 vẫn kém dù có gấp ba thời gian. Vì vậy chất lượng phụ thuộc vào hướng tìm kiếm ban đầu nhiều hơn là vào thời gian. Giả thuyết, chưa kiểm chứng: pha 1 của two_phase chốt ngày thi sớm, và pha 2 không sửa được một cách chia ngày xấu. Chạy 3 seed, mỗi seed 5 phút, rồi lấy lịch tốt nhất (11805) cho kết quả tốt hơn chạy một seed trong 15 phút.

Lịch có nhiều tối ưu: ở thí nghiệm xếp lại, các lịch có cùng tổng điểm nhưng số sinh viên thi hai môn cùng ngày khác nhau, từ 3 đến 5. Vì vậy KPI chỉ được so sánh khi điểm phạt khác nhau.

Quy ước dùng số liệu: với toy_gen thì dùng số cụ thể. Với medium chỉ nêu xu hướng khi cả ba seed cùng chiều, và báo trung bình kèm khoảng dao động.

### Kết quả

#### Câu 1: trọng số nào nhạy nhất

Trên toy_gen (objective mặc định 3650, 6 lượt thi, không sinh viên nào thi hai môn cùng ngày):

| Trọng số                  | Đặt về 0                                                  | Nhân 0,5 hoặc 2 | Nhân 5                                                      |
| ------------------------- | --------------------------------------------------------- | --------------- | ----------------------------------------------------------- |
| A-S1 (thi cùng ngày)      | 47 sinh viên thi hai môn cùng ngày                        | không đổi       | không đổi                                                   |
| A-S2 (giãn cách)          | phạt A-S2 tăng từ 113 lên 128                             | không đổi       | 33 sinh viên bị dồn hai môn vào cùng ngày, A-S2 giảm còn 80 |
| A-S3 (chia phòng)         | không đổi                                                 | không đổi       | không đổi                                                   |
| A-S4 (chỗ trống)          | không đổi                                                 | không đổi       | không đổi                                                   |
| A-S5 (công bằng giám thị) | chênh lệch tải giám thị tăng từ 1 lên 3                   | không đổi       | không đổi                                                   |
| A-S6 (số lượt)            | thêm 1 lượt (7 lượt), tỷ lệ lấp chỗ giảm từ 89% xuống 82% | không đổi       | không đổi                                                   |

A-S1 và A-S2 là hai trọng số nhạy nhất, và chúng kéo nhau. Ví dụ một sinh viên thi ba môn vào ba ngày liên tiếp bị phạt A-S2 hai lần. Nếu dồn hai môn vào một ngày và bỏ trống ngày giữa thì A-S2 chỉ còn phạt một lần, nhưng A-S1 bị phạt thêm một lần. Lý thuyết dự đoán lịch bắt đầu dồn môn khi trọng số A-S2 lớn hơn A-S1 = 100. Thực nghiệm thấy lịch đổi giữa 60 (nhân 2) và 150 (nhân 5), khớp với dự đoán.

A-S3 và A-S4 không làm lịch thay đổi trên toy_gen, vì phòng đủ rộng để không phải chia lượt. Đây là giới hạn của dữ liệu, không có nghĩa là hai trọng số này thừa.

#### Câu 2: một lượt thi đổi được bao nhiêu cho sinh viên

Trên toy_gen, lượt thi thứ 7 chỉ giảm được 2 đơn vị A-S2 (60 điểm), nhưng làm tăng 30 chỗ trống (A-S4). Tính ra, mở thêm lượt chỉ có lợi khi trọng số A-S6 nhỏ hơn 30. Thực nghiệm khớp: A-S6 = 0 cho 7 lượt, còn A-S6 từ 50 đến 800 đều cho 6 lượt.

Trên medium (trung bình 3 seed, trong ngoặc là khoảng dao động):

| A-S6           | Số lượt    | Phạt A-S2     | Sinh viên thi hai môn cùng ngày |
| -------------- | ---------- | ------------- | ------------------------------- |
| 0              | 52 (52-52) | 252 (201-294) | 5 (2-9)                         |
| 200 (mặc định) | 51 (50-52) | 208 (193-224) | 14 (6-29)                       |
| 800            | 44 (37-48) | 367 (286-498) | 10 (5-20)                       |
| 1600           | 45 (42-47) | 350 (319-407) | 8 (2-19)                        |

Xu hướng mà cả ba seed cùng đồng ý: tăng A-S6 lên 800 trở lên thì bớt được 6 đến 7 lượt, đổi lại phạt A-S2 tăng khoảng 150. Mỗi lượt bớt đi tương ứng khoảng 20 đến 25 lần sinh viên phải thi hai môn trong hai ngày liền nhau. Con số này chỉ là ước lượng thô, vì điểm A-S6 = 0 không theo xu hướng (nhiều lượt hơn mà A-S2 lại cao hơn mặc định), do solver chưa đạt tối ưu. Số sinh viên thi hai môn cùng ngày dao động quá lớn giữa các seed nên không kết luận được.

#### Tham số

| Tham số (medium, 3 seed)   | Số lượt    | Phạt A-S2     | Sinh viên thi hai môn cùng ngày |
| -------------------------- | ---------- | ------------- | ------------------------------- |
| Mặc định                   | 51 (50-52) | 208 (193-224) | 14 (6-29)                       |
| `proctors_per_room` = 3    | 49 (47-51) | 295 (262-327) | 34 (29-44)                      |
| `forbid_own_course` = true | 50 (49-52) | 232 (210-259) | 21 (9-28)                       |

Thêm giám thị thứ ba cho mỗi phòng làm giãn cách xấu đi rõ rệt: khoảng A-S2 tách hẳn khỏi khoảng mặc định. Nhiều khả năng là do mỗi phòng cần thêm giám thị, nên mỗi ca mở được ít phòng hơn và các môn phải trải ra sát nhau hơn. Cấm giảng viên coi thi môn mình dạy không cho khác biệt rõ, nên quy định này gần như không tốn chi phí. Trên toy_gen, cả hai tham số đều không làm lịch thay đổi.

#### Trọng số xếp lại

Sự cố trên toy buộc phải dời đúng 1 lượt (A-R1 = 1), nên A-R1 = 200, 1000 hay 5000 đều cho cùng lịch. Vai trò của A-R1 là ngăn dời ca khi không bắt buộc.

| A-R3          | Chi phí thay đổi | Sinh viên đổi lượt (A-R3) | Phạt A-S1 | Z    |
| ------------- | ---------------- | ------------------------- | --------- | ---- |
| 10            | 1290             | 17                        | 5         | 2601 |
| 50 (mặc định) | 1970             | 17                        | 5         | 2601 |
| 200           | 3320             | 11                        | 11        | 3021 |

Bớt được 6 sinh viên phải đổi lượt thì Z tăng 420 điểm, chủ yếu do thêm 6 cặp môn thi cùng ngày. Vì vậy ngưỡng đổi chiều nằm ở A-R3 khoảng 70. Mặc định 50 nằm dưới ngưỡng, nên solver ưu tiên giữ lịch tốt và chấp nhận chuyển sinh viên. Mặc định khá gần ngưỡng, và đây là lựa chọn của phòng đào tạo: ít xáo trộn hơn hay ít sinh viên thi cùng ngày hơn.

#### Câu 3: trọng số mặc định có hợp lý không

Có:

- Lịch vững với sai số trọng số: nhân bất kỳ trọng số nào với 0,5 hoặc 2 (12 lần chạy), lịch toy_gen vẫn giữ nguyên. Không cần chọn trọng số thật chính xác.
- Tỷ lệ A-S1 : A-S2 = 100 : 30 giữ đúng thứ tự ưu tiên "tránh thi cùng ngày trước, giãn cách sau", và còn xa ngưỡng đổi chiều 100 : 100.
- A-S6 = 200 nằm xa ngưỡng 30 trên toy_gen, nên không mở lượt thừa. Trường muốn gom ca mạnh hơn thì tăng A-S6, đổi lại sinh viên phải thi sát ngày hơn.
- A-R3 = 50 ưu tiên chất lượng lịch khi xếp lại.

Theo các bên liên quan: sinh viên chịu ảnh hưởng của A-S1, A-S2 và A-R3; giảng viên coi thi chịu ảnh hưởng của A-S5 và `proctors_per_room`; phòng đào tạo chịu ảnh hưởng của A-S6 (số lượt, số đề) và A-S4 (sử dụng phòng).

Quyết định: giữ nguyên toàn bộ trọng số mặc định. Kết quả không cho thấy cần đổi, và giữ nguyên thì lịch tham chiếu `tests/reference/toy_schedule.json` (objective 2391) cùng các kiểm thử dựa trên nó vẫn đúng.

### Giới hạn và hướng cải tiến

- Hàm mục tiêu là tổng có trọng số, nên chỉ thấy được các điểm lồi trên đường đánh đổi. Phương pháp ε-constraint (giới hạn số lượt rồi tối ưu phần còn lại) sẽ cho đường đánh đổi đầy đủ hơn.
- toy quá chật, toy_gen quá nhỏ để A-S3 và A-S4 có tác động. Cần dữ liệu có phòng chật hơn để đo hai trọng số này.
- medium chưa đạt tối ưu, các seed lệch nhau tới khoảng 30%, và tăng thời gian từ 300 lên 900 giây không cải thiện. Hướng cải tiến: chạy nhiều seed song song rồi lấy lịch tốt nhất, hoặc xem lại cách pha 1 của two_phase chia ngày.
- Có nhiều lịch cùng tổng điểm nhưng KPI khác nhau. Có thể thêm một tiêu chí phụ để chọn giữa chúng.

## Bài toán B — KHOE-5: lịch phòng học/phòng máy

### Cách chạy và khả năng tái lập

Chạy tại gốc repository, sau khi cài `python -m pip install -r requirements.txt`:

```bash
python -m src.generator --size medium_b --seed 1 --out data/medium_b
python -m src.generator --size large_b --seed 1 --out data/large_b
python -m src.run --problem B --data data/toy_b --config configs/problem_b.json
python -m src.run --problem B --data data/medium_b --config configs/problem_b.json
python -m src.run --problem B --data data/large_b --config configs/problem_b.json
python -m experiments.perf_b --seeds 0 1 2 --time-limit 300 --workers 8 --out experiments/results_b_local
python -m pytest tests/test_room_solver.py tests/test_generator_b.py tests/test_data_loader_b.py tests/test_validator_b.py -q
```

Trong PowerShell, có thể dùng `py -m` thay cho `python -m`. Hai bộ dữ liệu B đã có sẵn;
chỉ cần chạy generator khi muốn sinh lại dữ liệu. Khi dùng `--out experiments/results_b_local`,
chép toàn bộ nội dung thư mục này vào `experiments/results/` để đồng bộ CSV, JSON và metadata
trước khi bàn giao. Các lệnh sinh dữ liệu không dùng để ghi đè `data/toy_b`.

`src.generator.generate` nhận thêm `medium_b`, `large_b`, ủy quyền cho `src.generator_b`.
Hai bộ B dùng nguyên byte `rooms.csv`, `lecturers.csv` của bộ A tương ứng; `exam_capacity`
không được dùng làm sức chứa học. Seed sinh dữ liệu là **1**, cố định trong toàn bộ thực nghiệm.
Cột `seed` trong hai CSV là **random_seed của CP-SAT**, không phải ba bộ dữ liệu được sinh lại.
Nếu thay dữ liệu, phải chạy lại cả hai thí nghiệm; `manifest_b.json` lưu hash đầu vào, phiên bản
và cấu hình; `runs_b/` lưu toàn bộ 15 kết quả JSON. Sáu lịch B-S4=30 của phép so sánh được dùng
lại từ lượt hiệu năng tương ứng, không giải lại để chọn lịch có lợi hơn.

Kết quả dưới đây được chạy trên Windows, Python 3.13, OR-Tools CP-SAT 9.15.6755,
8 worker. Mỗi lượt có ngân sách 300 giây. Cùng seed sinh sẽ có cùng CSV;
CP-SAT nhiều worker có thể cho lịch hoặc thời gian khác nhau khi chạy lại. Thời gian đo là
đồng hồ thực từ lúc bắt đầu `solve`, gồm dựng mô hình, gọi solver và trích xuất lời giải.
Không gồm đọc CSV, ghi JSON hay validator. Solver chỉ nhận phần ngân sách còn lại sau dựng
mô hình, và kiểm tra deadline trong các vòng dựng. Việc dừng CP-SAT và hệ điều hành có thể
có sai số thời gian nhỏ; không phải bảo đảm thời gian thực cứng.

### Thiết kế dữ liệu

| Bộ       | Lớp | Nhóm | Phòng máy / tổng phòng | Buổi máy / tổng buổi | Công suất máy không bận | Sử dụng máy cả tuần |
| -------- | --: | ---: | ---------------------: | -------------------: | ----------------------: | ------------------: |
| medium_b |  60 |    8 |                 3 / 10 |              48 / 89 |                      66 |              72,73% |
| large_b  | 120 |   16 |                 4 / 15 |             63 / 146 |                      88 |              71,59% |

Mỗi khóa/ngành được chia thành hai nhóm con. Nhóm con cùng học lớp lý thuyết chung nhưng học
TH1 hoặc TH2 riêng; không khai báo thêm nhóm cha gây hiểu nhầm quan hệ. Mỗi phòng có hai ca
bận, giảng viên có tối đa hai ca bận và ba ca không muốn dạy. Các file nguồn giảng viên giữ
nguyên cả người không coi thi: cờ `is_proctor` không hạn chế việc dạy ở B.

Bộ sinh dựng một lịch chứng kiến hợp lệ rồi lấy ca bận bên ngoài lịch đó, bảo đảm có nghiệm
và đủ ca bảo trì. Lịch chứng kiến được kiểm bằng validator độc lập, không truyền vào solver
làm hint và không được sử dụng để tính CSV hiệu năng. Việc sinh có chủ đích để bảo đảm khả
thi, nên các bộ này không đại diện cho tất cả cấu hình thực tế hoặc các ca gần vô nghiệm.
Tất cả PB1–PB7 đều không phát sinh thông báo trên hai bộ seed 1. Kiểm thử còn sinh seed 0,
1, 2, đối chiếu nguồn, kiểm tra tái lập và giải khả thi từng bộ.

### Kiểm chứng mô hình

- `toy_b`, ba seed: `OPTIMAL`, Z=355; P=(75, 1, 2, 1), 24 buổi, không vi phạm.
- Tăng B-S2 lên 150: `OPTIMAL`, Z=405; P=(75, 0, 3, 1).
- Sáu biến thể vô nghiệm B.12: cả sáu mô hình trả `INFEASIBLE`; kiểm thử loader kiểm tra mã
  PB1 (hai trường hợp), PB2, PB3, PB4, PB5 trên dữ liệu bị sửa tương ứng.
- Ca B.12 có hai lớp cùng nhóm, tổng 13 buổi nhưng hai giảng viên chỉ rảnh Thứ 2–4:
  `INFEASIBLE`; bỏ B-H5 hoặc B-H7 có lịch, bỏ B-H6 vẫn vô nghiệm.
- Các bài nhỏ được so với vét cạn độc lập, có cả trường hợp trọng số B-S4 bằng 0.
- Mọi lịch trong thực nghiệm đều qua validator B-H1–B-H7, điểm phạt và Z tính lại độc lập
  khớp kết quả solver. Không coi trạng thái `FEASIBLE` của bài toán tìm nghiệm là chứng minh
  tối ưu cho hàm mục tiêu gốc.

Giao diện chẩn đoán dành cho Minh:

```python
from src.room_solver import solve, RELAX_GROUPS
# RELAX_GROUPS = ("B-H5", "B-H7", "B-H6")
r = solve(instance, config, relax={"B-H5"}, optimize=False)
```

Bỏ B-H5 sẽ bỏ cả ca bận và xung đột giảng viên; bỏ B-H6 mở lại ca phòng bận;
bỏ B-H7 bỏ xung đột nhóm. Mỗi lớp vẫn tối đa một buổi/ca. Không thay đổi instance gốc.
Chỉ các nhóm này được phép bỏ; tên lạ báo ValueError. Lịch chẩn đoán có thể vi phạm nhóm
đã bỏ và không dùng làm lịch chính thức. CLI B hiện cung cấp lịch/validator/KPI; phần điều
phối chẩn đoán tự động của Minh sẽ gọi API này, không dùng `src.diagnose` của bài A.

### Hiệu năng: 3 bộ × 3 seed, ngân sách 300 giây

`results/perf_b.csv` có đúng các cột theo task. Gap là
`max(0, objective - best_bound) / max(1, abs(objective))`; 0 nghĩa là nghiệm đã chạm cận.

| Bộ       | Trạng thái (3 seed) |    Z | Gap | Thời gian trung bình | Khoảng thời gian | Vi phạm |
| -------- | ------------------- | ---: | --: | -------------------: | ---------------: | ------: |
| toy_b    | OPTIMAL × 3         |  355 |   0 |              0,057 s |    0,053–0,059 s |       0 |
| medium_b | OPTIMAL × 3         | 1357 |   0 |              2,279 s |    2,117–2,380 s |       0 |
| large_b  | OPTIMAL × 3         | 2521 |   0 |              8,727 s |    8,222–9,169 s |       0 |

Thời gian trong bảng được tổng hợp từ log chạy trên Windows, làm tròn đến ba chữ số
thập phân. Cả chín lượt mặc định đều đạt `OPTIMAL`, mục tiêu bằng cận dưới và gap bằng 0.
Các lượt giải đơn lẻ trước khi đo cũng có 0 vi phạm: toy_b gồm 24 buổi, medium_b 89 buổi
và large_b 146 buổi. Script thực nghiệm chỉ ghi nhận lượt thành công khi lịch qua validator.

Với large_b, cả ba lượt đều chứng minh tối ưu trong khoảng 8,222–9,169 giây, đạt yêu cầu
dưới 5 phút trên môi trường đo. Ngân sách 300 giây là giới hạn tối đa, không buộc solver
tiếp tục khi đã chứng minh tối ưu. Kết luận chỉ áp dụng cho dữ liệu và cấu hình này;
không suy rộng thành cam kết mọi bài toán 120 lớp đều có thời gian giải tương tự.

### Giá trị của B-S4 khi hỏng phòng máy

Với mỗi buổi máy, giả sử riêng phòng đang dùng hỏng đúng ca đó. Giữ nguyên các buổi còn lại;
chỉ tìm phòng máy khác đang trống, không bận và đủ máy. Mỗi sự cố độc lập, không cộng dồn.
`must_move` là số buổi không đổi trực tiếp sang phòng trống cùng ca được; phép đo không
thử hoán đổi nhiều buổi/phòng. Luôn kiểm tra `room_change_only + must_move = lab_sessions`.

Bảng là trung bình ba seed; số trong ngoặc là khoảng nhỏ nhất–lớn nhất.

| Bộ       | Trọng số B-S4 | Buổi máy | Đổi phòng được |   Phải dời ca | Ca vượt ngưỡng dự phòng |
| -------- | ------------: | -------: | -------------: | ------------: | ----------------------: |
| medium_b |             0 |       48 |  19,67 (18–21) | 28,33 (27–30) |           11,00 (11–11) |
| medium_b |            30 |       48 |  32,67 (32–33) | 15,33 (15–16) |              6,00 (6–6) |
| large_b  |             0 |       63 |  52,67 (51–54) |  10,33 (9–12) |              2,67 (2–3) |
| large_b  |            30 |       63 |  60,00 (60–60) |    3,00 (3–3) |              0,00 (0–0) |

Với medium_b, bật B-S4 giảm trung bình số buổi phải dời ca từ 28,33 xuống 15,33 trên 48
buổi máy, tức giảm 13 buổi, tương đương 45,9% so với khi tắt. Số ca vượt ngưỡng
dự phòng giảm từ 11 xuống 6. Cả ba seed đều cải thiện. Tổng 48 buổi máy vượt tổng ngưỡng
`sum(floor(0.85*m_t)) = 42`, nên P4 ít nhất 6 dù mức sử dụng cả tuần chỉ 72,73%.
Solver đạt đúng mức P4=6; không thể yêu cầu mọi ca đều giữ dự phòng theo ngưỡng này.

Với large_b, số buổi phải dời ca giảm trung bình từ 10,33 xuống 3 trên 63 buổi máy,
tương đương 71,0%. Khi tắt B-S4, ba seed lần lượt có 9, 10, 12 buổi phải dời ca;
khi bật đều còn 3 buổi. Số ca vượt ngưỡng giảm trung bình từ 2,67 xuống 0. Cả ba seed
đều cải thiện, và mọi ca đều đạt ngưỡng dự phòng khi bật B-S4.

Dù P4=0, large_b vẫn có ba buổi không thể đổi phòng trực tiếp vì phòng còn trống không
nhất thiết đủ máy. B-S4 chỉ đếm số phòng còn dự phòng, không bảo đảm dự phòng theo sĩ
số từng lớp. Vì vậy cần báo đồng thời chỉ số dự phòng theo ca và kết quả mô phỏng sự cố.

B-S4 không thay đổi hệ số sử dụng máy cả tuần vì tổng số buổi và công suất đã cố định;
nó thay đổi cách dàn các buổi theo ca. Hai bộ vẫn có mức sử dụng máy 72,73% và 71,59%.
Các lượt bật/tắt có hàm mục tiêu khác trọng số nên không so sánh trực tiếp tổng Z để kết
luận chất lượng. Với medium_b, Z khi bật là 1357 và khi tắt là 1177; với large_b, cả hai
cấu hình cùng Z=2521 nhưng mức dự phòng và khả năng đổi phòng khi sự cố khác nhau.

Kết quả ủng hộ giữ B-S4=30 làm cấu hình mặc định: số buổi phải dời ca giảm rõ rệt ở cả
hai bộ, nhất quán qua ba seed. Nếu cần bảo đảm phòng thay thế đủ máy cho mọi buổi, cần
mô hình dự phòng xét sức chứa hoặc bộ xếp lại theo B.9. Phép thử hiện tại chỉ đánh giá
đổi một phòng trực tiếp, không thử hoán đổi nhiều buổi; kết luận không đại diện cho mọi
bộ dữ liệu lịch học thực tế.

### Xem kết quả trên giao diện

Tab "Thực nghiệm → Thực nghiệm bài B" (`app/experiments_b.py`) đọc đúng hai file `perf_b.csv` và `lab_reserve_b.csv` ở trên,
không chạy solver. Thiếu cột bắt buộc thì bỏ qua cả file; dòng sai giá trị (số âm, không phải số,
`room_change_only + must_move` khác `lab_sessions`) bị bỏ qua kèm cảnh báo số dòng. Bảng so sánh ghép lượt
B-S4 = 0 với lượt B-S4 > 0 cùng bộ dữ liệu và seed, rồi lấy trung bình theo bộ dữ liệu. Không so sánh
objective giữa hai lượt vì hai hàm mục tiêu khác trọng số. Ô "Dùng dữ liệu mẫu tổng hợp" đọc
`experiments/samples/`, là số liệu bịa chỉ để xem giao diện, không phải kết quả đo.

## Bổ sung: cận dưới bài A, bộ căng tight_b, phân tích hàng đợi và tồn kho

Các số đo dưới đây chạy trên một máy 2 nhân (CP-SAT vẫn đặt 8 luồng như cấu hình), khác máy 8 luồng của các mục trên. Muốn so sánh trực tiếp với `perf.csv` thì phải chạy lại cả hai trên cùng một máy.

### Cận dưới và gap của bài A (`experiments/results/perf_bound.csv`)

Lệnh: `python -m experiments.bound_check --datasets medium large --strategies two_phase --seeds 0`.

| Dữ liệu | Z | Cận dưới báo ra | Cận tĩnh | Gap | Thời gian (s) |
|---|---:|---:|---:|---:|---:|
| `medium` | 14567 | 1598 | 1598 | 0,890 | 240,7 |
| `large` | 41770 | 1632 | 1632 | 0,961 | 242,5 |

- Trước đây cận dưới CP-SAT báo bị âm nên gap luôn bằng 1. Nay cận dưới là max(cận CP-SAT, cận tĩnh của `src/bounds.py`), luôn ≥ 0, và gap so sánh được giữa các lần chạy.
- Cận tĩnh chỉ chặn được P3, P4, P6 (phòng, chỗ trống, số lượt). Phần lớn Z của `medium`/`large` là P1, P2 (sinh viên thi dày), nên gap còn khoảng 0,9. Muốn thu hẹp gap cần cận cho P1, P2, ví dụ từ số môn tối thiểu mỗi sinh viên phải thi trong 12 ngày; đây là hướng phát triển.
- Thử đưa cận vào mô hình (khai báo P_k thành biến có cận dưới) đã bị loại: cùng máy, `medium`, `two_phase`, 150 giây, Z = 26826 so với 15201 của bản gốc. Bản cuối không đổi mô hình; đo lại cùng điều kiện được Z = 15977, chênh lệch so với 15201 là do CP-SAT nhiều luồng không tất định.

### Bộ căng tight_b (`experiments/results/tight_b/`)

Lệnh: `python -m experiments.perf_b --datasets tight_b --out experiments/results/tight_b --seeds 0`. Dữ liệu: tài nguyên của `medium`, 120 lớp, 20 nhóm, 167 buổi/tuần; phòng thường dùng 74%, phòng máy dùng 80% số ca rảnh (so với khoảng 40% và 73% của `medium_b`).

| B-S4 | Trạng thái | Z | Thời gian (s) | Buổi máy chỉ cần đổi phòng | Buổi máy phải dời ca | Ca không còn dự phòng |
|---:|---|---:|---:|---:|---:|---:|
| 30 | OPTIMAL | 2875 | 12,7 | 24 | 29 | 11 |
| 0 | OPTIMAL | 2545 | 13,4 | 15 | 38 | 14 |

Mô hình B vẫn chứng minh tối ưu trong khoảng 13 giây khi phòng dùng gần hết công suất, nên KPI "dưới 5 phút" vẫn đạt với dữ liệu căng. Ở mức tải này B-S4 vẫn có giá trị: số buổi máy phải dời ca khi hỏng phòng giảm từ 38 xuống 29.

### Hàng đợi và tồn kho (`src/service_analysis.py`)

Lệnh: `python -m src.service_analysis --data data/<bộ B>`. Tham số mặc định: 0,3 yêu cầu đột xuất mỗi ca, xác suất một phòng máy hỏng 5% mỗi ca, chi phí thiếu dự phòng 80 (B-R1 − B-R2), chi phí một ca phòng máy bỏ trống 15.

| Bộ | rho phòng máy | P(chờ) nếu không xếp lịch (Erlang C) | Chờ TB, M/M/c (ca) | Chờ TB, M/D/c xấp xỉ (ca) | Ca không còn phòng máy trống | Yêu cầu đột xuất bị từ chối/tuần (Erlang B) |
|---|---:|---:|---:|---:|---:|---:|
| `medium_b` | 72,7% | 53,3% | 0,71 | 0,36 | 6 | 3,05 |
| `tight_b` | 80,3% | 65,2% | 1,20 | 0,60 | 11 | 4,20 |

Một buổi học dài đúng một ca nên thời gian phục vụ cố định; M/M/c (phục vụ theo phân phối mũ) ước lượng chờ cao hơn thực tế, cột M/D/c dùng xấp xỉ Allen-Cunneen Wq(M/D/c) ≈ Wq(M/M/c)/2 (đúng chính xác khi c = 1). P(chờ) Erlang C cũng là của M/M/c nên chỉ là ước lượng. Erlang B không phụ thuộc phân phối thời gian phục vụ nên áp dụng trực tiếp.

- Erlang C: với cùng nhu cầu, nếu cấp phòng máy theo kiểu ai đến trước dùng trước thì hơn một nửa yêu cầu phải chờ. Lịch xếp trước bằng ILP đưa thời gian chờ về 0, đó là giá trị dịch vụ của bài B.
- Newsvendor: mô hình chỉ tính phòng *đang có lớp* bị hỏng là nhu cầu (Binomial(m − R, p)), và phòng dự phòng cũng có thể hỏng (Binomial(R, p)); R được chọn bằng cách duyệt R = 0..m theo chi phí kỳ vọng, đã đối chiếu với mô phỏng Monte Carlo (`tests/test_service_analysis.py`). Với tham số mặc định, số phòng dự phòng tối ưu là 0 khi mỗi ca có tối đa 3 phòng máy rảnh, và là 1 khi có 4 phòng (rho* = 0,75). Vậy ngưỡng 0,85 của B-S4 thận trọng hơn mức tối ưu theo chi phí với `medium_b`, và hợp lý với 4 phòng máy (`large_b`). Kết luận nhạy với xác suất hỏng và tỷ lệ chi phí; giao diện (tab "B. Lịch học tuần → 2. Phân tích phòng máy") cho phép đổi các tham số này.

## Bổ sung: so sánh với phương án đối chứng (`experiments/results/baseline.csv`)

Câu hỏi: tối ưu hóa bằng ILP giúp được bao nhiêu so với cách xếp lịch thông thường? Phương án đối chứng là thuật toán tham lam DSatur (`src/baseline.py`, model_spec A.7): môn khó xếp trước, mỗi môn vào ca hợp lệ làm Z tăng ít nhất, không quay lại sửa môn đã xếp. Đây là phương án "người xếp tay cẩn thận", không phải phương án cố ý yếu: nó cũng dùng đúng trọng số của Z khi chọn ca.

Lệnh: `python -m experiments.baseline_compare` (ILP: seed 0, 300 giây, cùng máy 2 nhân như mục bổ sung trên). Mọi lịch đều được validator kiểm tra (0 vi phạm ràng buộc cứng ở cả 12 lần chạy), Z và KPI tính lại từ lịch bằng `src/kpi.py`, không lấy số solver tự báo.

| Dữ liệu | Phương án | Z | So với tham lam | SV thi ≥ 2 môn/ngày | Phạt thi ngày liền kề (A-S2) | Tỷ lệ lấp chỗ | Số lượt | Thời gian (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `toy` | Tham lam | 2631 | | 5 | 47 | 68% | 8 | 0,002 |
| | ILP | **2391** (tối ưu) | −9,1% | 2 | 50 | 79% | 8 | 25 |
| `toy_gen` | Tham lam | 3860 | | 0 | 120 | 89% | 6 | 0,004 |
| | ILP | **3650** (tối ưu) | −5,4% | 0 | 113 | 89% | 6 | 83 |
| `medium` | Tham lam | 22306 | | 19 | 574 | 82% | 34 | 0,08 |
| | ILP | 15207 | −31,8% | 18 | 272 | 92% | 50 | 241 |
| | ILP + khởi động ấm | 15168 | −32,0% | **2** | 344 | 94% | 47 | 241 |
| `large` | Tham lam | 50460 | | 47 | 1355 | 79% | 60 | 0,18 |
| | ILP | 44732 | −11,4% | 60 | 937 | 93% | 101 | 242 |
| | ILP + khởi động ấm | **39824** | −21,1% | **23** | 960 | 92% | 89 | 242 |

Nhận xét:

- ILP cho Z thấp hơn phương án tham lam ở cả bốn bộ: 5–9% ở bộ nhỏ (nơi ILP chứng minh được tối ưu, nên đây là khoảng cách thật giữa tham lam và tối ưu) và 21–32% ở bộ vừa và lớn. Phương án tham lam nhanh hơn nhiều (dưới 0,2 giây so với khoảng 4 phút); đó là cái giá của chất lượng.
- Phần lớn mức cải thiện đến từ giãn cách lịch thi cho sinh viên (A-S2 giảm khoảng một nửa) và dùng phòng vừa vặn hơn (tỷ lệ lấp chỗ tăng từ khoảng 80% lên khoảng 93%). Đổi lại ILP mở nhiều lượt hơn (A-S6): mỗi lượt thêm tốn 200 điểm nhưng giúp giãn lịch cho nhiều sinh viên, đúng với cách trọng số được đặt. Nếu khoa muốn ít lượt hơn thì tăng trọng số A-S6 (xem mục 7, câu 2).
- ILP không khởi động ấm có thể kém phương án tham lam ở một KPI riêng lẻ dù Z tốt hơn: `large` có 60 sinh viên thi 2 môn/ngày so với 47. Nguyên nhân là trong 300 giây trên máy 2 nhân, CP-SAT chưa tìm được vùng lời giải tốt. Khởi động ấm (bật mặc định từ bản này) sửa được điều đó: `large` còn 23 sinh viên, `medium` còn 2, và Z của `large` giảm thêm 11%. Khởi động ấm cũng bảo đảm kết quả không bao giờ kém phương án tham lam.
- Dao động giữa các lần chạy vẫn còn: một lần đo riêng khác trên cùng máy cho `medium` có khởi động ấm được Z = 14188 và `large` được 38658. Muốn kết luận chắc về mức chênh giữa ILP thường và ILP khởi động ấm cần chạy nhiều seed.

## Bổ sung: độ nhạy newsvendor

Kết luận của newsvendor phụ thuộc hai tham số giả định là xác suất một phòng máy hỏng trong ca (p) và chi phí một ca phòng máy bỏ trống (c_o); chi phí thiếu phòng thay cố định c_u = 80. Nghiệm chỉ phụ thuộc tỷ lệ c_o/c_u, nên quét c_o là đủ. Bảng dưới là số phòng dự phòng tối ưu mỗi ca (`python -m src.service_analysis --data data/large_b`; tab "2. Phân tích phòng máy" của giao diện có cùng bảng).

Ca có 4 phòng máy rảnh (`large_b`):

| p \ c_o | 5 | 10 | 15 | 25 | 40 | 80 |
|---|---:|---:|---:|---:|---:|---:|
| 1% | 0 | 0 | 0 | 0 | 0 | 0 |
| 2% | 1 | 0 | 0 | 0 | 0 | 0 |
| 3% | 1 | 1 | 0 | 0 | 0 | 0 |
| 5% | 1 | 1 | **1** | 0 | 0 | 0 |
| 7,5% | 1 | 1 | 1 | 1 | 0 | 0 |
| 10% | 1 | 1 | 1 | 1 | 1 | 0 |
| 15% | 2 | 1 | 1 | 1 | 1 | 0 |
| 20% | 2 | 2 | 2 | 1 | 1 | 1 |

Ca có 3 phòng máy rảnh (`medium_b`):

| p \ c_o | 5 | 10 | 15 | 25 | 40 | 80 |
|---|---:|---:|---:|---:|---:|---:|
| 1% | 0 | 0 | 0 | 0 | 0 | 0 |
| 2% | 0 | 0 | 0 | 0 | 0 | 0 |
| 3% | 1 | 0 | 0 | 0 | 0 | 0 |
| 5% | 1 | 1 | **0** | 0 | 0 | 0 |
| 7,5% | 1 | 1 | 1 | 0 | 0 | 0 |
| 10% | 1 | 1 | 1 | 1 | 0 | 0 |
| 15% | 2 | 1 | 1 | 1 | 1 | 0 |
| 20% | 2 | 1 | 1 | 1 | 1 | 0 |

Ô in đậm là tham số mặc định. Cách đọc:

- Giữ 1 phòng dự phòng mỗi ca (tức đúng mức B-S4 với ngưỡng 85% khi có 3–4 phòng máy) là hợp lý trong một vùng rộng: xác suất hỏng từ khoảng 5% đến 10% với chi phí bỏ trống vừa phải.
- Nếu phòng máy rất ít hỏng (dưới 2–3% mỗi ca) thì không cần dự phòng, và ngưỡng 85% của B-S4 là thận trọng hơn mức cần thiết. Nếu hỏng nhiều (trên 15%) và để trống rẻ thì nên giữ 2 phòng, tức hạ ngưỡng xuống khoảng 33–50% (3–4 phòng máy).
- Kết luận đổi chậm theo tham số: phải thay đổi xác suất hỏng gấp đôi hoặc chi phí gấp vài lần thì số phòng dự phòng mới đổi 1 đơn vị. Vì vậy dù p và c_o là giả định, khuyến nghị "giữ 1 phòng máy dự phòng mỗi ca" khá vững.

## Thử nghiệm mục tiêu ưu tiên CT02

Chạy `python -m experiments.check_ct02` từ thư mục gốc. Xem cấu hình, lịch và `summary.json` tại
`output/ct02/<bộ dữ liệu>_0_<giới hạn>s/`. Mỗi bộ dữ liệu dùng CP-SAT 9.15.6755, 8 luồng, seed 0,
cùng giới hạn cho từng lượt và chỉ thay trọng số theo `configs/objective_presets.json`.
Chương trình kiểm tra lại ràng buộc cứng, điểm phạt gốc và tổng theo trọng số của từng lịch.
Tất cả lịch dưới đây có 0 vi phạm cứng. Các cột S là điểm phạt chưa nhân trọng số.

### Lịch thi `medium` với giới hạn 90 giây mỗi lượt

Chế độ `auto` chọn hai pha. Cả bốn lịch đạt `FEASIBLE`. Số sinh viên thi dồn đếm mỗi sinh viên
có ít nhất hai môn trong một ngày đúng một lần trong cả kỳ. S1 cộng số môn vượt một theo từng sinh viên và ngày.
S2 cộng số môn vượt một theo từng sinh viên và từng cặp ngày liền kề.

| Mục tiêu | Giây | SV thi dồn | Lượt thi | S1 | S2 | S3 | S4 | S5 | S6 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cân bằng | 73,406 | 18 | 34 | 18 | 554 | 35 | 289 | 1 | 4 |
| Sinh viên | 74,062 | 2 | 52 | 2 | 389 | 29 | 346 | 1 | 22 |
| Tài nguyên | 73,625 | 11 | 34 | 11 | 556 | 34 | 210 | 1 | 4 |
| Giảng viên | 73,640 | 8 | 34 | 8 | 517 | 37 | 235 | 0 | 4 |

- Ưu tiên sinh viên giảm từ 18 xuống 2 sinh viên thi dồn. Số lượt thi bổ sung sau lượt đầu mỗi môn (S6) tăng từ 4 lên 22.
- Ưu tiên tài nguyên giảm tổng số phòng vượt một phòng mỗi lượt (S3) từ 35 xuống 34 và số chỗ trống cộng theo ca (S4) từ 289 xuống 210. S2 tăng 2.
- Ưu tiên giảng viên chia đều 7 ca mỗi người. Ở lịch Cân bằng, người coi ít nhất 6 ca và nhiều nhất 7 ca. S3 tăng từ 35 lên 37.

Đây là kết quả của một lượt chạy đa luồng cho mỗi cấu hình. Có thể thu được lịch khác khi chạy lại.
Trong lần thử 55 giây trước khi bổ sung gợi ý biến phạt, cả bốn lịch đều đạt `FEASIBLE`.
Cân bằng, Sinh viên và Giảng viên cùng có S1…S6 bằng (19, 574, 35, 616, 1, 4).
Tài nguyên có (14, 583, 35, 520, 1, 4). Hai đợt khác cả thời gian và gợi ý nên chưa tách được ảnh hưởng của từng thay đổi.

### Lịch học `medium_b` với giới hạn 20 giây mỗi lượt

Chế độ `single`. Cả năm lượt đạt `OPTIMAL`. Dòng cuối là phép kiểm tra riêng đặt trọng số S2 và S3 bằng 0.

| Mục tiêu | Giây | S1 | S2 | S3 | S4 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cân bằng | 5,953 | 1177 | 0 | 0 | 6 |
| Sinh viên | 3,875 | 1177 | 0 | 0 | 6 |
| Tài nguyên | 5,578 | 1177 | 0 | 0 | 6 |
| Giảng viên | 6,063 | 1177 | 0 | 0 | 6 |
| Chỉ tính tài nguyên | 5,672 | 1177 | 10 | 1 | 6 |

Cân bằng đã có 0 buổi trùng ca giảng viên muốn tránh (S2) và 0 buổi vượt một buổi mỗi lớp mỗi ngày (S3).
S1 cộng chỗ trống theo buổi. S4 cộng số phòng máy dùng vượt ngưỡng theo ca.
Khi chỉ tối ưu tài nguyên, giá trị nhỏ nhất của S1 + 30 × S4 là 1177 + 30 × 6 = 1357, bằng Cân bằng.
Do đó yêu cầu giảm nghiêm ngặt cả ba mục tiêu so với Cân bằng trên bộ này là bất khả thi với tỷ lệ trên.

`python -m pytest tests/test_objectives.py` kiểm tra thêm các tình huống có đánh đổi.
Ba tình huống bài B lần lượt giảm S3 từ 1 xuống 0, S1 từ 30 xuống 0 và S2 từ 1 xuống 0.
Tình huống hai pha bài A giảm chênh lệch tải từ 1 ca xuống 0 khi dùng thêm một phòng.

## Đánh giá nhập ràng buộc bằng câu tiếng Việt (CT4)

`experiments/nl_cases.json` có 29 câu trên `toy` và `toy_b` (19 câu bài A, 10 câu bài B), mỗi câu kèm đáp án: mẫu
U01–U10, cứng/mềm và tham số chính, hoặc trạng thái chấp nhận được (`unsupported`, `ambiguous`) cho 6 câu nằm ngoài
danh mục hoặc mơ hồ. Đáp án đã được kiểm tra bằng bộ kiểm tra CT1 (`tests/test_nl_constraints.py`).

Đặt biến môi trường cho Gemini (docs/custom_constraints.md mục 8.2) rồi chạy

```
$env:NL_CONSTRAINTS_PROVIDER = "gemini"; $env:GEMINI_API_KEY = "<khóa>"
python experiments/nl_eval.py
```

Kết quả ghi vào `experiments/results/nl_constraints.csv`, kèm các tỉ lệ: đúng mẫu, đúng cứng/mềm, đúng tham số, đề
xuất qua được bộ kiểm tra, và nhận ra câu ngoài danh mục. Tham số được so theo nghĩa: hai cách ghi cùng giải ra
một tập ca/đối tượng trên dữ liệu (ví dụ "mọi ngày, ca 1–2" và "thứ 2 đến thứ 7, ca 1–2") được tính là đúng.

Kết quả lượt chạy ngày 14/12/2026 với `gemini-3.5-flash-lite`, gói miễn phí:

| Chỉ số | Kết quả |
| --- | --- |
| Đúng mẫu (23 câu trong danh mục) | 23/23 |
| Đúng cứng/mềm | 23/23 |
| Đúng tham số | 23/23 |
| Đề xuất qua bộ kiểm tra CT1 | 23/23 |
| Nhận ra câu ngoài danh mục hoặc chưa đủ rõ (6 câu) | 6/6 |

Thời gian trung vị khoảng 2 giây một câu. Gói miễn phí giới hạn số lần gọi mỗi phút: khi vượt, Google trả 429 kèm
thời gian chờ và hệ thống chờ đúng mức đó rồi gọi lại, nên vài câu mất tới khoảng 50 giây. Kết quả có thể thay đổi
nhẹ giữa các lượt chạy: ở lượt trước khi làm rõ lời nhắc về cứng/mềm, câu "Môn Cơ sở dữ liệu chỉ thi vào buổi sáng"
từng bị hiểu là mềm.
