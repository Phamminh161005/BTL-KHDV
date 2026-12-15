# Ràng buộc bổ sung (CT1) và nhập bằng câu tiếng Việt (CT4)

Tài liệu này mô tả tệp `constraints.json`, danh mục mẫu U01–U10, cách hệ thống dùng ràng buộc khi xếp lịch và khi
chẩn đoán, và cách cắm một dịch vụ mô hình ngôn ngữ để nhập ràng buộc bằng câu tiếng Việt.

Mã nguồn: `src/custom_constraints.py` (đọc, mô tả, gắn vào mô hình, kiểm tra), `src/custom_diagnose.py` (chẩn đoán
X01–X03), `src/nl_constraints.py` và `src/nl_gemini.py` (CT4), `app/constraints_ui.py` (giao diện). Kiểm thử: `tests/test_custom_constraints.py`,
`tests/test_nl_constraints.py`, `tests/test_app_constraints.py`.

## 1. Tệp `constraints.json`

Tệp tùy chọn, đặt cạnh các CSV trong thư mục bộ dữ liệu (`data/<bộ>/constraints.json`), dùng được cho cả bài A và
bài B. Không có tệp thì hệ thống chạy đúng như trước: kết quả không có khóa mới, giá trị mục tiêu không đổi.

```json
{
  "version": 1,
  "constraints": [
    {"id": "c1", "template": "U01", "enabled": true, "mode": "hard",
     "params": {"target": {"type": "course", "ids": ["MAT1099"]},
                "slots": [{"date": "2026-12-19", "period": null}]},
     "note": "Không thi môn này ngày 19/12"},
    {"id": "c2", "template": "U07", "mode": "soft", "weight": 50,
     "params": {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2}}
  ]
}
```

| Khóa | Ý nghĩa |
| --- | --- |
| `id` | Mã riêng, 1–50 ký tự chữ, số, `_ . -`. Dùng trong thông báo, vi phạm và kết quả. |
| `template` | Mã mẫu U01–U10 (mục 2). |
| `mode` | `hard`: lịch bắt buộc thỏa. `soft`: được vi phạm, mỗi lần vi phạm cộng `weight` vào hàm mục tiêu. |
| `weight` | Số nguyên từ 0 đến 2⁵³ − 1, chỉ dùng khi `soft`. Thiếu thì dùng trọng số mặc định của mẫu (thông báo C06). |
| `enabled` | Mặc định `true`. Ràng buộc tắt được giữ trong tệp nhưng không dùng khi xếp. |
| `params` | Tham số của mẫu (mục 2). |
| `note` | Ghi chú tự do. Ràng buộc tạo từ câu tiếng Việt (CT4) lưu câu gốc ở đây. |

Đối tượng `target` là `{"type": <loại>, "ids": [<mã>, …]}`, hoặc `"ids": "*"` cho tất cả đối tượng của loại đó.
Các loại:

- bài A: `course`, `exam_type` (`written`, `computer`), `department`, `lecturer`, `room`, `building`;
- bài B: `class`, `course` (mọi lớp của môn), `group` (mọi lớp bắt buộc của nhóm), `class_type` (`lab`, `lecture`),
  `department`, `lecturer`, `room`, `building`.

`department` (khoa/ngành) chọn mọi môn (bài A) hoặc mọi lớp (bài B) có giá trị đó ở cột tùy chọn `department` của
`courses.csv` / `classes.csv`, dùng được với U01, U02, U09. Dữ liệu không có cột này thì giao diện ẩn lựa chọn khoa/ngành
và ràng buộc theo khoa báo C05; câu "Khoa CNTT không thi chiều thứ 7" ở CT4 khi đó được báo là chưa đủ rõ.

Một phần tử của `slots` là `{"date": "YYYY-MM-DD"}` (chỉ bài A) hoặc `{"weekday": 2..7}` (Chủ nhật là 8 ở bài A),
kèm `"period"`: `null` (cả ngày), một số 1–4, hoặc danh sách số. Bỏ ngày/thứ nghĩa là mọi ngày, ví dụ
`{"period": [1, 2]}` là buổi sáng mọi ngày.

## 2. Danh mục mẫu

| Mẫu | Tên | Bài | Tham số | Một "lần vi phạm" là |
| --- | --- | --- | --- | --- |
| U01 | Cấm khung giờ | A, B | `target`, `slots` | một lượt thi/buổi học chạm ca bị cấm; với phòng: một cặp (lượt, phòng); với giảng viên bài A: một ca coi thi |
| U02 | Chỉ trong khung giờ | A, B | `target`, `slots` | như U01, với các ca ngoài danh sách |
| U03 | Cố định vị trí | A, B | `target` (một môn/lớp), `slots` (bài A: `date`, bài B: `weekday`, và đúng một ca), `rooms` (tùy chọn) | một ca cố định thiếu lượt/buổi, một lượt ở ca khác (bài A), một lần dùng phòng ngoài danh sách |
| U04 | Thứ tự | A | `before`, `after`, `min_days` (mặc định 0) | một cặp (lượt môn trước, lượt môn sau) sai thứ tự hoặc cách nhau chưa đủ ngày |
| U05 | Cùng ca | A | `target` (≥ 2 môn) | một cặp môn liền nhau trong danh sách không bắt đầu ở cùng các ca |
| U06 | Khác ngày | A, B | `target` (≥ 2 mục) | mỗi mục dư trong một ngày (ngày có k mục tính k − 1) |
| U07 | Giới hạn ca mỗi ngày | A, B | `target` (giảng viên), `max_per_day` | mỗi ca vượt giới hạn trong một ngày của một giảng viên |
| U08 | Giới hạn số ngày | A, B | `target` (giảng viên), `max_days` | mỗi ngày làm việc vượt giới hạn của một giảng viên |
| U09 | Giới hạn phòng | A, B | `target`, `rooms` và/hoặc `buildings` | một lần dùng phòng ngoài tập được phép |
| U10 | Dồn lịch (chỉ mềm) | B | `target` (giảng viên) | một ca trống nằm giữa hai buổi dạy cùng ngày |

Ở bài A, giảng viên trong U01/U02/U07/U08 là giám thị; ở bài B là giảng viên dạy lớp. **Ca bận** của giảng viên là
U01 cứng (loại khỏi lựa chọn, giống `unavailability.csv`), **ca muốn tránh** là U01 mềm (vẫn dùng được khi cần).
Giao diện có hai trường riêng cho hai loại này (mục 7).

Trọng số mặc định: 50; U03 là 100; U10 là 10. Thang trọng số giống các điểm phạt A-S1..A-S6, B-S1..B-S4 trong
`configs/*.json`, nên cán bộ so được mức ưu tiên của ràng buộc mới với ràng buộc sẵn có.

## 3. Dùng khi xếp lịch

- Bộ đọc dữ liệu (`load_instance`, `load_instance_b`) đọc và kiểm tra tệp, giải mã đối tượng thành tập môn/lớp/giảng
  viên/phòng/ca cụ thể và gắn vào `Instance.custom`. Mọi đường giải đều thấy ràng buộc mà không đổi chữ ký hàm.
- CP-SAT bài A: `single`, `two_phase` (pha 1 nhận ràng buộc về lịch, pha 2 nhận ràng buộc về giám thị: U07, U08 và
  U01/U02 cho giảng viên), `lns` (mỗi bài toán con), nhiều seed, khởi động ấm (lịch tham lam vi phạm ràng buộc cứng
  bổ sung thì chỉ dùng làm gợi ý, thông báo S10/S11), xếp lại khi có sự cố.
- CP-SAT bài B: chiến lược `single` và xếp lại.
- PuLP và phương án tham lam chưa hỗ trợ: kết quả có cảnh báo C10, ràng buộc chỉ được kiểm tra sau khi xếp.

Giá trị mục tiêu = điểm phạt sẵn có (đã nhân trọng số) + Σ `weight` × số lần vi phạm của các ràng buộc mềm. Số lần vi
phạm luôn được tính lại từ lịch bằng bộ kiểm tra độc lập, không đọc từ biến phụ của mô hình. `penalties` giữ nguyên
các khóa cũ.

## 4. Kết quả

Khi bộ dữ liệu có ràng buộc bổ sung, `schedule.json` và `timetable.json` có thêm:

- `meta.constraints`: bản `constraints.json` đã dùng cho lần chạy (để biết lịch được xếp theo ràng buộc nào).
- `custom_constraints`: mỗi ràng buộc một dòng gồm `id`, `template`, `name`, `mode`, `enabled`, `weight`,
  `description` (tiếng Việt), `violations` (số lần vi phạm, `null` khi chưa có lịch hoặc đang tắt), `penalty`
  (`weight` × `violations` với ràng buộc mềm), `satisfied`, `details` (tối đa vài dòng mô tả chỗ vi phạm).
- `violations`: vi phạm ràng buộc **cứng** bổ sung có mã `"<id> (<mẫu>)"`, ví dụ `"c1 (U01)"`, và
  `refs.constraint_id`. Lịch CP-SAT không có các dòng này; chúng xuất hiện khi kiểm tra một lịch cũ hoặc lịch của
  PuLP/tham lam. KPI `hard_violations` đếm cả các dòng này; điểm phạt ràng buộc mềm nằm trong `objective`.
- `custom_penalties` trong `SolveResult` (dùng nội bộ, không ghi ra tệp): số lần vi phạm của từng ràng buộc mềm.

## 5. Thông báo

| Mã | Mức | Ý nghĩa |
| --- | --- | --- |
| C01 | lỗi | Tệp không đọc được, không đúng JSON, sai `version`, thiếu danh sách `constraints`, một mục không phải đối tượng hoặc thiếu trường bắt buộc (`id`, `template`, `mode`, `params`) |
| C02 | lỗi | `id` bị trùng |
| C03 | lỗi | Mẫu không có, hoặc không dùng cho bài này (ví dụ U10 ở bài A) |
| C04 | lỗi | `id` sai định dạng; trường hoặc tham số thiếu, thừa, sai kiểu, sai miền giá trị; `mode`/`weight`/`enabled` không hợp lệ; loại đối tượng không hợp với mẫu |
| C05 | lỗi | Mã môn/lớp/giảng viên/phòng/nhóm không có trong dữ liệu |
| C06 | cảnh báo | Ràng buộc mềm thiếu `weight`, dùng trọng số mặc định |
| C07 | cảnh báo | Một phần tử `slots` không khớp ca nào, ràng buộc không có tác dụng (đối tượng rỗng, giảng viên không coi thi/không có lớp), hoặc U05 mềm luôn bị vi phạm |
| C08 | lỗi hoặc cảnh báo | Ràng buộc chắc chắn không thỏa được ngay từ dữ liệu: U03 vào ca không có hoặc môn không bắt đầu được, phòng không đúng loại, không đủ chỗ hoặc đều bận, giảng viên bận, vượt số lượt/buổi; U02 không còn ca nào; U04 không có cách xếp; U05 không có ca bắt đầu chung hoặc hai môn có sinh viên chung mà một môn chỉ có một lượt; U06 các mục có lớp chung; U09 không phòng nào phù hợp; hai U03 cứng cùng một môn/lớp |
| C09 | thông tin | Số ràng buộc đang bật (cứng, mềm) và đang tắt |
| C10 | cảnh báo | Bộ giải đang chọn (PuLP, tham lam) chưa hỗ trợ ràng buộc bổ sung |
| X01 | cảnh báo | Không xếp được lịch vì các ràng buộc bổ sung trong `refs.constraint_ids` (kèm mô tả), gợi ý tắt hoặc chuyển sang mềm |
| X02 | cảnh báo | Bỏ hết ràng buộc bổ sung vẫn vô nghiệm: nguyên nhân ở dữ liệu và ràng buộc chung (xem N01–N03) |
| X03 | thông tin | Chẩn đoán chưa kết luận được trong thời gian cho phép, hoặc tập X01 chưa thu nhỏ xong |

Có lỗi C thì không xếp lịch (`INPUT_ERROR`), giống lỗi D/P của dữ liệu. Giao diện vẫn mở được phần ràng buộc để sửa.

## 6. Chẩn đoán khi không xếp được lịch

Khi lịch vô nghiệm và có ràng buộc cứng bổ sung, `src/custom_diagnose.py` chạy trước phần chẩn đoán theo nhóm:

1. Kiểm tra khả thi với mọi ràng buộc cứng bổ sung, rồi với không ràng buộc bổ sung nào. Bỏ hết vẫn vô nghiệm thì
   báo X02 và chuyển sang chẩn đoán theo nhóm ràng buộc chung (N01–N03), như trước.
2. Gợi ý nhanh: giải có biến giả định cho từng ràng buộc, CP-SAT trả một tập ràng buộc đủ gây vô nghiệm.
3. Thu nhỏ tập đó bằng cách bỏ lần lượt từng ràng buộc rồi giải lại. Kết quả là một tập tối thiểu (bỏ bất kỳ phần tử
   nào thì xếp được), báo X01 kèm danh sách `id`.

Mỗi lần thử dùng tối đa t = min(30 giây, thời gian giải đã cấu hình). Các lần thử chẩn đoán
dùng chung giới hạn min(60 giây, 6 × t). Khâu dựng mô hình và trả kết quả có thể làm thời gian thực tế dài hơn.
X03 cho biết chưa xác định được nguyên nhân hoặc chưa thu hẹp xong tập X01. Trạng thái UNKNOWN của lần xếp
chính chỉ có nghĩa là chưa tìm thấy lịch và chưa chứng minh vô nghiệm.

Khi lịch tham lam không thỏa ràng buộc cứng và hai pha trả UNKNOWN, LNS dùng thời gian còn lại để chạy
mô hình đầy đủ một lần. Không khởi động lại đồng hồ.

## 7. Giao diện và nghiệm thu

Ở cả hai bài, chọn dữ liệu có sẵn, tải CSV hoặc [nhập Excel](ct05.md), rồi mở **Ràng buộc bổ sung** trước nút chạy.
Thao tác lưu cập nhật `constraints.json` trong thư mục của bộ dữ liệu. Với tệp tải lên, thư mục chỉ tồn tại tạm thời.

- Trong **Danh sách**, chọn mã và bấm **Sửa chi tiết**. Biểu mẫu giữ mã, mẫu, trạng thái bật/tắt,
  đối tượng, từng tổ hợp ngày và ca, trọng số và ghi chú. Chọn **Lưu chỉnh sửa** hoặc **Hủy chỉnh sửa**.
- **Nhập bằng câu** cần cấu hình dịch vụ ngôn ngữ ở mục 8. Chỉ xác nhận sau khi kiểm tra đề xuất.
- **Biểu mẫu** dùng các ngày và các ca đã chọn để tạo quy tắc mới. Dùng **Sửa chi tiết** để đặt ca khác nhau từng ngày.
- **Ca bận giảng viên** dùng U01 cứng cho ca bận, U01 mềm cho ca muốn tránh.
- **Nhập/xuất** cho phép lưu nhiều bộ có tên trong phiên, tách riêng A và B. Khi áp dụng, hệ thống kiểm tra
  lại toàn bộ mã theo dữ liệu đích trước khi thay danh sách. Tải JSON để dùng giữa các phiên.
- Nếu JSON lỗi, tải bản gốc rồi sửa nội dung, xóa mục lỗi hoặc nhập bản thay thế. Nút chạy bị khóa đến khi hợp lệ.

C08 chặn các lỗi tham số và các trường hợp riêng lẻ không thể thỏa theo bảng ở mục trên.
C08 cũng cảnh báo trước khi chạy nếu ca cố định bị cấm hoặc hai ca cố định trùng sinh viên, nhóm lớp hay
giảng viên. Với cảnh báo, có thể chỉnh ngay hoặc chạy để xác nhận xung đột bằng bộ giải.
Sau X01, chọn riêng mã muốn tắt hoặc chuyển mềm. Khi nội dung quy tắc thay đổi, chạy lại để cập nhật chẩn đoán.

Khi mở lịch đã lưu, ứng dụng kiểm tra lại theo `meta.constraints` và dữ liệu đầu vào tương ứng.
Cần giữ bộ dữ liệu gốc để kiểm tra lại. Bảng kết quả tách số vi phạm cứng và điểm phạt mềm bổ sung.
Chọn mã vi phạm để xem tối đa 20 mô tả. Điểm phạt vẫn tính đủ mọi lần vi phạm.

### Kiểm tra với hai bộ Excel công khai

Chạy `python -m experiments.check_ct01` từ thư mục dự án. Chương trình đọc lại Excel trong thư mục tạm,
đối chiếu từng mã, áp dụng hai U01 rồi lưu lịch vào `output/ct01/`. Mỗi bài dùng cấu hình mặc định,
seed 0, 8 luồng, giới hạn 300 giây. Quy tắc mềm phạt 5 điểm cho mỗi lượt thi hoặc buổi học của đối tượng
được chọn có sử dụng ca 1 hoặc 2. Các quy tắc dưới đây được thêm để kiểm thử.

| Bộ | Đối tượng | Quy tắc cứng | Mã khớp nguồn | Trạng thái | Giây giải | Vi phạm cứng theo dự án | Điểm mềm bổ sung |
| --- | --- | --- | --- | --- | ---: | ---: | ---: |
| Exam_12 | E00 | Cấm ngày 19/11/2005 | 78/78 môn | FEASIBLE | 246,953 | 0 | 0 |
| Test2 | Fis1C | Cấm thứ Hai | 52/52 lớp | OPTIMAL | 17,062 | 0 | 0 |

Mỗi dòng ghi một lần chạy. FEASIBLE chưa chứng minh tối ưu. Validator kiểm tra mô hình dự án sau chuyển đổi,
với các giới hạn đã ghi trong tài liệu CT05. Kiểm thử trên bộ toy có trường hợp bắt buộc chịu phạt để kiểm tra
phép nhân trọng số và trường hợp hai quy tắc xung đột để kiểm tra X01.

## 8. Nhập bằng câu tiếng Việt (CT4)

Cán bộ gõ một câu, ví dụ *"Toán rời rạc phải thi sau Lập trình hướng đối tượng ít nhất 2 ngày"*. Hệ thống gửi câu cùng
danh mục mẫu và danh sách mã/tên tới một mô hình ngôn ngữ, nhận lại JSON của **đúng một** mẫu U01–U10, chạy qua cùng
bộ kiểm tra của CT1, rồi hiện đề xuất (mô tả tiếng Việt và JSON sửa được). Ràng buộc chỉ được thêm khi cán bộ bấm
"Xác nhận và thêm". Câu ngoài danh mục được báo "chưa hỗ trợ" (kèm mẫu gần nhất nếu có); câu mơ hồ được báo "chưa đủ
rõ". CT4 không tạo loại ràng buộc mới.

### 8.1. Dữ liệu gửi đi

Danh mục mẫu; mã và tên môn (kèm hình thức thi, khoa/ngành nếu có), lớp, nhóm, giảng viên, phòng, tòa nhà; danh sách
ngày/thứ và giờ các ca. **Không** gửi sinh viên (`enrollments.csv`), lịch bận hay sĩ số theo sinh viên. Đặt
`NL_CONSTRAINTS_LECTURER_NAMES=0` để không gửi tên giảng viên.

### 8.2. Dùng Gemini

Nhà cung cấp dùng chính thức là Gemini của Google (`src/nl_gemini.py`). Mã gọi thẳng REST API `generateContent`
bằng thư viện chuẩn của Python, không cần cài thêm gói. Các bước:

1. Lấy khóa API trên Google AI Studio.
2. Đặt biến môi trường rồi mở giao diện:

```powershell
$env:NL_CONSTRAINTS_PROVIDER = "gemini"
$env:GEMINI_API_KEY = "<khóa của bạn>"
streamlit run app/app.py
```

| Biến | Bắt buộc | Ý nghĩa |
| --- | --- | --- |
| `NL_CONSTRAINTS_PROVIDER` | Có | `gemini` để bật CT4. Không đặt thì phần nhập bằng câu tự ẩn, biểu mẫu CT1 vẫn dùng được |
| `GEMINI_API_KEY` | Có | Khóa API. Chỉ đặt trong biến môi trường, không ghi vào mã nguồn, `configs/` hay `constraints.json` |
| `GEMINI_MODEL` | Không | Tên mô hình, mặc định `gemini-3.5-flash-lite` (nhanh, rẻ). Google đổi danh sách mô hình khá thường xuyên (ví dụ `gemini-2.5-flash` đã ngừng): khi gặp lỗi 404 hãy chọn tên đang hỗ trợ trên AI Studio |
| `GEMINI_TIMEOUT` | Không | Giây chờ mỗi lần gọi, mặc định 30 |
| `GEMINI_RESPONSE_SCHEMA` | Không | `1` để gửi kèm lược đồ JSON (`responseJsonSchema`). Mặc định chỉ yêu cầu trả JSON, vì câu trả lời luôn được kiểm tra lại bằng bộ kiểm tra CT1 |
| `NL_CONSTRAINTS_LECTURER_NAMES` | Không | `0` để chỉ gửi mã giảng viên, không gửi tên (khi đó câu phải ghi mã, ví dụ "GV05") |

Khóa đi trong header `x-goog-api-key`, không nằm trong URL và không xuất hiện trong thông báo lỗi. Lỗi 429 và 5xx
được thử lại hai lần. Các lỗi khác (khóa sai 403, mô hình không tồn tại 404, câu bị chặn, trả lời bị cắt) hiện thành
"Lỗi dịch vụ" kèm lý do trên giao diện, không làm hỏng trang.

Lưu ý dữ liệu: dữ liệu gửi đi ở mục 8.1 rời khỏi máy và tới Google. Với gói miễn phí, Google có thể dùng nội dung gửi
lên để cải thiện sản phẩm, nên với dữ liệu thật của trường nên dùng gói trả phí và/hoặc
`NL_CONSTRAINTS_LECTURER_NAMES=0`.

### 8.3. Cắm nhà cung cấp khác

Mã CT4 không phụ thuộc Gemini. Một nhà cung cấp là đối tượng có phương thức

```python
def complete(self, system: str, user: str, schema: dict) -> str | dict:
    """Trả về JSON (chuỗi hoặc dict) đúng lược đồ schema (RESPONSE_SCHEMA trong src/nl_constraints.py)."""
```

Đặt `NL_CONSTRAINTS_PROVIDER="ten_module:ham_tao"` (hệ thống nhập `ten_module`, gọi `ham_tao()` không đối số), hoặc
gọi `register_provider("ten", ham_tao)` rồi đặt `NL_CONSTRAINTS_PROVIDER="ten"`.

### 8.4. Đánh giá

`experiments/nl_cases.json` có các câu mẫu kèm kết quả mong đợi (mẫu, cứng/mềm, tham số chính, hoặc
`unsupported`/`ambiguous`). Sau khi đặt biến môi trường như mục 8.2:

```powershell
python experiments/nl_eval.py
```

ghi `experiments/results/nl_constraints.csv` (mỗi câu: trạng thái, mẫu, đúng/sai từng phần) và in tỉ lệ đúng mẫu, đúng
cứng/mềm, đúng tham số, tỉ lệ đề xuất qua được bộ kiểm tra, và tỉ lệ nhận ra câu ngoài danh mục.
