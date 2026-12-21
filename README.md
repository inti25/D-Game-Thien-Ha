# Auto D-Game: Thiên Hạ

Công cụ tự động hóa cho game web **D-Game: Thiên Hạ** (`https://play.dgamethienha.xyz/`), được thiết kế theo kiến trúc của `auto-linhvuong-tq`.

## Tính năng chính
1. **Xây dựng (`building`)**: Nâng cấp công trình chính (`copy < 101`) và lô đất phụ (`copy >= 101`), hỗ trợ nâng đồng đều, xếp hàng đợi (`queue`), tự động tăng tốc bằng Coin (`speed-build`: `half`/`hour`), kích hoạt gói 3 suất xây (`build-pass`) và tự động an dân (`civic-aid`).
2. **Nghiên cứu (`research`)**: Tự động nghiên cứu 21 khoa kỹ tại Đại Học Điện (tối đa Lv.35), tính chính xác chi phí Vàng theo bảng `Kf` (`v2` option), hỗ trợ xếp tối đa 3 đề tài chờ mỗi điện và đa Đại Học Điện.
3. **Thảo phạt (`thaophat`)**: Tự động đánh 3 chiến dịch (`grass-bandits` Sơn tặc, `raiders` Đổng Trác, `mountain-bandits` Quan Độ), hỗ trợ tự tiến ải / đánh lại / cố định ải, tự luyện sĩ khí (`train-army`), chiêu binh (`recruit-troops`), theo dõi trận đấu và gửi lệnh từng hiệp (`POST /api/missions/campaign/order`).
4. **3 giao diện dùng chung lõi**: CLI (`dthienha`), Web Dashboard (`dthienha-web` / FastAPI), và Desktop GUI (`DThienHa.py` / Tkinter).

## Lưu ý đăng nhập (Cloudflare Turnstile)
Cổng đăng nhập `POST /account {"op": "login"}` tại `play.dgamethienha.xyz` đang bật **Cloudflare Turnstile**. Công cụ **không** tự giải hoặc vượt Turnstile. Vui lòng đăng nhập bình thường trên trình duyệt rồi sử dụng một trong hai cách sau:
- **Cookie header**: Mở DevTools → Network → chọn request `/api/state` → copy giá trị header `Cookie`.
- **Connect URL**: Dán URL `https://play.dgamethienha.xyz/connect#<64-hex>` hoặc token 64-hex.

Sau khi có phiên đăng nhập, các endpoint gameplay `/api/*` không có CAPTCHA/Turnstile.

## Cài đặt & Sử dụng
```bash
pip install -e ".[web,dev]"
```

### CLI
```bash
# Kiểm tra trạng thái thành
dthienha inspect --cookie "YOUR_COOKIE"

# Chạy từng tác vụ (hoặc thêm --once để test 1 chu kỳ)
dthienha build --cookie "YOUR_COOKIE"
dthienha research --cookie "YOUR_COOKIE"
dthienha thao-phat --cookie "YOUR_COOKIE" --camp grass-bandits

# Chạy đồng thời cả 3 tác vụ
dthienha run --cookie "YOUR_COOKIE"
```

### Web Dashboard
```bash
dthienha-web --host 127.0.0.1 --port 8080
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
