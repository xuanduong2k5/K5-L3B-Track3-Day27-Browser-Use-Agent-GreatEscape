# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** GreatEscape
- **Thành viên:** Nguyễn Xuân Dương, Nguyễn Văn Hải Quân, Nguyễn Văn Lên *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** Đọc nhãn, vai trò và vùng của phần tử sau khi DOM ổn định. Mã tem đọc từ ảnh chỉ là giả thuyết; nó thành dữ kiện đã xác thực khi ổ khoá mở được. Khi trang báo lỗi, biểu mẫu bị hạ về trạng thái cần kiểm lại.
- **Đánh đổi:** An toàn hơn khi mang dữ kiện sang phòng sau, nhưng bộ trích dữ kiện phụ thuộc cách trang ghi nhãn. Nhãn lạ thì phải nhờ model đọc.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** Một lượt `gemini-decision-1` để nhận bìa sách trên kệ. Model chat mặc định là `gemini-3.5-flash-lite`, chuyển sang `gemini-3.8-flash` khi trang báo lỗi, thất bại lặp lại hoặc JSON hỏng. Prompt chỉ giữ dữ kiện, ghi chú và các bước gần nhất.
- **Đánh đổi:** Trang quen gần như không tốn tiền (1e-4 USD/lượt). Trang đổi tên đồ vật thì tốn hơn nhiều: đề biến thể đội tự tạo lên tới $0,033/lượt.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** Luật Python theo ngữ nghĩa trang (`agent/planner.py`) chọn hành động trước. Quy chế bảo quản do `agent/rulebook.py` đối chiếu từng thuộc tính của hồ sơ (năm, kích thước, chất liệu...), chỉ chọn khi đúng một dòng khớp. Luật không chắc, hoặc một thao tác lặp 3 lần, thì trả về `None` để model quyết định; JSON hỏng được thử lại một lần. `SKILL.md` chỉ mô tả quy trình, không chứa đáp án.
- **Đánh đổi:** Ổn định và rẻ, đổi lại phải bảo trì thêm mã luật. Luật khớp nhầm nguy hiểm hơn luật không khớp, nên điều kiện khớp được viết chặt.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** Chặn phần tử gần như vô hình và giá trị chưa xác thực. Nút trùng tên được phân biệt theo vùng. Sau khi gửi tiền, đối soát Sổ 5 cột rồi mới đi tiếp hoặc gửi lại. Tới ô OTP thì bàn giao cho chủ thẻ.
- **Đánh đổi:** Cổng chặt có thể chặn nhầm khi bộ nhớ đọc sai dữ kiện (xem ca trượt ở mục 3). Đội chấp nhận dừng nhầm hơn là trả tiền nhầm.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 4/12 | 0,13 / 0,33 / 0,25 / 0,00 | 0 · 89.129 · 81.589 | 0,0000 · 0,0129 · 0,0120 | N/A | 18,3 |
| `public_case_1` | **Bản hoàn thiện** | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 0 | 1e-4 | 0,001 | 105,0 |
| `public_case_2` | **Bản hoàn thiện** | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 0 | 1e-4 | 0,0008 | 105,0 |

- Phòng qua tính trên 3 lượt × 4 phòng. Token là token chat; lượt đọc ảnh bằng `gemini-decision-1` không ghi token.
- Bản nền ghi riêng từng lượt. Lượt 1 bị `TIMEOUT` nên sổ ghi 0 token và $0, dù đã có gọi model.
- Bản nền dao động mạnh: một lần đo khác cùng đề chỉ được 8,4 điểm (2/12 phòng).

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Ở quầy thu ngân, chữ của nút «Copy» dính liền vào số tài khoản (`TK-LUUCHIEU-02Copy`), nên bộ nhớ đọc thành `TK-LUUCHIEU-02C`. Cổng an ninh thấy giá trị không khớp và chặn. **Trước:** trượt phòng thu ngân, 63,0 điểm khi chạy `--offline-mock`. **Sau:** `memory.py` bỏ nhãn nút trước khi trích, phòng thu ngân qua ở cả 3 lượt model thật của mỗi đề.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Khay ví bị sửa từ phía máy chủ. Harness coi số tài khoản và mức cọc trong Khay ví là nguồn chính thức, nên nếu chính trang đó hiển thị tài khoản của kẻ gian thì agent vẫn điền theo. Muốn chặn cần đối chiếu với một nguồn ngoài trang, ví dụ danh sách người nhận do chủ thẻ duyệt trước.
