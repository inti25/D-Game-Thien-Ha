# Gộp tự động gieo xúc xắc Hành trình Đèn Sao vào tác vụ Phúc lợi

Chúng tôi gộp tính năng tự động gieo xúc xắc **Hành trình Đèn Sao** của sự kiện *Vạn Đăng Khai Xuân* (`vd27`) trực tiếp vào `WelfareTask` (`auto_festival_dice`, mặc định bật `True`) như checkbox thứ 3 ngay trong khối *Phúc lợi* của *Điều khiển Nội Chính*, thay vì tách thành tác vụ hoặc thẻ sự kiện riêng. Lượt gieo hoàn toàn miễn phí (hồi 1 lượt/giờ, tích tối đa 10 lượt) và phần thưởng (**Ấn Hoa Đăng** cùng rương tài nguyên/DCoin) vào ví chung hoặc túi đồ sự kiện nên không gây tràn kho **Thành trì** chính.

Tác vụ xả hết lượt hiện có theo nhịp ngắn rồi ngủ nhẹ tới mốc `nextRoll` của máy chủ, đồng thời cố ý **không** tự mở rương (`action="chest"`) và **không** tự đổi quà tại Cửa hàng Hoa Đăng (`action="buy"`). Khi sự kiện chưa mở hoặc đã khép giai đoạn gieo (`before`/`shop`/`closed`), tác vụ chỉ ghi nhật ký một lần rồi kiểm tra thưa (tới `start`, mỗi 6 giờ, hoặc qua ngày mới) mà không tự tắt checkbox của người dùng.

## Considered Options

- **Tách tác vụ hoặc thẻ sự kiện riêng có nút Bật/Tắt**: Trùng lặp cơ chế nền tự đồng bộ theo checkbox của `WelfareTask`, làm rườm rà giao diện chỉ cho một hành động miễn phí hồi lượt theo giờ.
- **Tự động mở rương tài nguyên/DCoin hoặc đổi quà sự kiện**: Rương tài nguyên dễ làm tràn kho **Thành trì** ngoài ý muốn (cùng lý do ADR 0012 bỏ qua quà mở server), còn việc chọn đổi tướng/trang phục là quyết định của người chơi.
- **Kiểm tra `GET /api/festival` mỗi 15 giây cùng nhịp `gifts/pulse`**: Gây request thừa khi lượt gieo chỉ hồi mỗi giờ hoặc ngoài thời gian sự kiện.

## Consequences

- `WelfareTask` dùng chung vòng đời bật/tắt theo 3 checkbox (**Bổng lộc**, **Quà Online**, **Đèn Sao**); khi tắt cả 3 mục mới dừng tác vụ, và khi cả 3 đang chờ (đủ 7/7 mốc, đã nhận bổng lộc, chưa tới `nextRoll`/giờ kiểm tra sự kiện) thì chuyển về `welfare_standby` không gọi HTTP.
- Dòng tóm tắt tiến độ **Hành trình Đèn Sao** (Vòng, Ô, lượt còn lại, **Ấn Hoa Đăng**) hiển thị ngay dưới 3 checkbox và tự ẩn khi `phase == "closed"`.
- Khi gặp lỗi mạng (`status == 0`), lệnh gieo thử lại đúng một lần với cùng `command` UUID để tránh gieo đúp; khi lệch `revision`, tác vụ đồng bộ lại `GET /api/festival` rồi thử lại tối đa một lần.
- Các hoạt động khác của sự kiện (*Cửa hàng Hoa Đăng*, mở rương túi đồ, trang phục) nằm ngoài phạm vi quyết định này.
