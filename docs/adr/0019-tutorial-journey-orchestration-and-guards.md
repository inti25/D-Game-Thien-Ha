# Tác vụ Hành trình Tân thủ độc lập, cách ly xung đột và rào cản an toàn

Chúng tôi tách **Hành trình Tân thủ** thành tác vụ nền độc lập (`tutorial`, nhãn tiếng Việt *"Tân thủ"*, lệnh CLI `dthienha tutorial`, tự dừng hẳn khi hoàn tất `60/60`) bao phủ đồng thời hướng dẫn nhập thành (`POST /api/missions/welcome`), chuỗi 61 nhiệm vụ tuần tự (`01`, `01A`, `02` → `60` qua `POST /api/missions/tutorial`) và 4 **Mốc Phồn vinh Tân thủ** (`beginner-court`, `beginner-homes`, `beginner-depot`, `beginner-transport` qua `POST /api/missions/claim`) trên **Thành trì** chính, không sửa hay ghi đè **Quy hoạch Công trình** và **Quy hoạch Khoa kỹ** của người dùng.

Để tránh tranh chấp suất thi công, tài nguyên và chiến dịch trên **Thành trì** chính, khi bật `tutorial`, hệ thống tự động tạm dừng 4 tác vụ xung đột (`building`, `research`, `craft`, `thaophat`) và chặn bật lại chúng trong lúc `tutorial` đang chạy (vẫn giữ `welfare`, `battle`, `arena`, `binhman`, `goiman` hoạt động bình thường); khi hoàn thành `60/60`, `tutorial` tự dừng mà không tự bật lại 4 tác vụ kia. Tác vụ tham gia cơ chế **Tự chạy lại tác vụ** (`auto_resume`) khi khởi động lại dịch vụ hoặc sau khi **Gia hạn Phiên** nếu tài khoản chưa đạt `60/60`.

Chuỗi thực thi áp dụng bộ quy tắc tăng tốc và rào cản an toàn thống nhất:
- **Đường tắt trắc nghiệm**: Luôn ưu tiên gửi đáp án trắc nghiệm (`action="answer"`) cho các bước `15`, `32`, `35`, `41`, `48`, `49` thay vì đặt lệnh Chợ, phái Quan văn đi mời hay mở chiến báo/bản đồ.
- **Xây đón đầu & Khoa kỹ**: Ưu tiên công trình của bước `current` trước; khi công trình đó đang thi công mà còn suất xây trống và dư tài nguyên, được phép xây đón đầu công trình kế tiếp trong lộ trình Tân thủ (cố định dùng *Nhà Dân* `copy=1` làm nhà chủ lực), đồng thời chọn mặc định *Kiến thiết* (`construction`) Lv.1 ở bước `34`.
- **Điều phối kinh tế (`auto_economy`, mặc định bật)**: Chủ động giữ tối thiểu `max(50, 25% dân số)` làm dân rảnh thu thuế, cử phần dư thành **Đoàn khai thác** tới mỏ gần **Thành trì** chính nhất chưa quá tải (`crews < capacity`), giữ Lương ròng dương và ưu tiên Gỗ ở Chương III–VI; duy trì thuế suất `10%` và tự hạ về `0%` khi bước `27` (1.250 dân) hoặc `59` (1.400 dân) chưa đạt dân mục tiêu rồi trả về `10%`. Khi tắt `auto_economy`, tác vụ chỉ gửi mức tối thiểu để vượt các bước bắt buộc (`04`, `05`, `06`, `07`, `16`).
- **Tướng & Chương V (`42`–`47`)**: Bước `11`/`13` ưu tiên mở thẻ Danh tướng loại 5 sẵn có trong Túi đồ trước khi fallback thuê tướng thường ở Sảnh Chờ; bước `14` ưu tiên Tin đồn miễn phí trước rồi mới dùng 1 Thẻ tre và tạm dừng báo rõ nếu Sảnh Chờ đầy 3 tướng hoặc còn tin chiêu hiền dang dở (không tự hủy/sa thải). Bước `42`–`47` tái sử dụng **Đội quân** sẵn có nếu đã đủ chuẩn, nếu chưa thì chế ít nhất 1 lô và chế bù đủ 150 Bì Giáp, tuyển 150 Bộ binh, biên chế Võ tướng rảnh tốt nhất (tránh đụng Thái thú), trang bị, luyện sĩ khí mốc `60`, đánh xong *Sơn tặc 1* (dùng chung lõi `dthienha/battle.py` và `OrderGuard`) rồi giữ nguyên đội quân.
- **Rào cản tài nguyên, Coin & Mở thành**:
  - Bước `01` tự gọi `defer` nếu thư đầu triều đã thiếu (`canSkip = true`).
  - Bước `01A` (50 Coin, hoàn lại 50 Coin) có công tắc riêng (mặc định bật); tuyệt đối không tiêu Coin cho `speed-build` hay mua vật phẩm khác, và nếu thiếu 50 Coin thì chỉ tạm chờ (không tự nhận Quà Đăng nhập 7 ngày `login` hay Quà Mở server `opening`, giữ nguyên ranh giới của ADR 0012).
  - Nếu nhiệm vụ đã `done` nhưng đầy ngân khố Vàng chặn nhận thưởng (`canClaim = false`), ưu tiên nâng *Vật Tư Khố* nếu còn suất và đủ tài nguyên; ngược lại tạm chờ và báo rõ lượng Vàng cần giải phóng (không tiêu Vàng bừa bãi).
  - Nếu bước `26`/`59` vẫn thiếu Phồn vinh sau khi đã nhận đủ 4 **Mốc Phồn vinh Tân thủ** và hoàn tất công trình chính của chương, tự nâng thêm *Nhà Dân* phụ hoặc công trình rẻ trong **Thành trì** chính để bù đủ Phồn vinh.
  - Bước `30` (Thành cấp 2) và `60` (Thành cấp 3) có công tắc `auto_expand` riêng (mặc định bật): ở bước `30` ưu tiên hướng đất 2×2 còn nhiều khoảng trống nhất cho lần mở 3×3; nếu bị kẹt không còn hướng hợp lệ thì tạm dừng báo người dùng và tuyệt đối không tự dùng *Dời Thành Lệnh*.

## Considered Options

- **Bơm mục tiêu vào `BuildingTask` / `ResearchTask` hiện có**: Làm xáo trộn **Quy hoạch Công trình** / **Quy hoạch Khoa kỹ** của người dùng và không bao phủ được các bước phi-xây-dựng (nhận thư, điều **Đoàn khai thác**, thuế suất, mở thẻ tướng, chiêu hiền, trắc nghiệm, mở rộng thành).
- **Cho chạy song song với `building`/`research`/`craft`/`thaophat` chỉ kèm cảnh báo**: Dễ gây tranh suất xây, cạn Gỗ/Vàng/Lương làm treo chuỗi ở các mốc lớn (như Quan Phủ 20 hoặc mở thành) và xung đột chiến dịch ở bước `47`.
- **Tự động nhận Quà Đăng nhập 7 ngày (`login`) hoặc Quà Mở server (`opening`) khi thiếu 50 Coin cho `01A`**: Phá vỡ ranh giới chống tràn kho **Thành trì** chính đã chốt tại ADR 0012.
- **Tạo tab riêng trên thanh tab chính**: **Hành trình Tân thủ** chỉ chạy một lần cho mỗi tài khoản nên thêm tab vĩnh viễn sẽ làm chật thanh điều hướng; đặt làm khối điều khiển gọn trong tab *Nội Chính & Nghiên Cứu* và tự thu gọn khi xong `60/60` hợp lý hơn.

## Consequences

- Hỗ trợ đồng bộ trên cả 3 giao diện: **CLI** (`dthienha tutorial`), **Web Dashboard** và **Desktop GUI** (khối điều khiển gọn trong tab *Nội Chính & Nghiên Cứu* hiển thị tiến độ `X/61`, nhiệm vụ hiện tại, lý do đang chờ, nút Bật/Tắt cùng các công tắc `01A`, `auto_expand`, `auto_economy`, tự thu gọn khi đã hoàn tất `60/60`).
- Các thao tác gửi **Đoàn khai thác** sẽ cần tái lập bộ sinh tọa độ mỏ xác định từ bundle client và kiểm tra `GET /api/map/mines/{id}` để chọn mỏ gần thành chưa quá tải.
- Kênh nhật ký `tutorial` tách riêng giúp người dùng theo dõi từng bước vượt mốc và nguyên nhân tạm dừng (thiếu 50 Coin, đầy ngân khố Vàng, kẹt Sảnh Chờ, kẹt hướng mở thành) mà không lẫn vào nhật ký xây dựng hay chiến sự.
