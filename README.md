# BTL-KHDV — Hệ thống xếp lịch phòng thi và phòng máy học phần

Bài tập lớn môn Khoa học Dịch vụ. Hệ thống dùng mô hình quy hoạch nguyên tuyến tính (ILP), giải bằng Google OR-Tools CP-SAT, để tự động xếp:

- Lịch thi cuối kỳ: môn nào thi ca nào, ở phòng nào, giám thị nào coi (bài toán A);
- Lịch phòng học / phòng máy thực hành theo tuần: lớp nào học ca nào, ở phòng nào (bài toán B).

## Tài liệu

**CT05 · Nhập Excel** — Chọn **Tải tệp Excel** ở bài A hoặc B để kiểm tra dữ liệu và đối chiếu trước khi xếp.
Xem [hướng dẫn và kết quả thử nghiệm](docs/ct05.md), [mẫu lịch thi](docs/mau_A.xlsx) và [mẫu lịch học](docs/mau_B.xlsx).

Đọc theo thứ tự trước khi viết code:

| Tài liệu                                   | Nội dung                                            |
| ------------------------------------------ | --------------------------------------------------- |
| [docs/scope.md](docs/scope.md)             | Phạm vi đề tài, giả định, ràng buộc, KPI            |
| [docs/model_spec.md](docs/model_spec.md)   | Đặc tả mô hình toán (bài toán A và B)               |
| [docs/data_schema.md](docs/data_schema.md) | Định dạng dữ liệu đầu vào, cấu hình và file kết quả |
| [docs/custom_constraints.md](docs/custom_constraints.md) | Ràng buộc bổ sung U01–U10 (`constraints.json`), chẩn đoán X01–X03, nhập bằng câu tiếng Việt |
| [CONTRIBUTING.md](CONTRIBUTING.md)         | Quy ước làm việc nhóm: nhánh, commit, Pull Request  |

## Cài đặt

Cần Python 3.11 trở lên, khuyến nghị 3.12, bản chính thức tải từ python.org.

Trên Windows, dùng lệnh `py -3.12` thay vì `python`. Lý do: nếu máy có cài MSYS2 hoặc Git for Windows bản đầy đủ, lệnh `python` có thể trỏ tới bản Python của MSYS2, và bản này không cài được OR-Tools. Kiểm tra bằng `python -c "import sys; print(sys.executable)"`: nếu đường dẫn chứa `msys64` thì không dùng được.

```powershell
git clone https://github.com/Phamminh161005/BTL-KHDV.git
cd BTL-KHDV
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pytest
```

Trên macOS hoặc Linux thay hai dòng giữa bằng `python3 -m venv .venv` và `source .venv/bin/activate`.

Cài đặt thành công khi `pytest` báo toàn bộ passed (mất khoảng 5 phút vì có các ca giải bằng CP-SAT và PuLP).

Các lệnh bên dưới đều chạy trong môi trường `.venv` đã kích hoạt, từ thư mục gốc của repo.

## Chạy

```powershell
# Xếp lịch thi cho một bộ dữ liệu, ghi kết quả vào output/<tên bộ dữ liệu>/schedule.json
python -m src.run --data data/toy

# Dùng solver đối chứng PuLP + CBC thay cho CP-SAT
python -m src.run --data data/toy --solver pulp

# Xếp lịch phòng học/phòng máy theo tuần (bài toán B), ghi kết quả vào output/<tên bộ dữ liệu>/timetable.json
python -m src.run --problem B --data data/toy_b --config configs/problem_b.json

# Sinh dữ liệu và chạy thực nghiệm bài B
python -m src.generator --size medium_b --seed 1 --out data/medium_b
python -m src.generator --size large_b --seed 1 --out data/large_b
python -m experiments.perf_b --seeds 0 1 2 --time-limit 300 --workers 8

# Bộ dữ liệu B "căng" (phòng dùng 70-85%) để thử khả năng mở rộng, và đo riêng
python -m src.generator --size tight_b --seed 1 --out data/tight_b
python -m experiments.perf_b --datasets tight_b --out experiments/results/tight_b --seeds 0

# Bài A: chạy nhiều seed và giữ lời giải tốt nhất (thêm "seeds": [0, 1, 2] vào cấu hình); đo lại cận dưới/gap
python -m experiments.bound_check --datasets medium large --strategies single two_phase --seeds 0

# Phương án đối chứng (xếp tham lam DSatur, không tối ưu) và so sánh với ILP bằng cùng thước đo Z, KPI
python -m src.run --data data/medium --solver baseline --out output/medium/baseline.json
python -m experiments.baseline_compare

# Phân tích hàng đợi (Erlang C, Erlang B), tồn kho (newsvendor) và bảng độ nhạy newsvendor cho phòng máy
python -m src.service_analysis --data data/medium_b

# Mở giao diện (cả bài A và bài B)
streamlit run app/app.py

# Xếp lại khi có sự cố: phòng G2-LAB1 hỏng ca 3 ngày 15/12 (kết quả ghi vào output/toy/reschedule.json)
python -m src.reschedule --data data/toy --base tests/reference/toy_schedule.json --incident room,G2-LAB1,2026-12-15,3

# Bài B: phòng G2-LAB1 hỏng Thứ 6 ca 4 (kết quả ghi vào output/toy_b/retimetable.json)
python -m src.reschedule_b --data data/toy_b --base tests/reference/toy_timetable.json --incident room,G2-LAB1,6,4

# Chạy kiểm thử
pytest
```

### Giao diện

Giao diện chia ba phần, mỗi phần có các tab con xếp theo thứ tự làm việc (nhập, xếp, xem, so sánh, xử lý sự cố):

```
A. Lịch thi                    1. Nhập dữ liệu và xếp lịch | 2. Xem kết quả | 3. So sánh hai lịch | 4. Sự cố và xếp lại
B. Lịch học tuần (phòng máy)   1. Xếp và xem lịch học tuần | 2. Phân tích phòng máy | 3. Sự cố và xếp lại B | 4. So sánh hai lịch B
Thực nghiệm                    Thực nghiệm bài A | Thực nghiệm bài B
```

Phần A (bài toán A):

- 1. Nhập dữ liệu và xếp lịch: chọn bộ dữ liệu có sẵn hoặc tải CSV lên, xem thông báo kiểm tra dữ liệu, chỉnh cấu hình,
  chọn solver CP-SAT, PuLP hoặc xếp tham lam (đối chứng, ghi `baseline.json`) rồi chạy.
- 2. Xem kết quả: mặc định mở kết quả tham chiếu `tests/reference/toy_schedule.json`. Có thể tải lên file JSON khác
  hoặc nhập đường dẫn file kết quả; file tải lên được ưu tiên. Sau khi chạy ở tab 1, tab này hiện ngay kết quả vừa chạy.
- 3. So sánh hai lịch: mặc định chọn nhanh từ kết quả đã chạy trong `output/<bộ dữ liệu>/` (Lịch A là `schedule.json`,
  Lịch B là `baseline.json` nếu có); cũng có thể tải file hoặc nhập đường dẫn. Bảng KPI và điểm phạt cạnh nhau, các lượt
  bị đổi (dời ca, đổi phòng, đổi giám thị), số sinh viên và giám thị bị ảnh hưởng. Dùng `diff_schedules` trong
  `src/reschedule.py` (data_schema mục 7.6).
- 4. Sự cố và xếp lại: chọn lịch gốc, khai báo một hoặc nhiều sự cố (phòng hoặc giảng viên, ngày, ca hoặc cả ngày), bấm
  "Xếp lại" để gọi `reschedule`; kết quả ghi vào `output/<tên bộ dữ liệu>/reschedule.json` và được so sánh với lịch gốc.
  Nếu không xếp lại được, giao diện hiện nguyên nhân và kết quả chẩn đoán.
- Thực nghiệm bài A (phần Thực nghiệm): đọc `perf.csv`, `reschedule.csv`, `sensitivity.csv` trong `experiments/results/`
  (có thể đổi qua `EXAM_APP_RESULTS_DIR`). Biểu đồ thời gian giải trung bình theo seed và bảng mục tiêu/cận dưới/gap
  lọc theo bộ dữ liệu; thời gian xếp lại theo kịch bản với ngưỡng 60 giây, kèm mức tăng Z và đánh giá đạt thời gian,
  đạt chất lượng (Z không tăng quá 10%) theo cùng tiêu chí với `experiments/update_report.py`; đường đánh đổi P1/P6,
  mỗi seed một đường; độ nhạy điểm phạt, KPI theo hệ số nhân của trọng số đã chọn (hệ số 1 lấy từ thí nghiệm noise
  seed 0); bảng cho các thí nghiệm noise, param, time_limit, reschedule_weight. Mỗi bảng đang xem có nút tải CSV;
  file thiếu hoặc sai cột chỉ báo lỗi trong phần tương ứng.

Phần xem kết quả:

- Tóm tắt kết quả có trạng thái, mục tiêu, cận dưới, thời gian giải, điểm phạt A-S1 đến A-S6
  chưa nhân trọng số và toàn bộ KPI (kèm giải thích tiếng Việt). Giá trị `null` không được coi là 0.
- Thông báo chia theo lỗi/cảnh báo/thông tin; vi phạm ràng buộc cứng được tô nổi bật.
- Lịch ngày × 4 ca hiển thị môn và phòng; lượt thi hai ca xuất hiện ở cả hai ô.
- Các tab cho phép chọn phòng, nhập mã sinh viên hoặc chọn mã giảng viên để tra cứu.
  Giờ là khung giữ phòng; file kết quả không chứa tên giảng viên.
- Nút "Xuất Excel" tạo hai sheet: "Lịch tổng" (mỗi phòng/lượt một dòng) và
  "Sinh viên theo phòng" (mỗi sinh viên/phòng/lượt một dòng).
- `INPUT_ERROR`, `INFEASIBLE`, `UNKNOWN` chỉ hiển thị tóm tắt và thông báo,
  không vẽ lịch/bản đồ nhiệt hoặc cho xuất lịch.

Kiểm thử giao diện: `pytest tests/test_app.py`. Test chạy bằng AppTest trên bản sao dữ liệu toy trong
thư mục tạm (biến môi trường `EXAM_APP_DATA_DIR`, `EXAM_APP_OUTPUT_DIR`), không ghi vào `data/` và `output/` của repo.

### Mục tiêu ưu tiên và bản đồ nhiệt (A/B)

- Chọn **Cân bằng**, **Ưu tiên sinh viên**, **Tiết kiệm tài nguyên** hoặc **Ưu tiên giảng viên** trước khi xếp lịch.
  Các hệ số nằm trong [objective_presets.json](configs/objective_presets.json) và nhân với trọng số mặc định của từng bài.
  Mở **Nâng cao** để xem hoặc sửa trọng số. Sửa tay chuyển lựa chọn sang **Tùy chỉnh**.
- Ở bài B, mở **Xếp theo thứ tự ưu tiên**, chọn một trong sáu thứ tự và bấm **Áp dụng thứ tự**.
  Hệ thống tính trọng số theo số buổi và sức chứa phòng của dữ liệu hiện tại. Khi đổi dữ liệu, hệ thống tính lại các trọng số này.
  Chỉ trạng thái `OPTIMAL` xác nhận tối ưu theo thứ tự đã chọn. Khi có quy tắc mềm CT01, dùng bốn cấu hình thông thường.
- Mở **So sánh hai mục tiêu**, chọn hai bộ trọng số và chạy. Hai lượt dùng chung dữ liệu, ràng buộc và thiết lập giải,
  kể cả seed, số luồng và giới hạn thời gian **mỗi lượt**. Tab **So sánh hai lịch** hiển thị trạng thái, cấu hình,
  KPI, điểm phạt chưa nhân trọng số và chênh lệch. Có thể tải cả hai lịch trong một tệp JSON. Không so trực tiếp tổng điểm giữa hai bộ trọng số. Kết quả ghi riêng ở
  `output/<bộ dữ liệu>/objectives_a/` hoặc `objectives_b/`; không ghi đè lịch thường. Xếp tham lam không hỗ trợ so sánh mục tiêu.
- Trong **Tổng quan**, chọn chỉ số: bài A có phòng dùng/phòng rảnh, sinh viên đang thi, giám thị đang coi/giám thị rảnh
  và số sinh viên thi ít nhất hai môn mỗi ngày. Bài B có phòng thường, phòng máy (đánh dấu vượt ngưỡng dự phòng)
  và số giảng viên đang dạy. Phòng bận không vào mẫu số; lượt thi hai ca tính ở cả hai ca.
- Rê chuột lên ô xem chi tiết; nhấp ô để lọc lưới lịch bên dưới, nhấp đúp để bỏ lọc. Viền đỏ đánh dấu ca có vi phạm cứng.
  Bản đồ nhiệt cần CSV gốc tương ứng; có thể thử ngay với hai lịch tham chiếu `toy` và `toy_b`.
  Xem [kết quả hiệu chỉnh](experiments/README.md#thử-nghiệm-mục-tiêu-ưu-tiên-ct02) trên `medium` và `medium_b`.

## Giao diện bài toán B

- 1. Xếp và xem lịch học tuần: chọn bộ dữ liệu B (bộ có `week_slots.csv` và `classes.csv`, mặc định `toy_b`; danh sách của bài A không chứa các bộ này). Nguồn "Kết quả đã lưu" đọc `output/<tên bộ dữ liệu>/timetable.json`; nút "Chạy xếp lịch B" giải bằng CP-SAT với `configs/problem_b.json`, ghi file đó rồi hiển thị ngay. Nguồn "Tải CSV lên" nhận các file CSV của một bộ dữ liệu B (data_schema mục 9), báo lỗi dữ liệu nếu có, rồi chạy và hiển thị như bộ có sẵn; kết quả ghi vào `output/upload_b/timetable.json`. Nguồn "Mẫu toy_b tham chiếu" mở lịch tối ưu cố định `tests/reference/toy_timetable.json` (Z = 355), chỉ dùng cho `toy_b`.
- Lưới Thứ × ca và danh sách buổi lọc đồng thời theo phòng, giảng viên, nhóm bắt buộc (nhóm không chứa lớp tự chọn). Bảng KPI tính trên toàn lịch, tính lại từ dữ liệu đầu vào chứ không đọc số trong JSON. Excel xuất các buổi đang lọc và KPI toàn lịch. Lịch có vi phạm ràng buộc cứng thì hiện bản đồ nhiệt để chẩn đoán và danh sách vi phạm, không hiện lưới lịch hoặc cho xuất.
- 2. Phân tích phòng máy: dùng lịch B đang mở ở tab 1; hàng đợi Erlang C (nếu cấp phòng máy theo yêu cầu, không xếp lịch), Erlang B (yêu cầu đột xuất bị từ chối), newsvendor (số phòng máy dự phòng tối ưu mỗi ca) và bảng độ nhạy; các tham số chỉnh được ngay trên tab.
- 3. Sự cố và xếp lại B: khai báo một hoặc nhiều sự cố cùng lúc, mỗi sự cố là một phòng hoặc giảng viên bận (một ca hoặc cả ngày), hoặc một lớp mới; xem các buổi bị ảnh hưởng trực tiếp và xuất `incidents_b.json`. Nút "Xếp lại B" gọi `reschedule_b` (model_spec B.9) với lịch đang mở, ghi `output/<tên bộ dữ liệu>/retimetable.json`, rồi hiện bảng các buổi bị dời ca, đổi phòng hoặc thêm mới. Có thể nhập đường dẫn một `retimetable.json` khác để so sánh với lịch đang mở.
- Thực nghiệm bài B (phần Thực nghiệm): đọc `perf_b.csv` và `lab_reserve_b.csv` do `experiments/perf_b.py` ghi trong `experiments/results/` (đổi được qua `EXAM_APP_RESULTS_DIR`). Biểu đồ thời gian giải theo bộ dữ liệu và seed, kèm mốc 5 phút; bảng so sánh tắt/bật B-S4 theo số buổi máy phải dời ca, số buổi chỉ cần đổi phòng và số ca vượt ngưỡng dự phòng khi một phòng máy hỏng. Ô "Dùng dữ liệu mẫu tổng hợp" đọc `experiments/samples/`, chỉ để xem giao diện.
- Kiểm thử: `pytest tests/test_kpi_b.py tests/test_app_b.py tests/test_app_experiments_b.py`.

## Các bổ sung gần đây

| Nội dung | Ở đâu |
| --- | --- |
| Ràng buộc bổ sung do cán bộ khai báo theo danh mục mẫu U01–U10 (tệp tùy chọn `constraints.json` trong thư mục dữ liệu, cứng hoặc mềm), dùng cho cả bài A và B; khi vô nghiệm chỉ ra tập ràng buộc bổ sung gây xung đột (X01) và cho tắt/chuyển sang mềm ngay trên giao diện | `src/custom_constraints.py`, `src/custom_diagnose.py`, `app/constraints_ui.py`, docs/custom_constraints.md |
| Nhập ràng buộc bằng câu tiếng Việt: một mô hình ngôn ngữ chuyển câu thành một mẫu U01–U10, cán bộ xem và xác nhận trước khi thêm; dùng Gemini (`NL_CONSTRAINTS_PROVIDER=gemini`, khóa trong `GEMINI_API_KEY`), không gửi dữ liệu sinh viên | `src/nl_constraints.py`, `src/nl_gemini.py`, `experiments/nl_eval.py`, docs/custom_constraints.md mục 8 |
| Cận dưới tĩnh của điểm phạt P3–P6, ghép với cận CP-SAT để cận dưới không âm và gap của `medium`/`large` có nghĩa | `src/bounds.py`, model_spec A.6 |
| `strategy: "auto"` (mặc định trong `configs/default.json`) chọn `single` hay `two_phase` theo số môn; `seeds` chạy nhiều seed và giữ lời giải tốt nhất | `src/exam_solver.py`, model_spec A.7, data_schema mục 6 |
| Phân tích hàng đợi và tồn kho cho phòng máy, kèm bảng độ nhạy newsvendor theo xác suất hỏng và chi phí bỏ trống; có trong tab "B. Lịch học tuần → 2. Phân tích phòng máy" | `src/service_analysis.py` |
| Phương án đối chứng xếp tham lam DSatur cho bài A (chọn được trên giao diện, `--solver baseline`) và thực nghiệm so sánh với ILP | `src/baseline.py`, `experiments/baseline_compare.py` |
| Khởi động ấm: lịch tham lam làm điểm xuất phát cho CP-SAT (`warm_start: "baseline"`, mặc định), kết quả không bao giờ kém lịch tham lam | `src/exam_solver.py`, model_spec A.7 |
| Xếp lại lịch thi khi thêm môn, thêm hoặc bớt sinh viên, hủy môn (thông báo I05) | `src/reschedule.py`, model_spec A.14 |
| Khi xếp lại, sinh viên được giữ ở phòng cũ nếu phòng đó vẫn thuộc lượt (trước đây phòng cũ được giữ để tránh phạt A-R2 nhưng sinh viên vẫn bị chia lại, có thể để phòng trống) | `src/schedule.py`, data_schema mục 7.3 |
| Bộ dữ liệu B căng `tight_b` | `src/generator_b.py`, `data/tight_b` |
| Cờ `allow_lecture_in_lab` cho phép lớp lý thuyết học ở phòng máy | `src/instance_b.py`, model_spec B.3 |
| Tên môn đại cương khớp với tiền tố mã môn (ví dụ `PHY1002` là môn vật lý) | `src/generator.py`, `data/*/courses.csv` |
| Ghi rõ giả định bài A và bài B độc lập | scope mục 4.4b |

## Cấu trúc thư mục

```
├── docs/                  Tài liệu: phạm vi, mô hình, định dạng dữ liệu
├── configs/default.json   Cấu hình mặc định (data_schema mục 6)
├── configs/problem_b.json Cấu hình bài toán B (data_schema mục 9.8)
├── data/toy/              Bộ dữ liệu nhỏ dùng để kiểm thử (xem data/toy/README.md)
├── data/toy_b/            Bộ dữ liệu nhỏ của bài toán B, viết tay, đáp án 355 (xem data/toy_b/README.md)
├── data/medium_b, large_b Bộ dữ liệu B sinh tự động (seed 1)
├── data/tight_b           Bộ dữ liệu B căng, phòng dùng 70-85% (seed 1)
├── output/               Kết quả các lần chạy (không commit)
├── src/
│   ├── instance.py        Cấu trúc dữ liệu dùng chung, giao diện SolveResult của solver
│   ├── config.py          Đọc cấu hình
│   ├── data_loader.py     Đọc và kiểm tra dữ liệu (mã D, P)
│   ├── instance_b.py      Cấu trúc dữ liệu bài toán B, giao ước đầu vào/đầu ra của room_solver
│   ├── data_loader_b.py   Đọc và kiểm tra dữ liệu bài toán B (mã D, PB)
│   ├── validator_b.py     Kiểm tra lịch học bài toán B độc lập với solver, tính lại điểm phạt
│   ├── exam_solver.py     Solver bài toán A (CP-SAT)
│   ├── exam_solver_pulp.py  Solver đối chứng bài toán A (PuLP + CBC)
│   ├── room_solver.py     Solver bài toán B
│   ├── generator_b.py     Sinh medium_b/large_b
│   ├── timetable.py       Hậu xử lý bài B, dựng timetable.json
│   ├── kpi_b.py           Tính KPI bài B
│   ├── schedule.py        Hậu xử lý, dựng schedule.json
│   ├── validator.py       Kiểm tra lời giải độc lập với solver
│   ├── kpi.py             Tính KPI và tính lại điểm phạt
│   ├── generator.py       Sinh dữ liệu giả lập
│   ├── run.py             Chạy toàn bộ quy trình
│   ├── reschedule.py      Xếp lại khi có sự cố, so sánh hai lịch
│   ├── reschedule_b.py    Xếp lại bài B khi có sự cố, so sánh hai lịch học
│   ├── bounds.py          Cận dưới tĩnh của điểm phạt bài A
│   ├── baseline.py        Phương án đối chứng: xếp tham lam DSatur, không tối ưu
│   ├── service_analysis.py  Hàng đợi (Erlang C/B) và tồn kho (newsvendor) cho phòng máy
│   ├── diagnose.py        Chẩn đoán nguyên nhân khi vô nghiệm
│   ├── custom_constraints.py  Ràng buộc bổ sung U01–U10: đọc, mô tả, gắn vào CP-SAT, kiểm tra trên lịch
│   ├── custom_diagnose.py Chẩn đoán ràng buộc bổ sung gây vô nghiệm (X01–X03)
│   ├── nl_constraints.py  Nhập ràng buộc bằng câu tiếng Việt qua mô hình ngôn ngữ
│   ├── nl_gemini.py       Nhà cung cấp Gemini cho nl_constraints.py (REST, không cần SDK)
│   └── diagnose_b.py      Chẩn đoán bài B khi vô nghiệm
├── app/app.py             Giao diện Streamlit; tab bài B nằm ở app/timetable_b.py, app/experiments_b.py;
│                          phần "Ràng buộc bổ sung" ở app/constraints_ui.py
├── tests/                 Kiểm thử (pytest); tests/reference/ chứa kết quả tham chiếu của toy và toy_b
├── experiments/           Script và kết quả thực nghiệm
└── report/                Báo cáo
```

## Trạng thái các thành phần

| Thành phần                                        | Trạng thái                                                                                                                                                                                 |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `data_loader.py`, `config.py`, `instance.py`      | Hoàn chỉnh, có kiểm thử                                                                                                                                                                    |
| `validator.py`, `kpi.py`, `schedule.py`, `run.py` | Có kiểm thử. `run.py` định tuyến A/B theo cấu hình hoặc `--problem B`; khi vô nghiệm tự chẩn đoán nguyên nhân cho cả A và B (tắt bằng `--no-diagnose`) |
| `reschedule.py`, `diagnose.py`                    | Hoàn chỉnh, có kiểm thử: xếp lại khi có sự cố sao cho ít thay đổi nhất (model_spec A.14), chẩn đoán khi vô nghiệm (A.8)                                                                    |
| `generator.py`, `generator_b.py`                  | Có kiểm thử; sinh dữ liệu A và medium_b/large_b. Các bộ sinh sẵn dùng seed 1; B dùng nguyên file phòng và giảng viên của A                                                                 |
| `exam_solver.py`                                  | Chiến lược `single` hoàn chỉnh, có kiểm thử: trên `toy` đạt `OPTIMAL` 2391 trong khoảng 20 giây. Chiến lược `two_phase` hoàn chỉnh (KHOE-3), trên `toy` đạt 2391 trong khoảng 7 giây       |
| `exam_solver_pulp.py`                             | Hoàn chỉnh, có kiểm thử. Trên `toy` tìm được lời giải tối ưu 2391 nhưng không chứng minh được tối ưu trong vài phút (model_spec A.13)                                                      |
| `instance_b.py`, `data_loader_b.py`               | Hoàn chỉnh, có kiểm thử: đọc dữ liệu bài toán B, kiểm tra PB1–PB7 (model_spec B.7). `data_loader.load_instance` tự chuyển sang bộ đọc B khi cấu hình có `"problem": "B"`                   |
| `validator_b.py`                                  | Hoàn chỉnh, có kiểm thử: soát B-H1 đến B-H7 trên mảng `sessions` của `timetable.json`, tính lại B-S1 đến B-S4. Lịch tối ưu mẫu của `toy_b` (Z = 355) nằm trong `tests/test_validator_b.py` |
| `room_solver.py`, `timetable.py`, `kpi_b.py`      | Hoàn chỉnh, có kiểm thử: toy_b đạt OPTIMAL 355 dưới 1 giây, medium_b và large_b đạt OPTIMAL (large_b khoảng 9 giây). Solver hỗ trợ bỏ nhóm B-H5/B-H7/B-H6 để chẩn đoán, và giữ cố định lớp, gợi ý lời giải, phạt B-R1/B-R2 để xếp lại. Xem experiments/README.md mục bài toán B |
| `reschedule_b.py`, `diagnose_b.py`                | Hoàn chỉnh, có kiểm thử: xếp lại hai bước như A.14 khi phòng/giảng viên bận hoặc thêm lớp (model_spec B.9), toy_b dưới 1 giây, medium_b khoảng 5 giây; chẩn đoán khi vô nghiệm (B.7) |
| `app/app.py`                                      | Bài A: xem/so sánh lịch, chạy solver, sự cố/xếp lại, thực nghiệm. Bài B: chạy solver và xem lịch tuần, KPI, xuất Excel, khai báo sự cố, thực nghiệm. Có AppTest                                       |


## Phân công

| Thành viên     | Mảng việc                                                      | Mã task  |
| -------------- | -------------------------------------------------------------- | -------- |
| Phạm Văn Minh  | Điều phối, đặc tả mô hình, validator, duyệt code, ghép báo cáo | `MINH-n` |
| Tôn Thiện Khỏe | Sinh dữ liệu, solver, thực nghiệm                              | `KHOE-n` |
| Vũ Văn Mạnh    | Phân tích dịch vụ, giao diện, slide                            | `MANH-n` |

Task cụ thể được giao và theo dõi trên CoReach.
