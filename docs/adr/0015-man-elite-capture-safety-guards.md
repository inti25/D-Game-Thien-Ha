# Chốt an toàn cho Tự động Bắt sống Tướng Man

Chúng tôi tích hợp tùy chọn **Tự động Bắt sống Tướng Man** (`auto_capture_elite`, mặc định tắt) thẳng vào lõi chiến thuật dùng chung `dthienha/battle.py` và `BattleProfile` thay vì tách logic riêng trong `BinhManTask`, để cả **Giám sát Chiến trường** lẫn **Bình Man** đều điều phối nhất quán qua cùng một `OrderGuard`.

Vì mỗi lượt gửi `plan="capture"` tiêu hao 5 Coin ngay cả khi trượt, tốn 200 thể lực Mưu sĩ và không gây sát thương, chế độ này bắt buộc đi kèm 4 chốt an toàn trước khi phát lệnh: (1) số Coin còn lại phải lớn hơn `capture_min_coin` (mặc định 100) và tối thiểu 5; (2) `captureRules == "man-elite-v1"`, Võ Tướng Phủ còn chỗ trống và tướng địch chưa thuộc sở hữu; (3) cô lập mục tiêu bằng cách diệt sạch lính hộ vệ thường trước, đợi quân số **Tướng Man tộc** xuống ≤ `capture_max_hp_pct` (mặc định 35%), chỉ cử đúng một đội có Mưu sĩ đủ thể lực và sĩ khí ≥ 20 thực hiện **Bắt sống** trong khi mọi đội còn lại chuyển sang **Cố thủ**; và (4) giới hạn tối đa `capture_max_attempts` (mặc định 5) lượt thử mỗi trận trước khi quay về đánh kết thúc trận.

## Considered Options

- **Bật Bắt sống mặc định**: Dễ gây hao hụt Coin ngoài ý muốn đối với người chơi chỉ muốn đánh **Trại Man** để cày kinh nghiệm và **Phù hiệu Man tộc**.
- **Đặt logic Bắt sống riêng trong `BinhManTask`**: Tạo nhánh điều phối song song có thể xung đột với `BattleMonitorTask` khi người chơi mở giám sát trận đánh.
- **Cho toàn bộ đội hình gửi `capture` cùng hiệp**: Đốt nhiều lần 5 Coin trong cùng một hiệp và dễ vượt ngưỡng dự trữ.

## Consequences

- `plan_round_orders` và `execute_battle_orders` nhận thêm ngữ cảnh tùy chọn `CaptureContext` để giữ tương thích ngược hoàn toàn cho các caller cũ.
- Khi thiếu Coin, đầy Võ Tướng Phủ, hết lượt thử hoặc không còn đội có Mưu sĩ đủ thể lực, hệ thống tự quay về chiến thuật đánh thường để tránh kẹt trận vô hạn.
