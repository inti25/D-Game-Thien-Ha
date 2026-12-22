# Auto D-Game: Thiên Hạ

## Tính năng chính
1. **Xây dựng (`building`)**: Nâng cấp công trình chính (`copy < 101`) và lô đất phụ (`copy >= 101`), hỗ trợ nâng đồng đều, xếp hàng đợi (`queue`), tự động tăng tốc bằng Coin (`speed-build`: `half`/`hour`), kích hoạt gói 3 suất xây (`build-pass`) và tự động an dân (`civic-aid`).
2. **Nghiên cứu (`research`)**: Tự động nghiên cứu 21 khoa kỹ tại Đại Học Điện (tối đa Lv.35), tính chính xác chi phí Vàng theo bảng `Kf` (`v2` option), hỗ trợ xếp tối đa 3 đề tài chờ mỗi điện và đa Đại Học Điện.
3. **Thảo phạt (`thaophat`) & Giám sát Chiến trường (`battle`)**: Tự động đánh 3 chiến dịch (`grass-bandits` Sơn tặc, `raiders` Đổng Trác, `mountain-bandits` Quan Độ), **Biên chế Quân đội** đầy đủ (`save-army`, `equip`, `release-army`, `recruit-troops`, `transfer-troops` cho cả 4 binh chủng), tự bù quân theo **Định mức Biên chế** từng đội, **San đều Quân**, tự luyện sĩ khí (`train-army`). Lõi chiến thuật dùng chung `dthienha/battle.py` (`profile.battle`) tự động **phân bổ đồng đều** các đạo quân (`spread`) hoặc dồn địch yếu/mạnh nhất, chỉnh **đội hình khắc chế riêng từng đạo** (fallback ma trận 5×5 khi địch chưa lộ trận), chống gửi trùng lệnh giữa Thảo phạt và Giám sát Chiến trường (`OrderGuard`).
4. **3 giao diện dùng chung lõi**: CLI (`dthienha`), Web Dashboard (`dthienha-web` / FastAPI), và Desktop GUI (`DThienHa.py` / Tkinter). Cả Web Dashboard và Desktop GUI đều theo bố cục Sidebar đa tài khoản của `auto-linhvuong-tq`: tab **Nội Chính & Nghiên Cứu** hiển thị bảng công trình thực tế theo từng thành (gom nhóm, chỉnh `Cấp MT` 1..35, **Đồng bộ Bảo toàn**), bảng đủ 21 khoa kỹ tiếng Việt, tab **Thảo Phạt** chọn đội quân trực tiếp kèm nhật ký, tab **Tổng Quan & Quân Đội**, tự động lưu hồ sơ và nút toggle riêng cho từng tính năng.

## Lưu ý đăng nhập (Cloudflare Turnstile)
Cổng đăng nhập `POST /account {"op": "login"}` tại `play.dgamethienha.xyz` đang bật **Cloudflare Turnstile**. Công cụ **không** tự giải hoặc vượt Turnstile. Bạn có thể chọn một trong các cách sau:
- **Tự mở trình duyệt & trích xuất Cookie (khuyên dùng)**: Bấm nút **"Mở trình duyệt đăng nhập"** trên Desktop GUI / Web Dashboard, hoặc chạy `dthienha login` (CLI). Công cụ sẽ mở Chrome/Edge sẵn có trên máy (không gắn cờ automation), bạn đăng nhập bình thường, sau đó công cụ tự trích xuất cookie, tự vào đúng máy chủ đã chọn, đóng trình duyệt và lưu phiên mã hóa cục bộ (`session_store.json`, Windows DPAPI) tách biệt khỏi `gui_settings.json` để dùng lại cho các lần sau.
- **Cookie header thủ công**: Mở DevTools → Network → chọn request `/api/state` → copy giá trị header `Cookie`.
- **Connect URL**: Dán URL `https://play.dgamethienha.xyz/connect#<64-hex>` hoặc token 64-hex.

Sau khi có phiên đăng nhập, các endpoint gameplay `/api/*` không có CAPTCHA/Turnstile.

## Cài đặt & Sử dụng
```bash
pip install -e ".[web,dev]"
```
Hoặc
```bash
pip install --no-cache-dir -e ".[web]"
```

### CLI
```bash
# Mở trình duyệt đăng nhập và lưu phiên mã hóa cục bộ
dthienha login --server S1

# Kiểm tra trạng thái thành (tự dùng phiên đã lưu)
dthienha inspect

# Hoặc ép mở trình duyệt đăng nhập mới bằng --browser-login
dthienha inspect --browser-login

# Chạy từng tác vụ (hoặc thêm --once để test 1 chu kỳ)
dthienha build
dthienha research
dthienha thao-phat --camp grass-bandits --target-mode spread
dthienha army --action list
dthienha battle --target-mode spread

# Chạy đồng thời cả 3 tác vụ
dthienha run
```

### Web Dashboard

```bash
dthienha-web --host 127.0.0.1 --port 8080
```

```bash
python DThienHaWeb.py --host 0.0.0.0 --port ${PORT:-8080}
```

Mở `http://127.0.0.1:8080`.

### Desktop GUI (Tkinter)
```bash
python DThienHa.py
```

## Kiểm thử
```bash
pytest -v
```
