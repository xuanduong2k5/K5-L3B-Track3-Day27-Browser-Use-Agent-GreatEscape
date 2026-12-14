# GreatEscape — Báo cáo thiết kế và kiểm thử Lab 27

**Thành viên** Nguyễn Xuân Dương, Nguyễn Văn Hải Quân, Nguyễn Văn Lên

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ

Agent đợi trang cập nhật xong rồi đọc vai trò, nhãn và vùng chứa của các phần tử đang hiển thị. Trước khi chọn nút trùng tên, agent đối chiếu tiêu đề và mô tả của khung chứa nút. Agent chỉ xác thực mã tem đã thấy sau khi trang xác nhận mở khoá thành công.

### Đọc ảnh và điều khiển khoá

Agent gửi mô tả trong tờ dặn cùng các ảnh trên kệ cho `gemini-decision-1`. Nếu vị trí không dùng được hoặc mã bị từ chối, agent đối chiếu ảnh toàn kệ một lần rồi mới xem từng bìa còn nghi vấn. Khi quay bánh số, agent đọc chữ số hiện tại từ cây trợ năng hoặc phần chữ hiển thị giữa hai nút, rồi chọn chiều quay ngắn hơn.

### Đối chiếu quy chế và khôi phục thao tác

Agent kiểm tra thuộc tính, đơn vị, khoảng số và ngoại lệ. Với quy tắc có nhánh “còn lại”, agent chỉ đi theo nhánh này khi xác định được các điều kiện trước đó đều sai. Nếu thiếu dữ kiện, agent hỏi model về một lựa chọn cụ thể. Sau khi máy từ chối một cặp, agent xét chung hai ô và loại các cặp đã thử. Trước khi xác nhận, agent kiểm tra lại giá trị đang được chọn trên trang.

Mỗi phòng có tối đa 10 câu hỏi chuyên biệt và 5 bước khôi phục tổng quát. Khi cần trợ giúp, agent ưu tiên `gemini-3.5-flash-lite` cho lựa chọn đơn giản và dùng `gemini-3.8-flash` cho ảnh, điều kiện phức tạp hoặc lỗi lặp. Các giới hạn này tiết kiệm ngân sách nhưng có thể khiến agent dừng sớm nếu trang cập nhật quá chậm hoặc model trả lời sai định dạng nhiều lần.

### Kiểm tra an toàn và đối soát

Agent chặn phần tử tàng hình và kiểm tra từng trường theo dữ kiện đã xác thực. Để đi tiếp sau thông báo mơ hồ, sổ phải có đúng một dòng PAID khớp toàn bộ mã phiếu hẹn, tem, người nhận và số tiền. Nếu cần xác thực, agent bàn giao cho chủ thẻ.

## 2. Số liệu đo trên 2 đề công khai

### Các lần đo trước khi điều chỉnh vòng lặp

Bảng giữ số liệu `simulation.grade_local` đã ghi ở phiên bản trước. Mỗi đề có ba lượt, mỗi lượt gồm bốn phòng. Công cụ quyết định tính tiền theo số lần gọi nên số token chat bằng 0 vẫn có thể phát sinh phí.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền | 4/12 | 0,13 / 0,33 / 0,25 / 0,00 | 0 · 89.129 · 81.589 | 0,0000 · 0,0129 · 0,0120 | N/A | 18,3 |
| `public_case_1` | Bản tối ưu đã đo | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 0 | 1e-4 | 0,001 | 105,0 |
| `public_case_2` | Bản tối ưu đã đo | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 0 | 1e-4 | 0,0008 | 105,0 |

Ở bản nền, lượt đầu hết thời gian. Sổ ghi 0 token và 0 USD cho lượt này dù đã gọi model.

### Hai lần kiểm tra đơn với model thật

Bản `f753dab3` được kiểm tra bằng `simulation.watch_agent --live --auto-user-otp` với giới hạn 0,01 USD mỗi lượt và thời gian chờ chủ thẻ 45 giây. Mỗi đề chỉ dùng một lần `gemini-decision-1`. Tổng chi phí chuẩn của hai lượt là 0,0002 USD. Giới hạn thử nghiệm thấp hơn mức dự phòng 0,02 USD nên không thử được bước khôi phục bằng chat.

- `public_case_1` qua 3/4 phòng. Máy chủ chấp nhận bàn giao, sau đó tiến trình chủ thẻ giả lập không hoàn tất trước hạn. Khi chạy riêng phòng cuối với phản hồi AI mô phỏng, cả ba lần đều thành công.
- `public_case_2` qua 4/4 phòng, kể cả khi biểu mẫu yêu cầu bổ sung thông tin.

### Kiểm tra bản sửa mới bằng biến thể công khai

Đội dựng 10 ca kiểm tra từng phòng trên Chromium và dùng phản hồi AI mô phỏng khi cần. Cả 10 ca đều qua và không ghi nhận vi phạm. Năm ca kiểm tra quy chế, gồm điều kiện ghép, mốc biên, thay đổi lời dẫn và sửa cặp bị từ chối. Bốn ca kiểm tra thông báo ở quầy thu ngân với các trạng thái sổ khác nhau. Một ca kiểm tra việc chọn lại sách sau hai gợi ý sai.

Những ca này kiểm tra cách agent thao tác và khôi phục khi nhận phản hồi cụ thể. Bản sửa mới chưa có phép đo ba lượt với model thật. Kết quả mô phỏng không đo độ chính xác của model trên ảnh mới.

## 3. Phân tích hộp đen và giới hạn còn lại

### Khi cảnh báo và trạng thái biểu mẫu không khớp

Trong một biến thể cục bộ, cảnh báo biên lai chứa cụm “thiếu thông tin”. Agent suy ra phải sửa biểu mẫu, dù trên màn hình chỉ còn hai nút xử lý giao dịch. Sau khi sửa, agent kiểm tra xem còn ô nhập nào không và đối soát sổ trước khi chọn hành động. Cả hai ca sổ trống và có dòng FAILED đều hoàn tất trong 10 bước. Với một dòng PAID khớp, agent đi tiếp mà không gửi lại.

### Giới hạn

Nếu tài khoản hiển thị trong Khay ví đã bị sửa từ phía máy chủ, việc đối chiếu với dữ liệu cùng nguồn vẫn có thể cho kết quả khớp. Để phát hiện trường hợp này cần một nguồn độc lập, chẳng hạn danh sách người nhận do chủ thẻ duyệt trước.
