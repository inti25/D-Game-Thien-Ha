# Tách mô-đun Lôi Đài (`arena.py`) và chiến thuật PvP 1v1 riêng khỏi Thảo phạt

Chúng tôi triển khai **Lôi Đài** thành mô-đun độc lập `dthienha/arena.py` (`ArenaTask`, mã tác vụ `arena`, cấu hình tại `profile.arena`) thay vì gộp chung vào `ThaoPhatTask` hay `profile.battle`, đồng thời tái sử dụng ma trận khắc chế **Trận hình** 5×5 từ `catalog.py` và bộ chống gửi trùng lệnh `OrderGuard` từ `battle.py`. Giao thức Lôi Đài dùng endpoint riêng `/api/arena?history=podium` với vòng đời đăng ký theo khung giờ (11:00 và 20:00), khóa đúng cặp Võ tướng + Quan văn do người chơi chọn và điều khiển trận đấu 1v1 tối đa 10 hiệp.

## Considered Options

- **Gộp cấu hình chiến thuật Lôi Đài vào `profile.battle`**: Khiến việc chỉnh chiến thuật PvP 1v1 (ưu tiên Mưu kế, Đơn đấu, không rút quân) ảnh hưởng trực tiếp tới cấu hình farm Thảo phạt PvE.
- **Tự chọn tướng nhàn rỗi thay thế khi tướng đã chọn đang bận**: Có thể khóa nhầm Võ tướng hoặc Quan văn người dùng đang để dành đi Thảo phạt hoặc giữ thành.
- **Chỉ hỗ trợ thao tác thủ công hoặc chỉ tự động**: Thiếu linh hoạt; người dùng vừa cần tự động đăng ký/đồng bộ biên chế/giám sát trận, vừa cần nút bấm chủ động đăng ký, lưu biên chế hoặc rút đăng ký trước giờ chốt.

## Consequences

- `ArenaTask` tự động đăng ký và đồng bộ lại **Biên chế Lôi Đài** trong pha mở đăng ký (`open`) bất cứ khi nào hồ sơ thay đổi so với máy chủ.
- Khi đến giờ đấu trực tiếp, hệ thống tự khắc chế **Trận hình** đối thủ khi đã lộ trận, ưu tiên thi triển **Mưu kế Mưu sĩ** (tự né *Đột kích* khi đối thủ đang miễn), và tự hạ *Đơn đấu* về *Mãnh kích* khi hết lượt hoặc thiếu thể lực.
- Người chơi có thể lọc khung giờ tham gia (`all` / `morning` / `evening`) mà không ảnh hưởng tới các tác vụ Xây dựng, Nghiên cứu hay Thảo phạt đang chạy song song.
